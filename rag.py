import json
from telemetry import stage
import os
import textwrap
import tomllib

import httpx
import psycopg
from psycopg.rows import dict_row

with open("config.toml", "rb") as file:
    config = tomllib.load(file)


def embed(texts):
    response = httpx.post(
        os.environ["OLLAMA_URL"] + "/api/embed",
        json={"model": config["ollama"]["embedding_model"], "input": texts},
        timeout=120,
    )
    response.raise_for_status()
    return response.json()["embeddings"]


def split_documents(documents):
    chunks = []
    for doc in documents:
        if doc["status"] != "current":
            continue
        for i, part in enumerate(textwrap.wrap(doc["text"], width=320)):
            chunks.append({**doc, "chunk_id": i, "text": part})
    return chunks


def save_chunks(db, chunks, vectors):
    db.execute("""
        CREATE TABLE IF NOT EXISTS knowledge.chunks (
            document_id text, version int, chunk_id int,
            title text, content text, scope text, tenant_id text,
            embedding vector NOT NULL,
            PRIMARY KEY (document_id, version, chunk_id)
        )
    """)
    # Заменяем весь индекс одной транзакцией, чтобы убрать устаревшие фрагменты.
    db.execute("DELETE FROM knowledge.chunks")
    for chunk, vector in zip(chunks, vectors, strict=True):
        db.execute("""
            INSERT INTO knowledge.chunks VALUES (
                %(document_id)s, %(version)s, %(chunk_id)s, %(title)s,
                %(text)s, %(scope)s, %(tenant_id)s, %(embedding)s::vector
            )
        """, {**chunk, "embedding": str(vector)})


def search_knowledge(db, query, user, profile="baseline"):
    with stage("search", role=user["role"], filters="current, public or own tenant", 
               top_k=config[profile]["top_k"], model=config["ollama"]["embedding_model"]) as span:
        rows = lookup(db, query, user, profile)
        snapshot = [{k: r[k] for k in ("document_id", "version", "chunk_id", "score")} for r in rows]
        span.set_attribute("fragments", json.dumps(snapshot))
        return rows


def lookup(db, query, user, profile):
    vector = embed([query])[0]
    with db.cursor(row_factory=dict_row) as cursor:
        cursor.execute("""
            SELECT document_id, version, chunk_id, title, content,
                   1 - (embedding <=> %s::vector) AS score
            FROM knowledge.chunks
            WHERE scope = 'public'
               OR (tenant_id = %s AND (
                   scope = 'tenant' OR (scope = 'operator' AND %s = 'operator')
               ))
            ORDER BY score DESC, document_id, chunk_id
            LIMIT %s
        """, (str(vector), user["tenant_id"], user["role"], config[profile]["top_k"]))
        return cursor.fetchall()


if __name__ == "__main__":
    with open("data/knowledge.jsonl", encoding="utf-8") as file:
        chunks = split_documents(json.loads(line) for line in file if line.strip())
    vectors = embed([c["title"] + "\n" + c["text"] for c in chunks])
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        save_chunks(db, chunks, vectors)
    print(f"Загружено фрагментов: {len(chunks)}")
