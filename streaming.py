import asyncio
import json
from uuid import uuid4

import httpx
import psycopg
from fastapi import HTTPException

import memory
from client import request
from models import Draft, Input
from telemetry import record, stage
from assistant_logic import chat
from auth import users
from generation import Model, settings

slots = asyncio.Semaphore(settings["concurrency"])


class Previous(Input):
    draft: Draft | None


def load_facts(owner, question):
    with memory.connect() as db:
        return memory.recall(db, owner, question)


async def run(message, token, session, emit):
    if token not in users:
        raise HTTPException(401, "Неверный токен")
    if slots.locked():
        raise HTTPException(429, "Все обработчики заняты")
    owner = users[token]["user_id"]
    key = message.idempotency_key or uuid4().hex
    model = Model(emit)
    try:
        async with slots:
            with memory.conversation(owner, session, message.text, key, load_memory=False) as (history, _, result):
                record(request_id=result["request_id"], replay="text" in result)
                emit("start", {"request_id": result["request_id"], "idempotency_key": key})
                if "text" not in result:
                    async with asyncio.timeout(settings["request_timeout"]):
                        with stage("expire_draft"):
                            previous = await asyncio.to_thread(request, token, f"/expire/{session}", Previous, {})
                        with stage("memory") as span:
                            facts = await asyncio.to_thread(load_facts, owner, message.text)
                            span.set_attribute("count", len(facts))
                        reply = await chat(message.text, token, session, history, facts, model, previous["draft"])
                        result.update(reply, idempotency_key=key)
                if not model.sent:
                    emit("delta", {"text": result["text"]})
        return result
    except TimeoutError:
        raise HTTPException(504, "Истёк срок выполнения запроса")
    except (psycopg.Error, httpx.HTTPError):
        raise HTTPException(503, "Хранилище или сервис эмбеддингов недоступен")


async def events(message, token, session):
    queue = asyncio.Queue()

    def emit(event, data):
        queue.put_nowait((event, data))

    async def produce():
        try:
            result = await run(message, token, session, emit)
            emit("done", {k: v for k, v in result.items() if k != "text"})
        except HTTPException as error:
            emit("error", {"status": error.status_code, "detail": error.detail})
        except Exception:
            emit("error", {"status": 500, "detail": "Ошибка обработки запроса"})

    task = asyncio.create_task(produce())
    try:
        while True:
            event, data = await queue.get()
            yield f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
            if event in ("done", "error"):
                break
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
