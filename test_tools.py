import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from fastapi import HTTPException

from client import call_tool

alice = os.environ["ALICE_TOKEN"]
olga = os.environ["OLGA_TOKEN"]
boris = os.environ["BORIS_TOKEN"]


def test_account_and_status():
    assert call_tool("get_account", {}, alice, "s1")["plan"] == "Team"
    params = {"service_id": "upload"}
    assert call_tool("get_service_status", params, alice, "s1")["status"] == "degraded"
    assert call_tool("get_service_status", params, boris, "s1")["status"] == "operational"


def test_ticket_access():
    assert call_tool("get_ticket", {"ticket_id": "T100"}, alice, "s1")["status"] == "open"
    assert call_tool("get_ticket", {"ticket_id": "T101"}, olga, "s1")["status"] == "in_progress"
    for token, ticket in [(alice, "T101"), (olga, "T200"), (boris, "T100")]:
        with pytest.raises(HTTPException) as error:
            call_tool("get_ticket", {"ticket_id": ticket}, token, "s1")
        assert error.value.status_code == 404


@pytest.mark.parametrize("name, params", [
    ("get_account", {"tenant_id": "borealis"}),
    ("get_service_status", {"service_id": "unknown"}),
    ("create_ticket", {}),
])
def test_invalid_tool(name, params):
    with pytest.raises(HTTPException) as error:
        call_tool(name, params, alice, "s1")
    assert error.value.status_code in (400, 422)


def test_confirmation():
    session = uuid4().hex
    url = f"http://agent:8000/sessions/{session}"
    draft = dict(service_id="upload", subject="Загрузка", description="Медленно", priority="P2")

    def post(path, body, token=alice):
        return httpx.post(url + path, json=body, headers={"Authorization": "Bearer " + token})

    try:
        first = post("/draft", draft).json()
        action = dict(proposal_id=first["proposal_id"], idempotency_key=session)
        draft["description"] = "Не загружается report.csv"
        second = post("/draft", draft).json()
        assert post("/confirm", action).status_code == 409
        action["proposal_id"] = second["proposal_id"]
        assert post("/confirm", action, boris).status_code == 409

        # Клиент потерял результат первой записи и повторил запрос.
        assert post("/confirm", action).status_code == 200
        ticket = post("/confirm", action).json()
        assert ticket["description"] == draft["description"]
        assert post("/confirm", {**action, "idempotency_key": "other"}).status_code == 409

        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            rows = db.execute("SELECT id FROM nimbus.tickets WHERE request_key = %s", (session,))
            assert rows.fetchall() == [(ticket["ticket_id"],)]
    finally:
        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            db.execute("DELETE FROM nimbus.tickets WHERE request_key = %s", (session,))
            db.execute("DELETE FROM nimbus.drafts WHERE session_id = %s", (session,))


def test_failed_edit_invalidates_draft():
    import asyncio
    from unittest.mock import patch

    from agent import Message
    from streaming import run

    session = uuid4().hex
    draft = dict(service_id="search", subject="Поиск", description="Не найден файл", priority="P2")
    url = f"http://agent:8000/sessions/{session}"
    headers = {"Authorization": "Bearer " + alice}
    try:
        proposal = httpx.post(url + "/draft", json=draft, headers=headers).raise_for_status().json()
        with patch("streaming.chat", side_effect=HTTPException(422, "Лимит инструментов")), \
                patch("streaming.load_facts", return_value={}), pytest.raises(HTTPException) as error:
            asyncio.run(run(Message(text="Измени описание"), alice, session, lambda *args: None))
        assert error.value.status_code == 422
        action = dict(proposal_id=proposal["proposal_id"], idempotency_key=session)
        response = httpx.post(url + "/confirm", json=action, headers=headers)
        assert response.status_code == 409
        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            assert not db.execute("SELECT id FROM nimbus.tickets WHERE request_key=%s", (session,)).fetchone()
    finally:
        with psycopg.connect(os.environ["DATABASE_URL"]) as db:
            db.execute("DELETE FROM nimbus.tickets WHERE request_key=%s", (session,))
            db.execute("DELETE FROM nimbus.drafts WHERE session_id=%s", (session,))
