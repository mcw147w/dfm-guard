"""MCP 工具契约、路径解析和拼板输出回归。"""

import json
import os
import subprocess
import sys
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


def test_stdio_handles_utf8_and_content_lengths_on_non_utf8_pipes():
    # 模拟 Windows 宿主的 GBK 标准管道，连续发送中文 NDJSON 与多行字节帧。
    req = {"jsonrpc": "2.0", "id": "示例开发板", "method": "ping"}
    line = json.dumps(req, ensure_ascii=False).encode("utf-8")
    body = json.dumps(req, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode("utf-8")
    frame = b"Content-Length: %d\r\n\r\n" % len(body) + body
    proc = subprocess.run(
        [sys.executable, "-m", "dfm_agent", "mcp"],
        input=line + b"\n" + frame + frame,
        capture_output=True, check=True, timeout=20,
        env={**os.environ, "PYTHONIOENCODING": "gbk"},
    )
    result, pending = proc.stdout.split(b"\n", 1)
    assert json.loads(result)["id"] == req["id"]
    for _ in range(2):
        header, pending = pending.split(b"\r\n\r\n", 1)
        n = int(header.removeprefix(b"Content-Length: "))
        assert json.loads(pending[:n])["id"] == req["id"]
        pending = pending[n:]
    assert not pending


def test_diff_and_writeback_use_the_scanned_subboard(tmp_path, monkeypatch, simulated_format_pass):
    from dfm_agent.__main__ import main

    root = tmp_path / "project"
    pcb = root / "pcb"
    pcb.mkdir(parents=True)
    project = root / "demo.eprj3"
    project.write_text("{}", encoding="utf-8")
    (pcb / "A.epcb2").touch()
    board = (
        '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|\n'
        '{"type":"LAYER","id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}|\n'
        '{"type":"POLY","id":"OUT"}||{"layerId":11,"path":["R",0,1000,1000,1000]}|\n'
        '{"type":"LINE","id":"T"}||{"layerId":1,"netName":"VCC","width":3.1,'
        '"startX":200,"startY":200,"endX":600,"endY":200}|\n'
    ).encode("utf-8")
    # B 与 C 的图元 ID 相同，写错子板也会显示“已修复 1 条”。
    first, selected = pcb / "B.epcb2", pcb / "C.epcb2"
    first.write_bytes(board)
    selected.write_bytes(board.replace(b'"width":3.1', b'"width":3.2'))
    monkeypatch.chdir(tmp_path)
    diff = _data("dfm_diff", {"before_path": "project/demo.eprj3", "after_path": str(first)})
    assert diff["verdict"] == "unchanged" and diff["summary"]["before"]["fatal"] == 1

    pairs = []
    compare = mcp.validate_compare

    def record_pair(src, dest):
        pairs.append((src.resolve(), dest.resolve()))
        return compare(src, dest)

    monkeypatch.setattr(mcp, "validate_compare", record_pair)
    res = _data("dfm_writeback_project", {
        "geometry_path": str(selected), "source_project": "project/demo.eprj3", "out_dir": "copy",
    })
    target = tmp_path / "copy/pcb/C.epcb2"
    assert pairs == [(selected, target)]
    assert res["writeback"]["written_count"] == 1
    assert Path(res["writeback"]["project_path"]) == Path("copy/demo.eprj3")
    assert target.read_bytes() != selected.read_bytes()
    assert (tmp_path / "copy/pcb/B.epcb2").read_bytes() == first.read_bytes() == board

    assert main(["fix", "--project", str(selected), "--out", "cli", "--quiet"]) == 0
    assert (tmp_path / "cli/fixed_project/demo.eprj3").read_bytes() == project.read_bytes()
    assert (tmp_path / "cli/fixed_project/pcb/C.epcb2").read_bytes() == target.read_bytes()
    assert (tmp_path / "cli/fixed_project/pcb/B.epcb2").read_bytes() == board
    overlap = _call("dfm_writeback_project", {
        "geometry_path": str(selected), "source_project": str(project), "out_dir": str(root / "copy"),
    })
    assert overlap["isError"] and not (root / "copy").exists()


def test_writeback_refuses_unknown_or_mismatched_subboard_before_copy(tmp_path):
    project = "third_party/aidileide/case1-ra6e2-mcu-devboard/board/RA6E2.eprj3"
    other = "third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2"
    for geometry in ("cases/case3_baseline/extracted.json", other):
        res = _call("dfm_writeback_project", {
            "source_project": project, "geometry_path": geometry, "out_dir": str(tmp_path / "copy"),
        })
        assert res["isError"] and ".epcb2" in res["content"][0]["text"]
        assert not (tmp_path / "copy").exists()


def test_generate_project_uses_a_representable_grid_and_checks_before_copy(tmp_path, simulated_format_pass):
    from dfm_agent.epcb2 import parse_epcb2

    project = "third_party/aidileide/_fixtures/breath555-clean/breath555.eprj3"
    args = {"source_project": project, "out_dir": str(tmp_path / "panel")}
    multi = "third_party/aidileide/case1-ra6e2-mcu-devboard/board/RA6E2.eprj3"
    for invalid in ({"panel_w": 30}, {"cut": "stamp", "spacing": 0.1}, {"source_project": multi}):
        assert _call("panelize_generate_project", {**args, **invalid})["isError"]
        assert not (tmp_path / "panel").exists()
    # 这块样板的铜到板边小于 0.40 mm。默认 V-CUT 必须在复制前拒绝。
    rejected = _call("panelize_generate_project", args)
    assert rejected["isError"] and "V-CUT" in rejected["content"][0]["text"]
    assert not (tmp_path / "panel").exists()
    _data("panelize_generate_project", {**args, "cut": "stamp"})
    panel = parse_epcb2(tmp_path / "panel/pcb/pcb1.epcb2").panelize
    assert panel["horizontalStamp"]["on"] and panel["verticalStamp"]["on"]
    # 250×250 mm，扣除两侧工艺边后原朝向仅容纳 3 列。混排的 7 列无法原样写入。
    assert (panel["row"], panel["column"]) == (7, 3)
