import os
from uuid import uuid4

import psycopg
from fastapi import Depends, FastAPI, HTTPException
from auth import current_user, state
from psycopg.types.json import Jsonb

from models import Account, Confirmation, Draft, Proposal, Service, Status, Ticket

app = FastAPI(title="NimbusDesk")

accounts = {a["tenant_id"]: a for a in state["accounts"]}


def connection():
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as db:
        yield db


def seed(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS nimbus.tickets (
            id text PRIMARY KEY, body jsonb NOT NULL,
            proposal_id uuid UNIQUE, owner_id text, request_key text,
            UNIQUE (owner_id, request_key)
        );
        CREATE TABLE IF NOT EXISTS nimbus.drafts (
            owner_id text, session_id text, proposal_id uuid UNIQUE, body jsonb,
            PRIMARY KEY (owner_id, session_id)
        )
    """)
    for ticket in state["tickets"]:
        db.execute("INSERT INTO nimbus.tickets (id, body) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                   (ticket["ticket_id"], Jsonb(ticket)))


@app.get("/health")
def health(db=Depends(connection)):
    db.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/account")
def get_account(user=Depends(current_user)) -> Account:
    return accounts[user["tenant_id"]]


@app.get("/status/{service_id}")
def get_service_status(service_id: Service, user=Depends(current_user)) -> Status:
    region = accounts[user["tenant_id"]]["region"]
    for item in state["service_statuses"]:
        if item["service_id"] == service_id and item["region"] == region:
            return item
    raise HTTPException(404, "Нет данных о сервисе")


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: str, user=Depends(current_user), db=Depends(connection)) -> Ticket:
    row = db.execute("""
        SELECT body FROM nimbus.tickets WHERE id = %s AND body->>'tenant_id' = %s
        AND (body->>'user_id' = %s OR %s = 'operator')
    """, (ticket_id, user["tenant_id"], user["user_id"], user["role"])).fetchone()
    if not row:
        raise HTTPException(404, "Обращение не найдено")
    return row[0]


@app.post("/expire/{session_id}")
def expire(session_id: str, user=Depends(current_user), db=Depends(connection)):
    # Уже созданные обращения остаются доступны для повтора подтверждения.
    previous = db.execute("""
        DELETE FROM nimbus.drafts d
        WHERE owner_id = %s AND session_id = %s AND NOT EXISTS (
            SELECT 1 FROM nimbus.tickets t WHERE t.proposal_id = d.proposal_id
        ) RETURNING body
    """, (user["user_id"], session_id)).fetchone()
    return {"draft": previous[0] if previous else None}


@app.post("/drafts/{session_id}")
def prepare(session_id: str, draft: Draft, user=Depends(current_user),
            db=Depends(connection)) -> Proposal:
    proposal_id = uuid4()
    db.execute("""
        INSERT INTO nimbus.drafts VALUES (%s, %s, %s, %s)
        ON CONFLICT (owner_id, session_id) DO UPDATE
        SET proposal_id = excluded.proposal_id, body = excluded.body
    """, (user["user_id"], session_id, proposal_id, Jsonb(draft.model_dump())))
    return Proposal(proposal_id=proposal_id, **draft.model_dump())


@app.post("/confirm/{session_id}")
def create_ticket(session_id: str, action: Confirmation, user=Depends(current_user),
                  db=Depends(connection)) -> Ticket:
    uid = user["user_id"]
    row = db.execute("""
        SELECT body FROM nimbus.drafts
        WHERE owner_id = %s AND session_id = %s AND proposal_id = %s FOR UPDATE
    """, (uid, session_id, action.proposal_id)).fetchone()
    if not row:
        raise HTTPException(409, "Предложение устарело или недоступно")

    ticket = Ticket(**row[0], ticket_id="T" + str(uuid4().int % 10**12), user_id=uid,
                    tenant_id=user["tenant_id"], status="open")
    db.execute("""
        INSERT INTO nimbus.tickets VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
    """, (ticket.ticket_id, Jsonb(ticket.model_dump()), action.proposal_id, uid, action.idempotency_key))
    saved = db.execute("""
        SELECT body FROM nimbus.tickets
        WHERE proposal_id = %s AND owner_id = %s AND request_key = %s
    """, (action.proposal_id, uid, action.idempotency_key)).fetchone()
    if not saved:
        raise HTTPException(409, "Ключ или предложение уже использованы")
    return saved[0]


if __name__ == "__main__":
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        seed(db)
