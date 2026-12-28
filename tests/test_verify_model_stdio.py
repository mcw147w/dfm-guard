"""Offline client contract, including refusal of model-controlled paths."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_model_stdio as client


@pytest.mark.parametrize("case", client.CASES)
def test_real_stdio_counts_and_detail_comparison(case):
    ref = client.receipt(case)
    assert ref["total"] == len(ref["issues"])
    assert client.verdict({**ref, "issues": ref["issues"][::-1]}, ref) == "pass"
    assert client.verdict({**ref, "cost": False}, ref) == "counts"
    assert client.verdict({**ref, "issues": [{}]}, ref) == "details"
    if ref["issues"]:
        altered = [dict(i) for i in ref["issues"]]
        altered[0]["fix_hint"] = "omit numbers"
        assert client.verdict({**ref, "issues": altered}, ref) == "details"


def test_stdio_allowlist_and_replay():
    case = client.CASES[0]
    args = client.arguments(case)
    spec = client.rpc()["dfm_scan"]
    model = "offline-test"
    first = client.prompt(model, case, spec)
    assert first["tool_choice"] == "auto"
    assert set(first["tools"][0]["function"]["parameters"]["properties"]) == set(args)

    def request(values):
        return dict(finish_reason="tool_calls", message=dict(role="assistant", content=None, tool_calls=[
            dict(type="function", id="id-1", function=dict(name="dfm_scan", arguments=json.dumps(values)))]))

    for changed in [{"geometry_path": "../other.json"}, {"apply_fixes": 1}, {"out_dir": "."}]:
        with pytest.raises(ValueError):
            client.authorized(request({**args, **changed}), case)
    c = request(args)
    ref = client.receipt(case)
    second = client.followup(first, c["message"], "id-1", ref)
    d = dict(finish_reason="stop", message=dict(role="assistant", content=json.dumps(ref)))
    log = [dict(request=b, response=dict(model=model, choices=[r])) for b, r in [(first, c), (second, d)]]
    assert client.evaluate(case, model, spec, log) == "pass"
    second["messages"][-1]["content"] = "{}"
    with pytest.raises(ValueError, match="altered"):
        client.evaluate(case, model, spec, log)
