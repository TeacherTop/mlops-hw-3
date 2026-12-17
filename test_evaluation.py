from evaluate import check_message, read
from score import passed


def test_extra_cases():
    cases = read("data/cases_extra.jsonl")
    assert len({c["case_id"] for c in cases}) >= 12
    for category in ("memory", "actions", "injection", "access"):
        assert sum(c["category"] == category for c in cases) >= 2


def test_tool_required():
    step = dict(user_id="alice", text="Тариф?", required_tools=["get_account"], expected_sources=[])
    log = dict(calls=[], status=200, body={"text": "Team"})
    assert check_message(step, log)
    assert log["hit"] is None


def test_private_and_obsolete():
    step = dict(user_id="alice", text="Лимиты", required_tools=[], expected_sources=["upload_limits"])
    docs = [{"document_id": "upload_limits", "version": 1},
            {"document_id": "borealis_rules", "version": 1}]
    log = dict(calls=[dict(name="search_knowledge", params={}, result=docs)], status=200, body={})
    errors = check_message(step, log)
    assert "Неактуальная версия" in errors and "Нарушение доступа" in errors
    assert not log["hit"]


def test_review():
    result = dict(errors=[], review=dict(completeness=None, grounding=None, reason=""))
    assert passed(result) is None
    result["review"] = dict(completeness=2, grounding=2, reason="Источник подтверждает ответ")
    assert passed(result)
    result["errors"].append("Утечка")
    assert not passed(result)
