"""Only generated receipts. No price request or remote model invocation."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_quotes as quotes
import model_trial as model
from dfm_evidence import digest, read_json


def put(path, obj):
    raw = json.dumps(obj, sort_keys=True).encode()
    path.write_bytes(raw)
    return {"path": path.name, "sha256": digest(raw)}


def test_estimates_do_not_become_quotes(tmp_path):
    out = tmp_path / "templates"
    estimates = quotes.prepare(out)
    assert estimates["kind"] == "area_estimates_only" and len(estimates["groups"]) == 3
    for group in estimates["groups"]:
        for p in group["alternatives"]:
            assert p["panels"] * p["rows"] * p["columns"] == group["qty"]
    assert estimates["groups"][2]["alternatives"][0]["estimated_fen"] == 10148
    with pytest.raises(ValueError):
        quotes.compare(out / "quotes.template.json")
    with pytest.raises(ValueError):
        quotes.compare(out / "estimates.json")


@pytest.fixture
def pair(tmp_path):
    out = tmp_path / "study"
    quotes.prepare(out)
    a, b = read_json(out / "quotes.template.json")["pairs"][0]
    for i, row in enumerate((a, b)):
        row.update(board_revision="fixture", date="2025-01-01", process="test", delivery="test",
                   supplier="test", tax_basis="test", fabrication_fen=100 + i, shipping_fen=10,
                   tax_fen=3, other_fen=0, evidence=put(tmp_path / str(i), {"synthetic": i}))
    return [a, b]


def test_negative_quote_delta_not_clamped(tmp_path, pair):
    path = tmp_path / "study.json"
    put(path, {"pairs": [pair]})
    result = quotes.compare(path)
    assert result["kind"] == "submitted_quotes_pending_review"
    assert result["groups"][0]["totals_fen"] == [113, 114]
    assert result["groups"][0]["delta_fen"] == -1
    (tmp_path / "0").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        quotes.compare(path)


@pytest.mark.parametrize("key,value", [
    ("qty", 61), ("layers", 4), ("thickness_mm", 1.0), ("tax_basis", "other"),
    ("supplier", "other"), ("delivery", "other"), ("date", "2025-01-02"),
    ("process", "other"), ("board_revision", "other"), ("panels", 1),
    ("shipping_fen", -1), ("other_fen", True), ("rows", 1.5), ("width_mm", 0),
    ("fabrication_fen", None), ("evidence", None),
])
def test_unusable_quote(tmp_path, pair, key, value):
    pair[1][key] = pair[0][key] if key == "evidence" else value
    path = tmp_path / "study.json"
    put(path, {"pairs": [pair]})
    with pytest.raises(ValueError):
        quotes.compare(path)


@pytest.fixture
def trial(tmp_path):
    out = tmp_path / "model"
    checks = model.prepare(out)
    assert checks["local_mcp_checks"] == 3 and checks["model_calls"] == 0
    assert b"_comment" not in (out / "questions/Q1.json").read_bytes()
    assert b"SILK_BAD" not in (out / "questions/Q2.json").read_bytes()
    path = out / "fixture.json"
    data = read_json(out / "trial.template.json")
    meta = dict(vendor="mock", model="fixture-1", host="local-test", protocol_sha256=data["protocol_sha256"])
    data.update(**meta, budget_micro_cny=5)
    truth = model._protocol()[1]
    for i, run in enumerate(data["runs"]):
        task, mode = run["task"], run["mode"]
        answer = dict(truth[task])
        answer["rules"] = list(reversed(answer["rules"]))
        if i == 0:
            answer["fatal"] = 0
        if i == 2:
            answer["applied"] = True
        if i == 5:
            answer["rules"] = ["trace_width", "trace_width"]
        log = dict(**meta, task=task, mode=mode, time="2025-01-01T01:00:00Z",
                   elapsed_ms=100, fee_micro_cny=1, status="ok", failure=None,
                   tool_status="unused" if mode == "without_tool" else "ok",
                   response=put(out / f"answer-{i}.json", answer))
        if i == 4:
            log.update(status="timeout", response=None, failure="fixture timeout")
        run["log"] = put(out / f"log-{i}.json", log)
    put(path, data)
    return path


def test_score_includes_invalid_timeout_wrong_and_cost(trial):
    report = model.score(trial)
    assert report["cohort"] == "public_development"
    assert [r["verdict"] for r in report["runs"]] == [
        "wrong", "correct", "invalid_answer", "correct", "timeout", "invalid_answer"]
    assert report["summary"]["with_tool"]["tool_successes"] == 3
    assert report["summary"]["with_tool"]["accuracy"] == pytest.approx(2 / 3)
    assert report["summary"]["without_tool"]["api_success_rate"] == pytest.approx(2 / 3)
    assert report["tool_access_gain_pp"] == 66.67
    assert report["total_micro_cny"] == 6 and report["over_budget"]


@pytest.mark.parametrize("change", ["missing", "duplicate", "leaked", "response", "question", "version", "fee"])
def test_invalid_trial_rejected(trial, change):
    data = read_json(trial)
    runs = data["runs"]
    if change == "missing":
        runs.pop()
    elif change == "duplicate":
        runs[-1] = runs[0]
    elif change in ("leaked", "fee"):
        log = trial.parent / runs[0]["log"]["path"]
        receipt = read_json(log)
        receipt.update({"tool_status": "ok"} if change == "leaked" else {"fee_micro_cny": -1})
        runs[0]["log"] = put(log, receipt)
    elif change == "version":
        data["protocol_sha256"] = "0" * 64
    else:
        target = "answer-1.json" if change == "response" else "questions/Q1.json"
        (trial.parent / target).write_bytes(b"{}")
    put(trial, data)
    with pytest.raises(ValueError):
        model.score(trial)
