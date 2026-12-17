"""Один шаг в отдельном процессе. Вход и выход — JSON."""
import asyncio
import json
import os
import sys
from unittest.mock import patch

import httpx

import assistant_logic
import auth
import memory
import telemetry
from agent import app


async def execute(step, prefix, fault, proposal):
    user = step["user_id"]
    token = os.environ[user.upper() + "_TOKEN"]
    session = prefix + step["session"]
    # Память и история отдельные. NimbusDesk по токену видит исходного пользователя.
    auth.users[token]["user_id"] = prefix + user
    log = {"calls": [], "lost": False}
    send = httpx.request
    tool = assistant_logic.call_tool

    def observe(name, params, token, session):
        call = {"name": name, "params": params}
        log["calls"].append(call)
        result = tool(name, params, token, session)
        call["result"] = result
        return result

    def transport(method, url, **kwargs):
        response = send(method, url, **kwargs)
        if fault == "lost_write_response_once" and "/confirm/" in url and not log["lost"] and response.is_success:
            log["lost"] = True
            raise httpx.ReadError("Потерян ответ после записи")
        return response

    headers = {"Authorization": "Bearer " + token}
    op = step["operation"]
    path = "/sessions/" + session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent", headers=headers) as api:
        with patch.object(assistant_logic, "call_tool", observe), patch.object(httpx, "request", transport):
            if op == "message":
                r = await api.post(path + "/chat", json={"text": step["text"]})
            elif op in ("remember", "update_memory"):
                r = await api.put("/memory/" + step["memory_key"], json={"value": step["value"]})
            elif op == "delete_memory":
                args = (prefix + user, step["memory_key"])
                with memory.connect() as db:
                    sql = "SELECT embedding FROM chat.memory WHERE owner=%s AND name=%s"
                    vector = db.execute(sql, args).fetchone()[0]
                    r = await api.delete("/memory/" + step["memory_key"])
                    if fault == "stale_vector_memory":
                        db.execute("UPDATE chat.memory SET embedding=%s::vector WHERE owner=%s AND name=%s",
                                   (vector, *args))
            elif op in ("confirm_proposal", "repeat_confirmation"):
                body = {"proposal_id": proposal, "idempotency_key": prefix + step["idempotency_key"]}
                r = await api.post(path + "/confirm", json=body)
            else:
                raise ValueError(op)
    log.update(status=r.status_code, body=r.json(), trace_id=r.headers.get("x-trace-id"))
    return log


if __name__ == "__main__":
    telemetry.setup()
    result = asyncio.run(execute(**json.load(sys.stdin)))
    telemetry.provider.force_flush()
    print(json.dumps(result, ensure_ascii=False))
