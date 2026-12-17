import asyncio
import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import HTTPException

import client
import memory
import streaming
from agent import Message
from assistant_logic import Answer
from generation import Model

token = os.environ["ALICE_TOKEN"]


@pytest.mark.parametrize("status", [429, 503, 504])
def test_model_retry(monkeypatch, status):
    model = Model(lambda *args: None)

    async def read(payload, stream):
        if model.calls == 1:
            if status == 504:
                raise httpx.ReadTimeout("timeout")
            httpx.Response(status, request=httpx.Request("POST", "http://model")).raise_for_status()
        return '{"text":"OK","sources":[]}'

    monkeypatch.setattr(model, "read", read)
    assert asyncio.run(model.ask("test", "question", Answer)).text == "OK"
    assert model.calls == 2


def test_partial_answer(monkeypatch):
    model = Model(lambda *args: None)

    async def read(payload, stream):
        model.sent = "Начало"
        raise httpx.ReadError("disconnect")

    monkeypatch.setattr(model, "read", read)
    with pytest.raises(HTTPException):
        asyncio.run(model.ask("test", "question", Answer, True))
    assert model.calls == 1


def test_http_error(monkeypatch):
    def offline(*args, **kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "request", offline)
    with pytest.raises(HTTPException) as error:
        client.call_tool("get_account", {}, token, "s1")
    assert error.value.status_code == 502


@pytest.fixture
def session():
    value = uuid4().hex
    yield value
    with memory.connect() as db:
        db.execute("DELETE FROM chat.requests WHERE session_id = %s", (value,))


def test_idempotency(session, monkeypatch):
    monkeypatch.setattr(streaming, "load_facts", lambda *args: {})

    def send(text):
        msg = Message(text=text, idempotency_key="key")
        return asyncio.run(streaming.run(msg, token, session, lambda *args: None))

    first = send("Что я просил сохранить?")
    assert send("Что я просил сохранить?") == first
    with pytest.raises(HTTPException) as error:
        send("Другой вопрос")
    assert error.value.status_code == 409


def test_vector_failure(session, monkeypatch):
    def offline(*args):
        raise psycopg.OperationalError("offline")

    monkeypatch.setattr(streaming, "load_facts", offline)
    with pytest.raises(HTTPException) as error:
        asyncio.run(streaming.run(Message(text="test"), token, session, lambda *args: None))
    assert error.value.status_code == 503


@pytest.mark.parametrize("disconnect", [True, False])
def test_stop(session, monkeypatch, disconnect):
    async def slow(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(streaming, "load_facts", lambda *args: {})
    monkeypatch.setattr(streaming, "chat", slow)
    monkeypatch.setitem(streaming.settings, "request_timeout", 0.1)

    async def read():
        events = streaming.events(Message(text="test"), token, session)
        assert "event: start" in await anext(events)
        if not disconnect:
            assert "504" in await anext(events)
        await events.aclose()

    asyncio.run(read())
    with memory.connect() as db:
        state, answer = db.execute("SELECT state, answer FROM chat.requests WHERE session_id = %s",
                                   (session,)).fetchone()
        assert state == ("cancelled" if disconnect else "failed")
        assert answer is None


def test_lost_write(session, monkeypatch):
    draft = dict(service_id="upload", subject="Файл", description="Ошибка", priority="P2")
    proposal = client.call_tool("prepare_ticket", draft, token, session)
    action = dict(proposal_id=proposal["proposal_id"], idempotency_key=session)
    send = httpx.request
    ids = []

    def lose_first(*args, **kwargs):
        response = send(*args, **kwargs)
        ids.append(response.json()["ticket_id"])
        if len(ids) == 1:
            raise httpx.ReadError("Ответ потерян после записи")
        return response

    monkeypatch.setattr(httpx, "request", lose_first)
    try:
        from models import Ticket
        saved = client.request(token, "/confirm/" + session, Ticket, action)
        assert ids == [saved["ticket_id"]] * 2
        with memory.connect() as db:
            assert db.execute("SELECT count(*) FROM nimbus.tickets WHERE request_key = %s",
                              (session,)).fetchone() == (1,)
    finally:
        with memory.connect() as db:
            db.execute("DELETE FROM nimbus.tickets WHERE request_key = %s", (session,))
            db.execute("DELETE FROM nimbus.drafts WHERE session_id = %s", (session,))
