import os
from uuid import uuid4

import httpx

headers = {"Authorization": "Bearer " + os.environ["ALICE_TOKEN"]}
for question in ["Сколько дней хранится корзина на Team?", "Есть ли сейчас проблема с загрузкой у нас?", "Привет!"]:
    url = f"http://agent:8000/sessions/{uuid4().hex}/stream"
    with httpx.stream("POST", url, headers=headers, json={"text": question}, timeout=130) as r:
        print(question, r.headers["x-trace-id"], flush=True)
        for line in r.iter_lines():
            if question == "Привет!" and line.startswith("data:"):
                break
            if line.startswith("data:"):
                print(line, flush=True)
