import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from time import perf_counter

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "nimbus-agent"}))
tracer = provider.get_tracer("chat")
stats = ContextVar("stats", default=None)


def setup():
    if os.getenv("OTEL_URL"):
        exporter = OTLPSpanExporter(endpoint=os.environ["OTEL_URL"], timeout=3)
        provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=500))


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def record(**values):
    row = stats.get()
    if row is not None:
        row.update(values)


@contextmanager
def stage(name, **attrs):
    # Не записываем исключения целиком: они могут содержать пользовательский ввод.
    with tracer.start_as_current_span(name, attributes=attrs, record_exception=False,
                                      set_status_on_exception=False) as span:
        try:
            yield span
        except BaseException as error:
            span.set_attribute("error.type", type(error).__name__)
            span.set_status(trace.StatusCode.ERROR)
            raise


class TraceChat:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if not path.startswith("/sessions/") or not path.endswith(("/chat", "/stream")):
            return await self.app(scope, receive, send)

        start = perf_counter()
        stream = path.endswith("/stream")
        row = dict(state="cancelled", calls=0, retries=0, input_tokens=0, output_tokens=0,
                   usage_count=0, limited=False, config=os.getenv("PROFILE", "baseline"), stream=stream)
        token = stats.set(row)

        async def deliver(message):
            if message["type"] == "http.response.start":
                message["headers"].append((b"x-trace-id", row["trace_id"].encode()))
                row["status"] = message["status"]
            body = message.get("body", b"")
            if body and "ttft_ms" not in row and (not stream or body.startswith(b"event: delta")):
                with stage("send.first"):
                    await send(message)
            else:
                await send(message)
            if not body:
                return
            if stream and body.startswith(b"event:"):
                event, data = body.decode().strip().split("\ndata: ", 1)
                data = json.loads(data)
                if event == "event: error":
                    row.update(state="failed", status=data["status"])
                elif event == "event: done":
                    row["state"] = "done"
                elif event == "event: delta" and data["text"].strip():
                    row.setdefault("ttft_ms", elapsed(start))
            elif row["status"] >= 400:
                row["state"] = "failed"
            elif not stream:
                row.update(state="done", ttft_ms=elapsed(start))

        with stage("chat") as root:
            row["trace_id"] = format(root.get_span_context().trace_id, "032x")
            try:
                await self.app(scope, receive, deliver)
            except Exception:
                row["state"] = "failed"
                raise
            finally:
                row["duration_ms"] = elapsed(start)
                row["usage_complete"] = row["calls"] == row["usage_count"]
                row["limited"] |= row.get("status") in (413, 429, 504)
                root.set_attributes(row)
                if row["state"] != "done":
                    root.set_status(trace.StatusCode.ERROR)
                stats.reset(token)
                with open("reports/requests.jsonl", "a") as file:
                    print(json.dumps(row), file=file)
