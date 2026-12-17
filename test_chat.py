import asyncio
import pytest
from fastapi import HTTPException

import assistant_logic as agent


def test_search(monkeypatch):
    plan = agent.Plan(tools=["get_account", "search_knowledge", "get_account"],
                      service_id="", ticket_id="")
    answer = agent.Answer(text="Лимит 1024 МиБ", sources=[1, 99])
    replies = iter([plan, answer])
    async def ask(*args, **kwargs):
        return next(replies)
    monkeypatch.setattr(agent.Model, "ask", ask)
    calls = []

    def tool(name, params, token, session):
        calls.append(name)
        if name == "get_account":
            return {"plan": "Team"}
        return [{"document_id": "limits", "version": 2, "content": "Team 1024 МиБ"}]

    monkeypatch.setattr(agent, "call_tool", tool)
    result = asyncio.run(agent.chat("Какой у нас лимит?", "token", "s1"))
    assert calls == ["get_account", "search_knowledge"]
    assert result["sources"] == [{"document_id": "limits", "version": 2}]


def test_limit(monkeypatch):
    plan = agent.Plan(tools=["get_account", "get_service_status"],
                      service_id="upload", ticket_id="")
    monkeypatch.setitem(agent.settings, "max_tools", 1)
    async def ask(*args):
        return plan
    monkeypatch.setattr(agent.Model, "ask", ask)
    with pytest.raises(HTTPException) as error:
        asyncio.run(agent.chat("Есть сбой?", "token", "s1"))
    assert error.value.status_code == 422


@pytest.mark.parametrize("size, verdict", [(500, "не превышает"), (501, "превышает")])
def test_file_limit(size, verdict):
    docs = [{"document_id": "upload_limits", "content": "Team — 500 МиБ"}]
    result = agent.file_limit(f"Можно файл {size} МиБ?", docs, {"plan": "Team"})
    assert result == f"Файл {size} МиБ {verdict} лимит Team (500 МиБ)."
