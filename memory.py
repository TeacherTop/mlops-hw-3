import os
import asyncio
from contextlib import contextmanager

import psycopg
from fastapi import HTTPException
from psycopg.types.json import Jsonb

from rag import embed
from telemetry import stage


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)


def init_tables():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS chat.memory (
                owner text, name text, value text, embedding vector,
                version int NOT NULL DEFAULT 1, deleted boolean NOT NULL DEFAULT false,
                PRIMARY KEY (owner, name)
            );
            CREATE TABLE IF NOT EXISTS chat.requests (
                id bigserial PRIMARY KEY, owner text, session_id text,
                question text, answer jsonb, state text, revision bigint,
                created_at timestamptz DEFAULT now()
            );
            ALTER TABLE chat.requests ADD COLUMN IF NOT EXISTS request_key text;
            CREATE UNIQUE INDEX IF NOT EXISTS request_keys
                ON chat.requests(owner, session_id, request_key);
            CREATE INDEX IF NOT EXISTS session_history
                ON chat.requests(owner, session_id, id);
        """)


def save(db, owner, name, value):
    vector = embed([name + ": " + value])[0]
    row = db.execute("""
        INSERT INTO chat.memory (owner, name, value, embedding)
        VALUES (%s, %s, %s, %s::vector)
        ON CONFLICT (owner, name) DO UPDATE SET
            value = excluded.value, embedding = excluded.embedding,
            version = memory.version + 1, deleted = false
        RETURNING version
    """, (owner, name, value, str(vector))).fetchone()
    return {"key": name, "version": row[0]}


def forget(db, owner, name):
    row = db.execute("""
        UPDATE chat.memory SET deleted = true, value = NULL, embedding = NULL,
                               version = version + 1
        WHERE owner = %s AND name = %s AND NOT deleted RETURNING version
    """, (owner, name)).fetchone()
    if not row:
        raise HTTPException(404, "Запись не найдена")
    return {"key": name, "version": row[0], "deleted": True}


def recall(db, owner, question):
    if not db.execute("SELECT 1 FROM chat.memory WHERE owner = %s AND NOT deleted LIMIT 1",
                      (owner,)).fetchone():
        return {}
    vector = embed([question])[0]
    return dict(db.execute("""
        SELECT name, value FROM chat.memory
        WHERE owner = %s AND NOT deleted AND embedding IS NOT NULL
        ORDER BY embedding <=> %s::vector LIMIT 3
    """, (owner, str(vector))).fetchall())


def rebuild(user_id=None):
    with connect() as db:
        rows = db.execute("""SELECT owner, name, value, version FROM chat.memory
                             WHERE NOT deleted AND (%s::text IS NULL OR owner = %s)""",
                          (user_id, user_id))
        for owner, name, value, version in rows.fetchall():
            vector = embed([name + ": " + value])[0]
            db.execute("""
                UPDATE chat.memory SET embedding = %s::vector
                WHERE owner = %s AND name = %s AND version = %s AND NOT deleted
            """, (str(vector), owner, name, version))


def revision(db, owner):
    return db.execute("SELECT coalesce(sum(version), 0) FROM chat.memory WHERE owner = %s",
                      (owner,)).fetchone()[0]


def history(db, owner, session, rev):
    rows = db.execute("""
        SELECT question, left(answer->>'text', 600) FROM chat.requests
        WHERE owner = %s AND session_id = %s AND state = 'done' AND revision = %s
        ORDER BY id DESC LIMIT 3
    """, (owner, session, rev)).fetchall()
    return [{"question": q, "answer": a} for q, a in reversed(rows)]


@contextmanager
def conversation(owner, session, question, key=None, load_memory=True):
    with connect() as db:
        # Блокировка снимается при закрытии соединения.
        locked = db.execute("SELECT pg_try_advisory_lock(hashtext(%s), hashtext(%s))",
                            (owner, session)).fetchone()[0]
        if not locked:
            raise HTTPException(409, "В этом диалоге уже обрабатывается запрос")
        rev = revision(db, owner)
        db.execute("""UPDATE chat.requests SET state = 'failed'
                      WHERE owner = %s AND session_id = %s AND state = 'running'""",
                   (owner, session))
        previous = db.execute("""
            SELECT id, question, state, answer, revision FROM chat.requests
            WHERE owner = %s AND session_id = %s AND request_key = %s
        """, (owner, session, key)).fetchone()
        if previous:
            if previous[1] != question or previous[2] != "done" or previous[4] != rev:
                raise HTTPException(409, "Нужен новый ключ запроса")
            yield [], {}, previous[3]
            return
        request_id = db.execute("""
            INSERT INTO chat.requests (owner, session_id, question, state, revision, request_key)
            VALUES (%s, %s, %s, 'running', %s, %s) RETURNING id
        """, (owner, session, question, rev, key)).fetchone()[0]
        result = {"request_id": request_id}
        try:
            facts = recall(db, owner, question) if load_memory else {}
            with stage("history") as span:
                turns = history(db, owner, session, rev)
                span.set_attribute("turns", len(turns))
            yield turns, facts, result
            if revision(db, owner) != rev:
                raise HTTPException(409, "Память изменилась. Повторите вопрос")
            with stage("save"):
                db.execute("UPDATE chat.requests SET answer = %s, state = 'done' WHERE id = %s",
                       (Jsonb(result), request_id))
        except BaseException as error:
            state = "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
            db.execute("UPDATE chat.requests SET state = %s WHERE id = %s", (state, request_id))
            raise
