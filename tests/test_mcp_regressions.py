"""MCP 工具契约、路径解析和拼板输出回归。"""

import json
from pathlib import Path

from dfm_agent import mcp_server as mcp


def _call(name, arguments):
    return mcp.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })["result"]


def _data(name, arguments):
    result = _call(name, arguments)
    assert not result["isError"], result
    return json.loads(result["content"][0]["text"])


def test_initialize_checks_client_name_and_active_runtime_independently(monkeypatch):
    def initialize(name):
        return mcp.handle_request({
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"clientInfo": {"name": name, "version": "1.0"}},
        })

    monkeypatch.delenv("DFM_GUARD_AUDIT_LOG", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "example")
    for client in ("Antigravity", "Cursor", "Codex", "pytest"):
        assert "result" in initialize(client)
    for key, value in (("CLAUDECODE", "1"), ("CLAUDE_CODE_ENTRYPOINT", "cli")):
        monkeypatch.setenv(key, value)
        assert initialize("MCP Host")["error"]["code"] == -32051
        monkeypatch.delenv(key)


def test_invalid_arguments_are_rejected_before_dispatch(monkeypatch):
    inputs = {
        "dfm_rules": [],
        "dfm_scan": {"geometry_path": " "},
        "dfm_diff": {"before_path": "a.json", "after_path": None},
        "dfm_cost_quote": {"board_w": float("nan"), "board_h": 40},
        "dfm_local_context": {"geometry_path": "a.json", "max_items": -1},
        "dfm_smt_audit": {"geometry_path": "a.json", "rail_mm": float("inf")},
        "dfm_writeback_project": {"geometry_path": "a.json", "source_project": "a", "out_dir": ""},
        "validate_epcb2": {"file_path": "a.epcb2", "before_path": ""},
        "panelize_solve": {"board_w": 20, "board_h": 30, "spacing": -1},
        "panelize_yin_yang": {"board_w": 20, "board_h": 30, "layers": False},
        "panelize_multi_board": {"boards": [{"name": "A", "w": 10, "h": 20, "qty": 1.5}]},
        "panelize_export_fab_package": {"mode": "multi", "boards": [], "zip_out": "a.zip"},
        "panelize_generate_project": {"source_project": "a", "out_dir": "b", "overwrite": "false"},
        "panelize_merge_projects": {"project_paths": "a.eprj3", "out_dir": "b"},
    }
    assert set(inputs) == set(mcp._HANDLERS) == set(mcp._INPUT_SCHEMAS)
    assert "spacing" not in mcp._INPUT_SCHEMAS["dfm_smt_audit"]["properties"]
    for name, args in inputs.items():
        monkeypatch.setitem(mcp._HANDLERS, name, lambda args: {})
        response = _call(name, args)
        assert response["isError"] and "arguments" in response["content"][0]["text"], name


def test_external_cwd_input_priority_and_output_location(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rel = Path("cases/case1_clearance/extracted.json")
    args = {"geometry_path": str(rel), "junit_out": "scan.xml"}
    assert _data("dfm_scan", args)["summary"]["fatal"] == 3
    assert (tmp_path / "scan.xml").is_file()
    rel.parent.mkdir(parents=True)
    rel.write_bytes((mcp._REPO_ROOT / "cases/case3_baseline/extracted.json").read_bytes())
    assert _data("dfm_scan", args)["summary"]["fatal"] == 0


def test_infeasible_panels_do_not_report_unwritten_files(tmp_path):
    paths = {k: str(tmp_path / k) for k in ("dxf_out", "gerber_out", "drill_out", "pack_zip_out")}
    for name in ("panelize_solve", "panelize_yin_yang", "panelize_multi_board"):
        args = {"board_w": 500, "board_h": 500}
        if name == "panelize_multi_board":
            args = {"boards": [{"name": "A", "w": 500, "h": 500}]}
        if name == "panelize_yin_yang":
            args["html_out"] = str(tmp_path / "report.html")
        data = _data(name, {**args, **paths})
        assert not data["ok"] and data["reason"]
        for key in ("html_report", "dxf_export", "gerber_export", "drill_export", "fab_package_zip"):
            assert data[key] is None
    assert not list(tmp_path.iterdir())


def test_yin_yang_checks_geometry_and_final_paired_layout():
    board = "third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2"
    result = _data("panelize_yin_yang", {"geometry_path": board})
    assert result["dfm_check"]["geometry_checked"]
    assert not result["dfm_check"]["vcut_safe"]
    assert result["dfm_check"]["recommended_cut"] == "stamp"
    # 原始三列 90 mm，阴阳拼去掉末列后为 60 mm，低于 V-CUT 夹持下限。
    narrow = _data("panelize_yin_yang", {
        "board_w": 30, "board_h": 30, "panel_w": 90, "panel_h": 90, "rail": 0, "spacing": 0,
    })
    assert narrow["panel_w"] == 60
    assert narrow["dfm_check"]["size_issues"]
