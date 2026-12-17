import json
import os

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer

with open("data/service_state.json") as file:
    state = json.load(file)

users = {os.environ[u["user_id"].upper() + "_TOKEN"]: u for u in state["identities"]}

if not all(users) or len(users) != len(state["identities"]):
    raise ValueError("Для каждого пользователя нужен отдельный непустой токен")


def current_user(auth=Depends(HTTPBearer())):
    if auth.credentials not in users:
        raise HTTPException(401, "Неверный токен")
    return users[auth.credentials]
