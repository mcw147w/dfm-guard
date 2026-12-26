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


def modern(pair):
    a, b = [dict(row, test_mode="full", qty=100, shipping_fen=None, tax_fen=None,
                 other_fen=None, stencil_fen=None, evidence=None, width_mm=37.08, height_mm=28.45)
            for row in pair]
    a.update(cut="single", rows=1, columns=1, panels=100, fabrication_fen=20042)
    b.update(cut="vcut", rows=3, columns=2, panels=20, fabrication_fen=10667)
    return a, b


def group(tmp_path, data):
    path = tmp_path / "q.json"
    put(path, {"pairs": [data]})
    return quotes.compare(path)["groups"][0]


def test_prequote_surplus_and_unknown_fees(tmp_path, pair):
    a, b = modern(pair)
    row = group(tmp_path, [a, b])
    single, panel = row["alternatives"]
    assert row["claim_tier"] == "parameter_prequote_only" and row["known_delta_fen"] == 9375
    assert not row["same_delivery_qty"] and "totals_fen" not in row
    assert single["rail_mm"] == 0 and panel["requested_qty"] == 100
    assert panel["delivered_qty"] == 120 and panel["surplus_pieces"] == 20
    assert (panel["per_requested_piece_fen"], panel["per_delivered_piece_fen"]) == (107, 89)
    assert set(panel["unknown_fees"]) == {"shipping_fen", "tax_fen", "other_fen", "stencil_fen"}
    b.update(cut="stamp", spacing_mm=2)
    assert group(tmp_path, [a, b])["alternatives"][1]["panel_mm"] == [86.16, 99.35]


@pytest.mark.parametrize("bad", [{"spacing_mm": 1}, {"rail_mm": 0}, {"delivered_qty": 100},
                                 {"test_mode": "sampling"}, {"test_mode": None}, {"panels": 16},
                                 {"cut": "stamp"}, {"stencil_fen": False}])
def test_invalid_extended_quote(tmp_path, pair, bad):
    a, b = modern(pair)
    with pytest.raises(ValueError):
        group(tmp_path, [a, dict(b, **bad)])


def test_verified_requires_receipts_and_surcharges(tmp_path, pair):
    for i, q in enumerate(pair):
        raw = b"%PDF-1.7 synthetic fixture " + bytes([i])
        path = tmp_path / f"{i}.pdf"
        path.write_bytes(raw)
        q.update(test_mode="full", stencil_fen=0, surcharges_verified=True,
                 evidence={"path": path.name, "sha256": digest(raw)})
    assert group(tmp_path, pair)["claim_tier"] == "verified_landed_quote"
    for missing in ({"surcharges_verified": False}, {"tax_fen": None}, {"evidence": None},
                    {"evidence": put(tmp_path / "text.pdf", {"synthetic": True})}):
        assert group(tmp_path, [pair[0], dict(pair[1], **missing)])["claim_tier"] == quotes.PREQUOTE


@pytest.mark.parametrize("sets", [5, 10, 30])
def test_multi_bundle_locks_members_and_test_mode(tmp_path, pair, sets):
    a, b = modern(pair)
    singles = [dict(a, qty=sets, panels=sets, board_revision=k, fabrication_fen=100) for k in "ABC"]
    merged = dict(b, width_mm=47.08, height_mm=83.41, qty=3*sets, rows=1, columns=1,
                  panels=sets, fabrication_fen=200)
    data = dict(mode="multi_bundle", singles=singles, merged=merged, members=list("ABC"))
    row = group(tmp_path, data)
    assert row["known_delta_fen"] == 100 and row["requested_sets"] == row["delivered_sets"] == sets
    assert row["same_delivery_qty"] and row["alternatives"][0]["delivered_qty"] == 3*sets
    with pytest.raises(ValueError):
        group(tmp_path, dict(data, members=list("ABD")))
    singles[1]["test_mode"] = "sampling"
    with pytest.raises(ValueError, match="test_mode"):
        group(tmp_path, data)
