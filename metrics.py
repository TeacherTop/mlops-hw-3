import json
import sys
from pathlib import Path
from statistics import median

import httpx

rows = [json.loads(line) for line in Path("reports/requests.jsonl").read_text().splitlines()]
if sys.argv[1:]:
    rows = [r for r in rows if r["trace_id"] in sys.argv[1:]]
if not rows:
    sys.exit("Нет измерений")

print("Запросов:", len(rows))
for state in ("done", "cancelled", "failed"):
    print(state, f"{sum(r['state'] == state for r in rows)/len(rows):.1%}")
for key in ("retries", "limited"):
    print(key, f"{sum(bool(r[key]) for r in rows)/len(rows):.1%}")
for key in ("duration_ms", "ttft_ms"):
    values = [r[key] for r in rows if key in r]
    if values:
        print(key, "медиана", median(values), "n =", len(values))
for key in ("calls", "input_tokens", "output_tokens"):
    print(key, sum(r[key] for r in rows))
print("Неполный учёт токенов:", sum(not r["usage_complete"] for r in rows))

if sys.argv[1:]:
    folder = Path("reports/traces")
    folder.mkdir(exist_ok=True)
    for row in rows:
        trace_id = row["trace_id"]
        response = httpx.get(f"http://jaeger:16686/api/traces/{trace_id}")
        response.raise_for_status()
        data = response.json()["data"][0]
        print(trace_id, [s["operationName"] for s in data["spans"]])
        (folder / f"{trace_id}.json").write_text(json.dumps({"data": [data]}, indent=2))
