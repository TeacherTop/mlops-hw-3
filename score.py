import json
import sys
from pathlib import Path
from statistics import mean


def passed(result):
    if result["errors"]:
        return False
    review = result["review"]
    if not review["reason"].strip() or None in (review["completeness"], review["grounding"]):
        return None
    return review["completeness"] == review["grounding"] == 2


def summarize(files, metrics):
    hits, requests, outcomes = [], [], {}
    for path in files:
        result = json.loads(path.read_text())
        case = path.stem.rsplit("-", 1)[0]
        outcomes.setdefault(case, []).append(passed(result))
        for step in result["steps"]:
            if step.get("hit") is not None:
                hits.append(step["hit"])
            if step["trace_id"]:
                requests.append(metrics[step["trace_id"]])
    values = [value for group in outcomes.values() for value in group]
    success = values.count(True)
    times = sorted(r["duration_ms"] for r in requests if r["state"] == "done")
    tokens = sum(r["input_tokens"] + r["output_tokens"] for r in requests)
    return {
        "attempts": len(values), "passed": success, "failed": values.count(False),
        "pending": values.count(None),
        "success_rate": mean(values) if None not in values else None,
        "different_outcomes": [k for k, v in outcomes.items() if None not in v and len(set(v)) > 1],
        "retrieval_hits": sum(hits), "retrieval_questions": len(hits),
        "retrieval_rate": mean(hits) if hits else None,
        "requests": len(requests), "errors": sum(r["state"] != "done" for r in requests),
        "p95_ms": times[(95 * len(times) - 1) // 100] if times else None,
        "tokens": tokens, "incomplete_usage": sum(not r["usage_complete"] for r in requests),
        "tokens_per_request": tokens / len(requests) if requests else None,
        "tokens_per_success": tokens / success if success and None not in values else None,
    }


if __name__ == "__main__":
    metrics = {row["trace_id"]: row for row in map(json.loads, Path("reports/requests.jsonl").read_text().splitlines())}
    for name in sys.argv[1:]:
        folder = Path(name)
        if not (folder / "manifest.json").exists():
            raise SystemExit("Нет manifest.json в " + name)
        summary = {}
        for group in ("dev", "eval", "extra"):
            files = sorted(folder.glob(group + "-*.json"))
            if files:
                summary[group] = summarize(files, metrics)
        text = json.dumps(summary, indent=2)
        (folder / "summary.json").write_text(text)
        print(name, text)
