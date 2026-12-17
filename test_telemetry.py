import asyncio
import json

import pytest

from telemetry import TraceChat


@pytest.mark.parametrize("event, state", [("done", "done"), ("error", "failed"), (None, "cancelled")])
def test_first_text(tmp_path, monkeypatch, event, state):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "reports").mkdir()

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "headers": [], "status": 200})
        await send({"type": "http.response.body", "body": b'event: start\ndata: {}\n\n'})
        await send({"type": "http.response.body", "body": b'event: delta\ndata: {"text":" "}\n\n'})
        if event == "done":
            await send({"type": "http.response.body", "body": b'event: delta\ndata: {"text":"hello"}\n\n'})
            await send({"type": "http.response.body", "body": b'event: done\ndata: {}\n\n'})
        elif event == "error":
            await send({"type": "http.response.body", "body": b'event: error\ndata: {"status":504}\n\n'})

    async def send(message):
        pass

    asyncio.run(TraceChat(app)({"path": "/sessions/test/stream"}, None, send))
    row = json.loads((tmp_path / "reports/requests.jsonl").read_text())
    assert row["state"] == state
    assert ("ttft_ms" in row) == (event == "done")
