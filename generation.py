import asyncio
from hashlib import sha256
from time import perf_counter
from telemetry import stage, stats, record, elapsed
from opentelemetry import trace
import json
import os

import httpx
from fastapi import HTTPException
from pydantic_core import from_json

from rag import config

settings = config["agent"]


class Model:
    def __init__(self, emit):
        self.emit = emit
        self.calls = 0
        self.sent = ""

    async def ask(self, prompt, message, schema, stream=False):
        model = config["ollama"]
        if len(prompt) + len(message) > settings["max_input_chars"]:
            raise HTTPException(413, "Слишком большой контекст")
        payload = {
            "model": model["model"], "stream": True,
            "messages": [{"role": "system", "content": prompt},
                         {"role": "user", "content": message}],
            "format": schema.model_json_schema(),
            "options": {"temperature": model["temperature"], "num_ctx": model["num_ctx"],
                        "num_predict": settings["max_tokens"]},
        }
        for attempt in range(2):
            if self.calls >= settings["max_calls"]:
                raise HTTPException(429, "Исчерпан лимит обращений к модели")
            self.calls += 1
            try:
                row = stats.get()
                if row is not None:
                    row["calls"] += 1
                    row["retries"] += attempt
                with stage("llm." + schema.__name__, model=model["model"], retry=attempt,
                           prompt_version=sha256(prompt.encode()).hexdigest()[:12],
                           input_chars=len(message), cost="local Ollama, no price",
                           **payload["options"]) as span:
                    self.started = perf_counter()
                    raw = await self.read(payload, stream)
                    return schema.model_validate_json(raw)
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                if status < 500 and status != 429:
                    raise HTTPException(502, "Модель отклонила запрос")
            except httpx.HTTPError as error:
                status = 504 if isinstance(error, httpx.TimeoutException) else 502
            except (ValueError, KeyError, TypeError):
                raise HTTPException(502, "Некорректный ответ модели")
            if self.sent or attempt:
                raise HTTPException(status, "Генерация прервана")
            await asyncio.sleep(0.3)

    async def read(self, payload, stream):
        raw = ""
        async with httpx.AsyncClient(timeout=settings["timeout"]) as client:
            async with client.stream("POST", os.environ["OLLAMA_URL"] + "/api/chat",
                                     json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    part = json.loads(line)
                    span = trace.get_current_span()
                    if not raw.strip() and part["message"]["content"].strip():
                        span.set_attribute("ttft_ms", elapsed(self.started))
                    raw += part["message"]["content"]
                    if stream and raw.strip():
                        # Ollama выдаёт JSON по частям. Клиенту отправляем только поле text.
                        data = from_json(raw, allow_partial="trailing-strings")
                        text = data.get("text", "")
                        if len(text) > len(self.sent):
                            self.emit("delta", {"text": text[len(self.sent):]})
                            self.sent = text
                    if part["done"]:
                        if "prompt_eval_count" in part and "eval_count" in part:
                            usage = dict(input_tokens=part["prompt_eval_count"], output_tokens=part["eval_count"])
                            span.set_attributes(usage)
                            row = stats.get()
                            if row is not None:
                                row["usage_count"] += 1
                                for key, count in usage.items():
                                    row[key] += count
                        if part.get("done_reason") == "length":
                            record(limited=True)
                            raise HTTPException(502, "Исчерпан лимит вывода")
                        return raw
        raise httpx.ReadError("Поток оборвался")
