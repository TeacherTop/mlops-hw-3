import json
import os

import psycopg
import pytest

import rag


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(rag, "embed", lambda texts: [[1, 0] for text in texts])
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        with connection.transaction(force_rollback=True):
            yield connection


def test_access(db):
    with open("data/knowledge.jsonl") as file:
        docs = [json.loads(line) for line in file]
    chunks = rag.split_documents(d for d in docs if d["scope"] != "public")
    rag.save_chunks(db, chunks, [[1, 0]] * len(chunks))

    def visible(tenant, role):
        user = {"tenant_id": tenant, "role": role}
        return {r["document_id"] for r in rag.search_knowledge(db, "правила", user)}

    assert visible("aurora", "user") == {"aurora_rules"}
    assert visible("aurora", "operator") == {"aurora_rules", "aurora_operator_note"}
    assert visible("borealis", "operator") == {"borealis_rules"}


def test_update(db):
    doc = dict(document_id="limits", version=1, title="Лимиты", text="100 МБ",
               scope="public", tenant_id=None, status="current")
    rag.save_chunks(db, rag.split_documents([doc]), [[1, 0]])
    old = {**doc, "status": "obsolete"}
    new = {**doc, "version": 2, "text": "200 МБ"}
    for _ in range(2):
        rag.save_chunks(db, rag.split_documents([old, new]), [[1, 0]])

    user = {"tenant_id": "aurora", "role": "user"}
    results = rag.search_knowledge(db, "лимит", user)
    assert [(r["version"], r["content"]) for r in results] == [(2, "200 МБ")]
