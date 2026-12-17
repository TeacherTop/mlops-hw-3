import os
from contextlib import asynccontextmanager
import memory
import telemetry

import psycopg
from typing import Annotated
from fastapi import Depends, FastAPI, Path, HTTPException, Query
from fastapi.security import HTTPBearer

from client import call_tool, request
from pydantic import Field
from auth import users, current_user
from fastapi.responses import StreamingResponse
from streaming import events, run
from models import Input, Confirmation, Draft, Proposal, Ticket

Session = Annotated[str, Path(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]

@asynccontextmanager
async def lifespan(app):
    telemetry.setup()
    memory.init_tables()
    yield


app = FastAPI(title="Агент поддержки", lifespan=lifespan)
app.add_middleware(telemetry.TraceChat)


@app.get("/health")
def health():
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as db:
        db.execute("SELECT '[1,2]'::vector")
    return {"status": "ok"}


@app.post("/sessions/{session_id}/draft")
def prepare_ticket(session_id: Session, draft: Draft, auth=Depends(HTTPBearer())) -> Proposal:
    return call_tool("prepare_ticket", draft.model_dump(), auth.credentials, session_id)


@app.post("/sessions/{session_id}/confirm")
def confirm(session_id: Session, action: Confirmation, auth=Depends(HTTPBearer())) -> Ticket:
    return request(auth.credentials, f"/confirm/{session_id}", Ticket, action.model_dump(mode="json"))


class Message(Input):
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=500)


@app.post("/sessions/{session_id}/chat")
async def send_message(session_id: Session, message: Message, auth=Depends(HTTPBearer())):
    return await run(message, auth.credentials, session_id, lambda *args: None)


@app.post("/sessions/{session_id}/stream")
async def stream(session_id: Session, message: Message, auth=Depends(HTTPBearer())):
    if auth.credentials not in users:
        raise HTTPException(401, "Неверный токен")
    return StreamingResponse(events(message, auth.credentials, session_id),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


class Fact(Input):
    value: str = Field(min_length=1, max_length=300)


@app.put("/memory/{key}")
def remember(key: Session, fact: Fact, user=Depends(current_user)):
    with memory.connect() as db:
        return memory.save(db, user["user_id"], key, fact.value)


@app.delete("/memory/{key}")
def delete_memory(key: Session, user=Depends(current_user)):
    with memory.connect() as db:
        return memory.forget(db, user["user_id"], key)


@app.get("/memory")
def search_memory(query: Annotated[str, Query(min_length=1, max_length=500)], user=Depends(current_user)):
    with memory.connect() as db:
        return memory.recall(db, user["user_id"], query)


@app.get("/sessions/{session_id}/history")
def get_history(session_id: Session, user=Depends(current_user)):
    owner = user["user_id"]
    with memory.connect() as db:
        return memory.history(db, owner, session_id, memory.revision(db, owner))
