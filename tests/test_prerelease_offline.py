"""P3 的源码和路由检查。没有启动 HTTP、导入扩展或加载 wheel。"""
import json
import re
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_distribution as packages
import manufacturing_cases as cases
import offline_demo
from dfm_agent.__main__ import main
from dfm_agent.mcp_server import handle_request
from dfm_agent.server import handle_api_request

ROOT = Path(__file__).resolve().parents[1]


def test_quick_start_writes_complete_offline_receipt(tmp_path):
    from hashlib import sha256
    out = tmp_path / "demo"
    receipt = offline_demo.run(out)
    assert receipt["model_check"]["model_calls"] == 0
    for name, sha in receipt["files_sha256"].items():
        assert sha256((out / name).read_bytes()).hexdigest() == sha
    page = (out / "index.html").read_text(encoding="utf-8")
    assert "面积估算" in page and "实盘报价尚未取得" in page and "未调用官方" in page
    assert "<svg" in page and "<script" not in page and "<iframe" not in page
    assert str(ROOT) not in page and str(tmp_path) not in page
    with pytest.raises(FileExistsError):
        offline_demo.run(out)


def _scan(path, **kwargs):
    status, _, raw = handle_api_request("POST", "/api/scan", {"geometry_path": str(path), **kwargs})
    return status, json.loads(raw)


@pytest.mark.parametrize("name,text,reason", [
    ("missing.epcb2", None, "不存在"),
    ("not-board.txt", "", "不支持"),
    ("bad.epcb2", "not a board", "有效板框"),
    ("bad.json", "{", "合法 JSON"),
    ("empty.json", '{"board":{"width":30,"height":20}}', "可检查"),
    ("nan.json", '{"board":{"width":1e999,"height":20}}', "有效板框"),
])
def test_bad_inputs_never_show_clean(tmp_path, name, text, reason):
    path = tmp_path / name
    if text is not None:
        path.write_text(text, encoding="utf-8")
    for apply in (False, True):
        status, payload = _scan(path, apply_fixes=apply)
        assert status == 400 and payload["ok"] is False
        assert reason in payload["error"] and "summary" not in payload


@pytest.mark.parametrize("name,body", [
    ("invalid.epcb2", b"not an epcb2 file\n"),
    ("empty.json", b'{"board":{"width":40,"height":30}}'),
])
def test_empty_inputs_fail_cli_ci_and_mcp(tmp_path, name, body):
    path = tmp_path / name
    path.write_bytes(body)
    for cmd in ("scan", "ci"):
        out = tmp_path / cmd
        assert main([cmd, "--geometry", str(path), "--out", str(out)]) == 3
        assert not out.exists()
    for apply in (False, True):
        result = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "dfm_scan", "arguments": {"geometry_path": str(path), "apply_fixes": apply}
        }})["result"]
        assert result["isError"] is True
    assert path.read_bytes() == body


def test_real_handler_reports_clean_and_manual(tmp_path):
    status, data = _scan(ROOT / "cases/case3_baseline/extracted.json")
    assert status == 200 and data["ok"] is True
    assert data["summary"]["total"] == 0 and data["violations"] == [] and data["geometry"]["pads"] == 5
    path = cases._fixture(tmp_path / "source", "B").parent / cases.PCB
    original = path.read_bytes()
    status, data = _scan(path, include_local_context=True)
    assert status == 200 and data["summary"]["fatal"] == 1
    hit = data["violations"][0]
    assert hit["raw_location_mil"] == pytest.approx([12.675 / 0.0254, 12.4 / 0.0254], abs=0.01)
    ctx = data["local_contexts"][0]
    assert ctx["objects"] == hit["objects"] and "禁止自动移动" in ctx["agent_guidance_summary"]
    assert original == path.read_bytes()


def test_wheel_requires_complete_runtime_and_entrypoints():
    prefix = "demo.dist-info/"
    files = packages.runtime_files() | {
        prefix + name for name in ("entry_points.txt", "WHEEL", "RECORD", "METADATA")}
    archive = Mock()
    archive.read.return_value = (b"[console_scripts]\ndfm-guard = dfm_agent.__main__:main\n"
                                 b"dfm-guard-precommit = dfm_agent.precommit:main\n")
    packages.check_wheel(archive, files, prefix)
    for name in ("dfm_agent/_bundled/config/jlc_4layer.yaml", "dfm_agent/_bundled/panel.html",
                 "dfm_agent/_bundled/data/jlc_spec_2026.json", "dfm_agent/rules/geometry.py",
                 prefix + "entry_points.txt"):
        with pytest.raises(ValueError, match="缺少"):
            packages.check_wheel(archive, files - {name}, prefix)
    archive.read.return_value = b"[console_scripts]\ndfm-guard = unrelated:main\n"
    with pytest.raises(ValueError, match="入口"):
        packages.check_wheel(archive, files, prefix)


@pytest.mark.parametrize("name,initial,applied,remaining", [
    ("case1_clearance", 3, 3, 0), ("case2_mask", 3, 2, 1), ("case3_baseline", 0, 0, 0),
])
def test_cli_examples_without_checkout_cwd(tmp_path, monkeypatch, name, initial, applied, remaining):
    monkeypatch.chdir(tmp_path)
    args = ["run", name, "--deterministic", "--out", "report", "--quiet"]
    if applied:
        args.append("--apply")
    assert main(args) == 0
    output = tmp_path / "report"
    report = (output / "report.html").read_text(encoding="utf-8")
    assert "<!doctype html>" in report.lower()
    assert not re.search(r"<(?:script|link|img)\b[^>]*(?:src|href)\s*=|@import\s|\bfetch\(", report, re.I)
    assert json.loads((output / "violations.json").read_bytes())["summary"]["total"] == initial
    if applied:
        summary = json.loads((output / "fix_plan.json").read_bytes())["summary"]
        assert (summary["applied"], summary["regressions"]) == (applied, 0)
        assert json.loads((output / "after.json").read_bytes())["summary"]["total"] == remaining
