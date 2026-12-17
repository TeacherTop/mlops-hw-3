import asyncio
from uuid import uuid4

import pytest
from fastapi import HTTPException

import memory


@pytest.fixture
def owner(monkeypatch):
    monkeypatch.setattr(memory, "embed", lambda texts: [[1, 0]])
    uid = uuid4().hex
    yield uid
    with memory.connect() as db:
        db.execute("DELETE FROM chat.requests WHERE owner = %s", (uid,))
        db.execute("DELETE FROM chat.memory WHERE owner = %s", (uid,))


def test_memory(owner):
    with memory.connect() as db:
        memory.save(db, owner, "os", "Linux")
        with memory.conversation(owner, "first", "Какая ОС?") as (_, facts, result):
            result["text"] = facts["os"]
        with memory.conversation(owner, "second", "Какая ОС?") as (history, facts, result):
            assert not history and facts == {"os": "Linux"}
            result["text"] = "Linux"
        assert memory.recall(db, uuid4().hex, "ОС") == {}
        assert memory.save(db, owner, "os", "macOS")["version"] == 2
        assert memory.recall(db, owner, "ОС") == {"os": "macOS"}
        assert not memory.history(db, owner, "first", memory.revision(db, owner))
        memory.forget(db, owner, "os")
        db.execute("UPDATE chat.memory SET embedding = '[1,0]' WHERE owner = %s", (owner,))
        memory.save(db, owner, "language", "русский")
        assert memory.recall(db, owner, "ОС") == {"language": "русский"}


def test_parallel_requests(owner):
    with memory.conversation(owner, "a", "Первый") as (_, _, result):
        with pytest.raises(HTTPException) as error:
            with memory.conversation(owner, "a", "Второй"):
                pytest.fail("Запрос должен получить конфликт")
        assert error.value.status_code == 409
        with memory.conversation(owner, "b", "Другой чат") as (_, _, other):
            other["text"] = "OK"
        result["text"] = "Ответ"


def test_failed_request(owner):
    with pytest.raises(TimeoutError):
        with memory.conversation(owner, "a", "Вопрос"):
            raise TimeoutError
    with memory.connect() as db:
        assert not memory.history(db, owner, "a", 0)
        row = db.execute("SELECT state FROM chat.requests WHERE owner = %s", (owner,)).fetchone()
        assert row == ("failed",)


def test_rebuild(owner, monkeypatch):
    with memory.connect() as db:
        memory.save(db, owner, "os", "Linux")
        memory.save(db, owner, "note", "old")
        memory.forget(db, owner, "note")
        db.execute("UPDATE chat.memory SET embedding = NULL WHERE owner = %s", (owner,))
        memory.rebuild(owner)
        assert memory.recall(db, owner, "ОС") == {"os": "Linux"}


def test_personal_question():
    from assistant_logic import chat

    question = "Для какой ОС я просил инструкции?"
    reply = asyncio.run(chat(question, "token", "new", facts={"os": "Linux"}))
    assert "Linux" in reply["text"]
    assert reply["tools"] == []
    assert "Linux" not in asyncio.run(chat(question, "token", "new"))["text"]
