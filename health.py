import os
import tomllib

import httpx

with open("config.toml", "rb") as file:
    config = tomllib.load(file)["ollama"]

checks = {
    "agent + pgvector": "http://agent:8000/health",
    "nimbus + postgres": "http://nimbus:8000/health",
    "jaeger": "http://jaeger:16686/",
    "ollama": os.environ["OLLAMA_URL"] + "/api/tags",
}

failed = False
for name, url in checks.items():
    try:
        response = httpx.get(url, follow_redirects=True)
        response.raise_for_status()
        if name == "ollama":
            models = {m["name"] for m in response.json()["models"]}
            missing = {config["model"], config["embedding_model"]} - models
            if missing:
                raise ValueError(f"Нет моделей: {', '.join(missing)}")
        print(name, "OK")
    except (httpx.HTTPError, ValueError) as error:
        print(name, error)
        failed = True

raise SystemExit(int(failed))
