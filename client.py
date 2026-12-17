import os

import psycopg
from auth import users
from rag import search_knowledge
import httpx
from fastapi import HTTPException
from pydantic import Field, ValidationError

from models import Account, Draft, Input, Proposal, Service, Status, Ticket


class ServiceQuery(Input):
    service_id: Service


class TicketQuery(Input):
    ticket_id: str = Field(pattern=r"^T[0-9]+$")


class SearchQuery(Input):
    query: str = Field(min_length=1, max_length=500)


arguments = {
    "get_account": Input,
    "get_service_status": ServiceQuery,
    "get_ticket": TicketQuery,
    "prepare_ticket": Draft,
    "search_knowledge": SearchQuery,
}


def request(token, path, result, body=None):
    try:
        for attempt in range(2):
            try:
                response = httpx.request(
                    "GET" if body is None else "POST", "http://nimbus:8000" + path,
                    headers={"Authorization": "Bearer " + token},
                    json=body, timeout=5,
                )
                response.raise_for_status()
                break
            except httpx.HTTPError as error:
                if isinstance(error, httpx.HTTPStatusError) and response.status_code < 500:
                    break
                if attempt or path.startswith("/drafts/"):
                    raise
        if response.status_code in (401, 403, 404, 409, 422):
            raise HTTPException(response.status_code, response.json()["detail"])
        response.raise_for_status()
        return result.model_validate(response.json()).model_dump(mode="json")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Не удалось получить ответ NimbusDesk")


def call_tool(name, params, token, session_id):
    if name not in arguments:
        raise HTTPException(400, "Неизвестный инструмент")
    try:
        args = arguments[name].model_validate(params)
    except ValidationError:
        raise HTTPException(422, "Неверные аргументы инструмента")

    if name == "get_account":
        return request(token, "/account", Account)
    if name == "get_service_status":
        return request(token, f"/status/{args.service_id}", Status)
    if name == "get_ticket":
        return request(token, f"/tickets/{args.ticket_id}", Ticket)
    if name == "prepare_ticket":
        return request(token, f"/drafts/{session_id}", Proposal, args.model_dump())

    if token not in users:
        raise HTTPException(401, "Неверный токен")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        return search_knowledge(db, args.query, users[token], os.getenv("PROFILE", "baseline"))
