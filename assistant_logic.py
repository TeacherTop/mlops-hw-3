import json
import re
import asyncio
from typing import Literal

from generation import Model
from telemetry import stage, record
from fastapi import HTTPException
from pydantic import BaseModel

from client import call_tool
from models import Draft
from rag import config

settings = config["agent"]


class Plan(BaseModel):
    tools: list[Literal["get_account", "get_service_status", "get_ticket",
                        "search_knowledge", "prepare_ticket"]]
    service_id: str
    ticket_id: str


class Answer(BaseModel):
    text: str
    sources: list[int]


def file_limit(question, docs, account):
    sizes = re.findall(r"(?<![\d.,])(\d+)\s*МиБ", question, re.I)
    if len(sizes) != 1:
        return
    plan = account.get("plan")
    for doc in docs:
        if doc["document_id"] != "upload_limits":
            continue
        limits = re.findall(r"(\w+)\s*—\s*(\d+) МиБ", doc["content"])
        for name, limit in limits:
            if name == plan or (not plan and name.lower() in question.lower()):
                verdict = "превышает" if int(sizes[0]) > int(limit) else "не превышает"
                return f"Файл {sizes[0]} МиБ {verdict} лимит {name} ({limit} МиБ)."


async def chat(question, token, session_id, history=None, facts=None, model=None, previous=None):
    model = model or Model(lambda *args: None)
    context = {"question": question}
    if history:
        context["history"] = history
    message = json.dumps(context, ensure_ascii=False) if history else question
    personal = re.search(r"я просил[аи]?|я предпочитаю|сохран[её]нн|запомнил|мо[юя] заметк", question, re.I)
    if personal:
        if not facts:
            return {"text": "У меня нет сохранённых данных об этом.", "tools": [], "sources": []}
        fact = next(iter(facts.values()))
        return {"text": f"В вашей памяти сохранено: {fact}", "tools": [], "sources": []}

    if previous and re.search(r"\b(измени|исправь|поправь|добавь|перепиши|уточни|замени)", question, re.I):
        tools = ["prepare_ticket"]
        message = json.dumps({"draft": previous, "edit": question}, ensure_ascii=False)
    else:
        plan = await model.ask(settings["planner"], message, Plan)
        tools = list(dict.fromkeys(plan.tools))
    if len(tools) > settings["max_tools"]:
        record(limited=True)
        raise HTTPException(422, "Превышен лимит инструментов")

    if "prepare_ticket" in tools:
        tools = ["prepare_ticket"]
    elif "get_service_status" in tools and "get_ticket" not in tools:
        tools = ["get_account", "get_service_status"]
    record(tools=len(tools))
    results = {}
    for name in tools:
        params = {}
        if name == "get_service_status":
            params = {"service_id": plan.service_id}
        elif name == "get_ticket":
            params = {"ticket_id": plan.ticket_id}
        elif name == "search_knowledge":
            params = {"query": question}
        elif name == "prepare_ticket":
            draft = await model.ask(settings["draft"], message, Draft)
            params = draft.model_dump()
        with stage("tool." + name) as span:
            results[name] = await asyncio.to_thread(call_tool, name, params, token, session_id)
            if name in ("get_account", "get_service_status"):
                for field in ("plan", "service_id", "region", "status"):
                    if field in results[name]:
                        span.set_attribute(field, results[name][field])

    if "prepare_ticket" in results:
        return {"text": "Проверьте черновик и подтвердите отправку отдельно.",
                "proposal": results["prepare_ticket"], "tools": tools, "sources": []}

    if tools == ["get_account", "get_service_status"]:
        status = results["get_service_status"]
        text = f"{status['service_id']} ({status['region']}): {status['status']}."
        if status["incident_id"]:
            text += f" Инцидент {status['incident_id']}."
        return {"text": text + " " + status["description"], "tools": tools, "sources": []}

    docs = results.get("search_knowledge", [])
    calculation = file_limit(question, docs, results.get("get_account", {}))
    if calculation and "get_service_status" not in tools and "get_ticket" not in tools:
        doc = next(d for d in docs if d["document_id"] == "upload_limits")
        return {"text": calculation, "tools": tools,
                "sources": [{"document_id": doc["document_id"], "version": doc["version"]}]}

    for i, doc in enumerate(docs, 1):
        doc["number"] = i
    message = json.dumps({**context, "memory": facts or {}, "data": results}, ensure_ascii=False)
    answer = await model.ask(settings["writer"], message, Answer, stream=True)
    sources = []
    for i in dict.fromkeys(answer.sources):
        if 1 <= i <= len(docs):
            doc = docs[i - 1]
            sources.append({"document_id": doc["document_id"], "version": doc["version"]})
    return {"text": answer.text, "sources": sources, "tools": tools}
