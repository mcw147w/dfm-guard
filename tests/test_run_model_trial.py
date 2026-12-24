"""Synthetic local runner receipts only. No provider is contacted."""
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_model_trial as runner
import model_trial as model
from dfm_evidence import proof, read_json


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
