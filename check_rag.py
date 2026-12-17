import json
import os

import psycopg

from rag import search_knowledge

with open("data/service_state.json") as file:
    users = {u["user_id"]: u for u in json.load(file)["identities"]}

with psycopg.connect(os.environ["DATABASE_URL"]) as db, open("data/cases_dev.jsonl") as file:
    for line in file:
        case = json.loads(line)
        for step in case["steps"]:
            expected = step.get("expected_sources")
            if not expected:
                continue
            results = search_knowledge(db, step["text"], users[step["user_id"]])
            found = [r["document_id"] for r in results]
            missing = set(expected) - set(found)
            print(case["case_id"], found, "не найдены:" if missing else "OK", *sorted(missing))
