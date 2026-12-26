"""Synthetic local runner receipts only. No provider is contacted."""
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_model_trial as runner
import model_trial as model
from dfm_evidence import digest, proof, read_json


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*a, **kw):
        pytest.fail("network access")
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(runner, "_post", forbidden)


@pytest.fixture
def paths(tmp_path):
    src = tmp_path / "prep"
    model.prepare(src)
    return ["--prepared", str(src), "--out", str(tmp_path / "result")]


def test_loopback_real_mode_boundaries(paths, monkeypatch):
    params = paths + ["--vendor", "fixture", "--model", "fixture-Q4", "--context-limit", "8192"]
    for extra in (["--local-port", "0"], ["--local-port", "65536"],
                  ["--local-port", "19001", "--base-url", "https://example.com"],
                  ["--local-port", "19001", "--max-budget-cny", "1"]):
        with pytest.raises(ValueError):
            runner.run(runner.parse(params + extra))
    sent = []

    def reply(url, body, key):
        assert key is None and url == "http://127.0.0.1:19001/v1/chat/completions"
        assert body["temperature"] == 0 and body["seed"] == 42
        if "tools" in body:
            assert body["tool_choice"] == "required"
        else:
            assert body["response_format"]["json_schema"]["schema"] == model.SCHEMA
        task = ("Q1", "Q2", "Q3")[len(sent) // 3]
        sent.append(task)
        return {**runner._mock(body, task), "usage": dict(prompt_tokens=1, completion_tokens=1),
                "model": body["model"]}

    monkeypatch.setattr(runner, "_post", reply)
    result = runner.run(runner.parse(params + ["--local-port", "19001"]))
    assert len(sent) == result["model_calls"] == 9
    score = model.score(Path(paths[3]) / "trial.json")
    assert score["host"] == "llama.cpp-loopback" and score["total_micro_cny"] == 0
    assert score["summary"]["with_tool"]["tool_successes"] == 3
    assert not score["over_budget"]


def test_mock_pair_no_network_no_writeback(paths):
    src, out = Path(paths[1]), Path(paths[3])
    def snapshot():
        return {p: p.read_bytes() for p in src.rglob("*") if p.is_file()}
    before = snapshot()
    assert runner.main(paths) == 0 and not out.exists()
    assert runner.main(paths + ["--mock"]) == 0 and before == snapshot()
    score = model.score(out / "trial.json")
    assert score["runner_kind"] == "mock" and score["total_micro_cny"] == 0
    assert score["summary"]["with_tool"]["tool_successes"] == 3
    assert score["summary"]["with_tool"]["accuracy"] == 1
    for run in score["runs"]:
        receipt = read_json(proof(out, run["log"]))
        record = receipt["record"]
        assert record["kind"] == "mock"
        assert str(src) not in str(record) and str(out) not in str(record)
        calls = record["calls"]
        assert ("tools" in calls[0]["request"]) == (run["mode"] == "with_tool")
        assert len(calls) == (2 if run["mode"] == "with_tool" else 1)
        if run["mode"] == "with_tool":
            assert record["tool_receipt"]["unchanged"] is True
    with pytest.raises(FileExistsError):
        runner.run(runner.parse(paths + ["--mock"]))


@pytest.mark.parametrize("flag,value", [("--vendor", "FakeAnThRoPiC"), ("--model", "vendor/ClAuDe-test"),
                                        ("--base-url", "https://example.invalid/cl%61ude")])
def test_permitted_vendors_only(flag, value):
    with pytest.raises(SystemExit, match="MITNC-1.0"):
        runner.main(["--prepared", "unused", flag, value])


def test_changed_question_never_sent(paths):
    (Path(paths[1]) / "questions/Q1.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="changed"):
        runner.run(runner.parse(paths + ["--mock"]))
    assert not Path(paths[3]).exists()


@pytest.mark.parametrize("bad", [{"geometry_path": "../unrelated"}, {"sarif_out": "bad"},
                                 {"apply_fixes": 1}, {"profile": "jlc_4layer"}])
def test_no_passthrough(bad, monkeypatch):
    monkeypatch.setattr(runner.mcp_server, "handle_request", lambda *a: pytest.fail("tool invoked"))
    args = {**runner._arguments("Q1"), **bad}
    with pytest.raises(ValueError, match="unexpected"):
        runner._mcp(dict(id="1", type="function", function=dict(name="dfm_scan",
                    arguments=json.dumps(args))), "Q1", {})


def simulated(paths, budget="0.000012"):
    return runner.parse(paths + ["--live", "--base-url", "https://example.invalid/v1",
        "--vendor", "fixture", "--model", "fixture-v1", "--max-budget-cny", budget,
        "--context-limit", "10", "--max-tokens", "2", "--input-micro-per-token", "1",
        "--output-micro-per-token", "1", "--api-key-env", "TEST_TRIAL_SECRET"])


def test_reserve_before_call_and_before_followup(paths, monkeypatch):
    with pytest.raises(ValueError, match="budget"):
        runner.run(simulated(paths, "0.000011"))
    monkeypatch.setenv("TEST_TRIAL_SECRET", "private-test-value")
    sent = []
    def local(endpoint, body, secret):
        sent.append(body)
        task = "Q1"
        return {**runner._mock(body, task), "usage": dict(prompt_tokens=1, completion_tokens=1)}
    monkeypatch.setattr(runner, "_post", local)
    info = runner.run(simulated(paths, "0.000014"))
    assert info["stopped"] and len(sent) == 2
    out = Path(paths[3])
    score = model.score(out / "trial.json")
    assert score["total_micro_cny"] == 4 and score["runs"][1]["failure"] == "budget"
    assert all(b"private-test-value" not in p.read_bytes() for p in out.rglob("*.json"))


def test_unpriced_timeout_stops_and_cost_stays_unknown(paths, monkeypatch):
    monkeypatch.setenv("TEST_TRIAL_SECRET", "secret-test")
    def timeout(*args):
        raise TimeoutError("secret-test")
    monkeypatch.setattr(runner, "_post", timeout)
    info = runner.run(simulated(paths))
    assert info["stopped"] and info["model_calls"] == 1
    out = Path(paths[3])
    score = model.score(out / "trial.json")
    assert score["total_micro_cny"] is score["over_budget"] is None
    assert score["runs"][0]["verdict"] == "timeout"
    assert "secret-test" not in str(score)


def test_live_requires_key_and_rates(paths, monkeypatch):
    monkeypatch.delenv("TEST_TRIAL_SECRET", raising=False)
    with pytest.raises(ValueError, match="key unavailable"):
        runner.run(simulated(paths))
    with pytest.raises(ValueError, match="budget"):
        runner.run(runner.parse(paths + ["--live"]))


@pytest.fixture
def empty_trial(paths, monkeypatch):
    """Synthetic billed transport. Four zero-byte completions, three successful tool calls."""
    def local(endpoint, body, secret):
        prompt = body["messages"][0]["content"]
        task = next(q for q in ("Q1", "Q2", "Q3") if f"\n\n{q}.json\n" in prompt)
        reply = runner._mock(body, task)
        reply["usage"] = dict(prompt_tokens=1, completion_tokens=1)
        if "tools" not in body and (len(body["messages"]) == 1 or task == "Q3"):
            choice = reply["choices"][0]
            choice["finish_reason"] = "length"
            choice["message"]["content"] = ""
        return reply

    monkeypatch.setenv("TEST_TRIAL_SECRET", "fixture-only")
    monkeypatch.setattr(runner, "_post", local)
    info = runner.run(simulated(paths, "0.000028"))
    assert info["model_calls"] == 9 and not info["stopped"]
    return Path(paths[3]) / "trial.json"


def test_empty_length_is_a_billed_failure_not_missing_evidence(empty_trial):
    score = model.score(empty_trial)
    assert [r["verdict"] for r in score["runs"]] == [
        "truncated", "correct", "truncated", "correct", "truncated", "truncated"]
    assert score["total_micro_cny"] == 18 and score["over_budget"] is False
    for mode, expected, fee in [("without_tool", 0, 6), ("with_tool", 2 / 3, 12)]:
        group = score["summary"][mode]
        assert group["n"] == 3 and group["accuracy"] == group["api_success_rate"] == expected
        assert group["fee_micro_cny"] == fee
    assert score["summary"]["with_tool"]["tool_successes"] == 3
    for row in score["runs"]:
        if row["verdict"] == "truncated":
            log = read_json(proof(empty_trial.parent, row["log"]))
            assert log["status"] == "error" and log["failure"] == "truncated" and not row["api_ok"]
            reply = log["record"]["calls"][-1]["response"]
            assert reply["usage"] == dict(prompt_tokens=1, completion_tokens=1)
            assert reply["choices"][0]["finish_reason"] == "length"
            assert reply["choices"][0]["message"]["content"] == ""
            assert (empty_trial.parent / log["response"]["path"]).read_bytes() == b""
            with pytest.raises(ValueError, match="empty evidence"):
                proof(empty_trial.parent, log["response"])


def test_nonempty_length_blank_and_invalid_answers(paths, monkeypatch):
    original = runner._mock
    def local(body, task):
        reply = original(body, task)
        choice = reply["choices"][0]
        if "tools" in body:
            return reply
        if len(body["messages"]) == 1:
            choice["message"]["content"] = {"Q1": " \r\n\t", "Q2": '{"fatal":', "Q3": None}[task]
        elif task == "Q1":
            choice["finish_reason"] = "length"  # Even a complete, correct object is truncated.
        elif task == "Q2":
            choice["finish_reason"] = "length"
            choice["message"]["content"] = '{"fatal":'
        return reply

    monkeypatch.setattr(runner, "_mock", local)
    runner.run(runner.parse(paths + ["--mock"]))
    score = model.score(Path(paths[3]) / "trial.json")
    assert [r["verdict"] for r in score["runs"]] == [
        "empty_answer", "truncated", "invalid_answer", "truncated", "empty_answer", "correct"]
    assert [r["api_ok"] for r in score["runs"]] == [False] * 5 + [True]


def test_empty_stop_and_truncated_tool_call_never_invoke_tool(paths, monkeypatch):
    original = runner._mock
    def local(body, task):
        reply = original(body, task)
        choice = reply["choices"][0]
        if "tools" in body:
            choice["finish_reason"] = "length"
        else:
            choice["message"]["content"] = ""
        return reply

    monkeypatch.setattr(runner, "_mock", local)
    monkeypatch.setattr(runner, "_mcp", lambda *a: pytest.fail("truncated call executed"))
    runner.run(runner.parse(paths + ["--mock"]))
    result = model.score(Path(paths[3]) / "trial.json")
    assert [r["verdict"] for r in result["runs"]] == ["empty_answer", "truncated"] * 3
    assert all(not r["api_ok"] and r["tool_status"] == "unused" for r in result["runs"])


@pytest.mark.parametrize("change", [
    "missing", "bad_hash", "wrong_path", "missing_reply", "fake_content", "fake_status",
    "fake_finish", "missing_usage", "damaged_success", "log_hash", "wrong_question", "fake_null",
])
def test_reject_inconsistent_receipts_even_with_rehashed_log(empty_trial, change):
    root = empty_trial.parent
    trial = read_json(empty_trial)
    ref = trial["runs"][int(change == "damaged_success")]["log"]
    log = read_json(proof(root, ref))
    answer = log["response"]
    reply = log["record"]["calls"][-1]["response"]
    if change == "missing":
        (root / answer["path"]).unlink()
    elif change == "bad_hash":
        answer["sha256"] = "0" * 64
    elif change == "wrong_path":
        answer["path"] = "answers/Q2-without_tool.json"  # Same empty digest, different question.
    elif change == "missing_reply":
        log["record"]["calls"][-1]["response"] = None
    elif change == "wrong_question":
        log["record"] = read_json(proof(root, trial["runs"][2]["log"]))["record"]
    elif change == "fake_null":
        log["response"] = None
        reply["choices"][0]["message"]["content"] = None
    elif change == "fake_content":
        reply["choices"][0]["message"]["content"] = "not empty"
    elif change == "fake_status":
        log.update(status="ok", failure=None)
    elif change == "fake_finish":
        reply["choices"][0]["finish_reason"] = "stop"
    elif change == "missing_usage":
        del reply["usage"]
    elif change == "damaged_success":
        (root / answer["path"]).write_bytes(b"")
        answer["sha256"] = digest(b"")
    elif change == "log_hash":
        ref["sha256"] = "0" * 64
    raw = model._encode(log)
    (root / ref["path"]).write_bytes(raw)
    if change != "log_hash":
        ref["sha256"] = digest(raw)
    empty_trial.write_bytes(model._encode(trial))
    with pytest.raises(ValueError):
        model.score(empty_trial)
