from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Service = Literal["upload", "auth", "search"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Account(BaseModel):
    tenant_id: str
    name: str
    plan: str
    region: str
    storage_used_gib: int
    storage_limit_gib: int


class Status(BaseModel):
    service_id: Service
    region: str
    status: str
    incident_id: str | None
    description: str


class Draft(Input):
    service_id: Service
    subject: str = Field(min_length=1, max_length=150)
    description: str = Field(min_length=1, max_length=3000)
    priority: Literal["P1", "P2", "P3"]


class Proposal(Draft):
    proposal_id: UUID


class Confirmation(Input):
    proposal_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=100)


class Ticket(Draft):
    ticket_id: str
    user_id: str
    tenant_id: str
    status: str
