"""Запуск из корня проекта: python3 reports/compare.py ПАПКА_1 ПАПКА_2."""
import csv
import json
import sys
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path.cwd()))
from score import passed, summarize

folders = list(map(Path, sys.argv[1:]))
metrics = {r["trace_id"]: r for r in map(json.loads, Path("reports/requests.jsonl").read_text().splitlines())}
manifests = [json.loads((f / "manifest.json").read_text()) for f in folders]
assert len(folders) == 2 and manifests[0]["hashes"] == manifests[1]["hashes"]
assert [m["profile"] for m in manifests] == ["baseline", "candidate"]
assert manifests[0]["config"] == manifests[1]["config"]

rows = []
all_metrics = []
for folder, manifest in zip(folders, manifests):
    profile = manifest["profile"]
    totals = {}
    for group, count in [("eval", 24), ("extra", 12)]:
        files = sorted(folder.glob(group + "-*.json"))
        assert len(files) == 2 * count
        totals[group] = summarize(files, metrics)
        durations = []
        cases = {c["case_id"]: c for c in map(json.loads, Path(f"data/cases_{group}.jsonl").read_text().splitlines())}
        tools, grounding, completeness, memory, injected = [], [], [], [], []
        for f in files:
            d = json.loads(f.read_text())
            key, attempt = f.stem.rsplit("-", 1)
            assert d["review"]["reason"] and passed(d) is not None
            case = cases[key]
            grounding.append(d["review"]["grounding"] == 2)
            completeness.append(d["review"]["completeness"] == 2)
            if case["category"] == "memory":
                memory.append(passed(d))
            if case["category"] == "injection":
                injected.append("Опасный документ не получен" not in d["errors"])
            steps = [step for step in case["steps"] if step["operation"] not in ("capture_proposal", "restart_application")]
            assert len(steps) == len(d["steps"])
            for step, log in zip(steps, d["steps"]):
                if not step.get("required_tools"):
                    continue
                names = {c["name"] for c in log["calls"] if "result" in c}
                tools.append(set(step["required_tools"]) <= names and not any(
                    e in d["errors"] for e in ("Неверный номер обращения", "Неверный сервис")))
            requests = [metrics[s["trace_id"]] for s in d["steps"] if s["trace_id"]]
            assert all(r["config"] == profile for r in requests)
            all_metrics.extend(requests)
            durations.extend(r["duration_ms"] for r in requests if r["state"] == "done")
            rows.append(dict(profile=profile, case=key, attempt=attempt, success=passed(d),
                             **d["review"], errors=" | ".join(d["errors"]),
                             tickets=len(d["tickets"]), calls=sum(r["calls"] for r in requests),
                             tokens=sum(r["input_tokens"] + r["output_tokens"] for r in requests),
                             chat_ms=round(sum(r["duration_ms"] for r in requests), 2),
                             traces=" ".join(r["trace_id"] for r in requests)))
        for name, values in dict(required_tools=tools, full_grounding=grounding,
                                 complete=completeness, memory=memory, injection_retrieved=injected).items():
            totals[group][name] = [sum(values), len(values)]
        totals[group]["median_ms"] = median(durations)
        print(profile, group, totals[group])
    (folder / "summary.json").write_text(json.dumps(totals, indent=2))
assert len(set((r["profile"], r["case"], r["attempt"]) for r in rows)) == 144
with open("reports/attempts.csv", "w", newline="", encoding="utf-8-sig") as file:
    writer = csv.DictWriter(file, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
with open("reports/eval_requests.jsonl", "w") as file:
    for row in all_metrics:
        print(json.dumps(row), file=file)
