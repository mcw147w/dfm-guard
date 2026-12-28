"""官方格式校验离线契约。只使用临时合成工程与进程替身。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from dfm_agent import mcp_server, server, validate
from dfm_agent.__main__ import main

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ci
import compare_validation
import manufacturing_cases as cases
import real_boards_verify
import validate_panel


GOOD = {"ok": True, "problems": []}
WARN = {"severity": "warning", "code": "SCHEMA_REQUIRED", "field": "foo"}
ERROR = {"severity": "error", "code": "BAD_REF"}
INFO = {"severity": "info", "code": "REF_UNVERIFIABLE"}
BAD = {"ok": False, "problems": [ERROR]}
STATES = {
    "passed": GOOD,
    "failed": BAD,
    "execution_failed": subprocess.TimeoutExpired("fake", 1),
    "unavailable": FileNotFoundError("fake"),
}


@pytest.fixture(autouse=True)
def mock_process(monkeypatch):
    """返回队列为空即失败，不透传任何进程。"""
    calls = []
    queue = []

    def run(args, **kwargs):
        assert args[1:4] == ["format", "validate", "--file"]
        assert Path(args[4]).is_file()
        calls.append((args, kwargs))
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, subprocess.CompletedProcess):
            return reply
        stdout = reply if isinstance(reply, str) else json.dumps(reply)
        return subprocess.CompletedProcess(args, 0, stdout=stdout)

    monkeypatch.setattr(subprocess, "run", run)

    def simulate(*items):
        queue.extend(items)
        return calls

    yield simulate
    assert not queue, "存在未使用的响应，请核对校验次数"


@pytest.fixture
def project(tmp_path):
    path = cases._fixture(tmp_path / "src", "C")
    board = path.parent / cases.PCB
    before = board.read_bytes()
    yield path, board
    assert board.read_bytes() == before


def test_discovery_does_not_execute_and_exe_precedence(monkeypatch, project, mock_process):
    monkeypatch.setenv("LCEDA_EXE", "configured")
    monkeypatch.setattr(validate.shutil, "which", lambda name: "found" if name == "chosen" else None)
    assert not validate.cli_available() and validate.cli_available("chosen")
    calls = mock_process({"ok": True, "value": GOOD}, GOOD)
    pcb = project[1]
    assert validate.validate_file(pcb, timeout=7, lenient=False).passed
    assert validate.validate_file(pcb, exe="chosen").passed
    assert [args[0] for args, _ in calls] == ["configured", "chosen"]
    assert calls[0][1]["timeout"] == 7 and "--lenient" not in calls[0][0]
    assert calls[1][0][-2:] == ["--lenient", "true"]


@pytest.mark.parametrize("reply", [
    PermissionError(), OSError(), subprocess.SubprocessError(), UnicodeError(), RuntimeError(),
    {"status": "error", "value": GOOD}, {"errors": 2, "value": GOOD},
    {"problems": [ERROR], "value": GOOD},
    subprocess.CompletedProcess([], 2, stdout=json.dumps(GOOD)),
    subprocess.CompletedProcess([], -1, stdout=json.dumps(BAD)),
    "", "junk", "null", "[]", '{"ok":false,"ok":true,"problems":[]}',
    '{"ok":true,"problems":[],"x":NaN}', {}, {"ok": True}, {"ok": 1, "problems": []},
    {"ok": False, "value": GOOD}, {"error": "failed", "value": GOOD},
    {"success": False, "value": GOOD}, {"value": None}, {"ok": False, "problems": []},
    {"ok": True, "problems": [ERROR]}, {"ok": True, "problems": [None]},
    {"ok": True, "problems": [{}]}, {"ok": True, "problems": [dict(WARN, code=[])]},
    {"ok": True, "problems": [dict(WARN, severity="fatal")]},
    dict(GOOD, truncated=True), dict(GOOD, hasMore=True), dict(GOOD, errors=1),
    dict(GOOD, warnings="0"), dict(GOOD, totalProblems=10), dict(GOOD, problems=[WARN, WARN]),
    dict(GOOD, errorCount=2), dict(GOOD, problemsTruncated=True), dict(GOOD, total=1),
])
def test_malformed_or_incomplete_never_passes(project, mock_process, reply):
    mock_process(reply)
    v = validate.validate_file(project[1], max_problems=2)
    assert v.status == "execution_failed" and v.reason
    assert v.ok is None and v.to_dict()["errors"] is None and not v.passed


@pytest.mark.parametrize("stage", ["before", "after"])
@pytest.mark.parametrize("state", ["execution_failed", "unavailable"])
def test_incomplete_comparison_has_no_delta(project, mock_process, stage, state):
    mock_process(*([GOOD] if stage == "after" else []), STATES[state])
    c = validate.compare(project[1], project[1])
    assert c.status == state and c.reason and not c.clean and not c.passed
    assert c.delta_total is c.delta_errors is c.to_dict()["new_codes"] is None
    assert "增量" not in c.summary()
    assert (c.after is None) == (stage == "before")


def test_missing_pair_is_not_a_zero_delta(project):
    for pair in ((None, project[1]), (project[1], None)):
        c = validate.compare(*pair)
        assert c.status == "execution_failed" and c.delta_total is None and not c.passed


@pytest.mark.parametrize("before,after,clean,passed", [
    (BAD, BAD, True, False),
    (BAD, GOOD, True, True),
    (GOOD, BAD, False, False),
    (dict(GOOD, problems=[WARN]), dict(GOOD, problems=[dict(WARN, field="other")]), False, False),
    (dict(GOOD, problems=[WARN, dict(WARN, code="W2")]), dict(GOOD, problems=[WARN, WARN]), False, False),
    (dict(GOOD, problems=[WARN]), dict(GOOD, problems=[dict(WARN, line=45)]), True, True),
    (dict(GOOD, problems=[WARN]), {"ok": False, "problems": [WARN]}, False, False),
])
def test_absolute_vs_incremental(project, mock_process, before, after, clean, passed):
    mock_process(before, {"value": after})
    c = validate.compare(project[1], project[1])
    assert c.completed and c.clean is clean and c.passed is passed
    assert c.to_dict()["after"]["ok"] is after["ok"]
    assert c.status == ("passed" if passed else "failed")


def _command(mode, project, tmp):
    src, pcb = map(str, project)
    out = str(tmp / "output")
    return {
        "scan": ["scan", "--geometry", pcb, "--source-project", src, "--apply",
                 "--write-project", out, "--out", str(tmp / "report")],
        "fix": ["fix", "--project", src, "--out", out],
        "panelize": ["panelize", "--project", src, "--generate", out],
        "mix-panel": ["mix-panel", "--project-board", src, "--generate", out, "--cut", "stamp"],
    }[mode]


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("mode,key", [
    ("scan", "writeback_validation"), ("fix", "official_validate"),
    ("panelize", "generated_validation"), ("mix-panel", "generated_validation"),
])
def test_cli_json_and_saved_status(tmp_path, project, mock_process, capsys, mode, key, state):
    calls = mock_process(*([] if mode == "mix-panel" else [GOOD]), STATES[state])
    rc = main(_command(mode, project, tmp_path) + ["--json", "--exe", "chosen"])
    output = capsys.readouterr()
    data = json.loads(output.out)
    assert data[key]["status"] == state, output
    assert data["ok"] is (state == "passed") and rc == (0 if data["ok"] else 1)
    assert all(args[0] == "chosen" for args, _ in calls)
    if mode == "fix":
        assert json.loads((tmp_path / "output/fix_summary.json").read_bytes()) == data
    if mode == "mix-panel":
        assert data["packing_ok"] is True


@pytest.mark.parametrize("mode", ["scan", "fix", "panelize", "mix-panel"])
@pytest.mark.parametrize("state,label", [("unavailable", "不可用"), ("execution_failed", "执行失败"),
                                         ("failed", "校验未通过"), ("passed", "校验通过")])
def test_cli_text(tmp_path, project, mock_process, capsys, mode, state, label):
    mock_process(*([] if mode == "mix-panel" else [GOOD]), STATES[state])
    rc = main(_command(mode, project, tmp_path))
    out = capsys.readouterr().out
    assert rc == (0 if state == "passed" else 1)
    assert label in out
    if rc:
        assert "校验通过" not in out and "可进入下单" not in out


@pytest.mark.parametrize("mode", ["scan", "fix"])
def test_cli_quiet_failure(tmp_path, project, mock_process, capsys, mode):
    mock_process(PermissionError())
    assert main(_command(mode, project, tmp_path) + ["--quiet"]) == 1
    assert not capsys.readouterr().out


@pytest.mark.parametrize("as_json", [True, False])
def test_explicit_opt_out_is_business_success_only(tmp_path, project, capsys, as_json):
    args = _command("panelize", project, tmp_path) + ["--no-validate"]
    assert main(args + (["--json"] if as_json else [])) == 0
    out = capsys.readouterr().out
    if as_json:
        data = json.loads(out)
        assert data["validation_skipped"] and data["generated_validation"] is None
    else:
        assert "未校验" in out and "校验通过" not in out


@pytest.mark.parametrize("cut,rows", [("vcut", 3), ("stamp", 2)])
@pytest.mark.parametrize("full", [False, True])
def test_same_grid_for_all_three_writers(project, tmp_path, capsys, mock_process, cut, rows, full):
    """同一板、同一参数的 CLI、MCP、轻桥应写出同一内容并检查正确的副本。"""
    from dfm_agent.epcb2 import parse_epcb2

    calls = mock_process(*([GOOD] * 6))
    src, pcb = project
    cmd = _command("panelize", project, tmp_path)
    assert main(cmd + ["--json", "--panel-w", "100", "--panel-h", "100", "--cut", cut]
                + (["--all-objects"] if full else [])) == 0
    cli = json.loads(capsys.readouterr().out)
    err, mcp = _tool("panelize_generate_project", {
        "source_project": str(src), "out_dir": str(tmp_path / "mcp"),
        "all_objects": full,
        "cut": cut, "panel_w": 100, "panel_h": 100, "thickness_mm": 1.6,
    })
    assert not err
    status, _, raw = server.handle_api_request("POST", "/api/panel-project", {
        "project_path": str(src), "out_dir": str(tmp_path / "bridge"), "rows": rows,
        "all_objects": full,
        "cols": 2, "cut": cut, "thickness_mm": 1.6,
    })
    bridge = json.loads(raw)
    assert status == 200 and bridge["ok"]
    assert cli["generated_validation"] == mcp["validation"] == bridge["validation"]
    assert ci._panel_passed(json.dumps(cli))
    dest = [tmp_path / folder / cases.PCB for folder in ("output", "mcp", "bridge")]
    assert [Path(a[4]) for a, _ in calls] == [p for target in dest for p in (pcb, target)]
    assert len({p.read_bytes() for p in dest}) == 1
    parsed = parse_epcb2(dest[0]).panelize
    assert parsed["on"] and (parsed["row"], parsed["column"]) == (rows, 2)
    assert parsed["onlyOutline"] is (not full)
    assert parsed["horizontalStamp"]["on"] is (cut == "stamp")
    assert parsed["rowSpacing"] == pytest.approx((1.6 if cut == "stamp" else 0) / 0.0254, abs=0.001)


@pytest.mark.parametrize("bad", ["record", "undersize", "edge", "cut"])
def test_cross_entry_preflight_refuses_before_copy_and_validation(tmp_path, bad, capsys):
    src = cases._fixture(tmp_path / "invalid", "C")
    pcb = src.parent / cases.PCB
    if bad == "record":
        with pcb.open("ab") as f:
            f.write(b'{"type":"PANELIZE","id":"extra"}||{"on":false}|\n')
    if bad == "edge":
        with pcb.open("ab") as f:
            f.write(b'{"type":"LINE","id":"edge"}||{"layerId":1,"netName":"GND",'
                    b'"width":5,"startX":8,"startY":500,"endX":500,"endY":500}|\n')
    raw = pcb.read_bytes()
    spacing = 1.6 if bad == "cut" else 0
    height = 50 if bad == "undersize" else 100
    cmd = _command("panelize", (src, pcb), tmp_path)
    assert main(cmd + ["--json", "--panel-w", "100", "--panel-h", str(height),
                       "--spacing", str(spacing)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert not data["ok"] and data["generated"] is None and data["generated_validation"] is None
    out = tmp_path / "output"
    common = {"out_dir": str(out), "spacing": spacing, "cut": "vcut"}
    result = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "panelize_generate_project", "arguments": {
            **common, "source_project": str(src), "panel_w": 100, "panel_h": height,
        }},
    })["result"]
    assert result["isError"]
    status, _, body = server.handle_api_request("POST", "/api/panel-project", {
        **common, "project_path": str(src), "rows": 1 if bad == "undersize" else 3, "cols": 2,
    })
    assert status == 400 and not json.loads(body)["ok"]
    assert not out.exists() and pcb.read_bytes() == raw


def test_thin_panel_refused_before_copy_or_validation(tmp_path, project):
    args = _command("panelize", project, tmp_path)
    assert main(args + ["--no-validate", "--thickness", "0.5"]) == 1
    out = tmp_path / "output"
    params = {"out_dir": str(out), "thickness_mm": 0.5, "source_project": str(project[0])}
    response = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "panelize_generate_project", "arguments": params},
    })["result"]
    assert response["isError"] and "板厚" in response["content"][0]["text"]
    params["project_path"] = params.pop("source_project")
    status, _, raw = server.handle_api_request("POST", "/api/panel-project", params)
    assert status == 400 and "板厚" in json.loads(raw)["error"]
    assert not out.exists()


def test_no_implicit_bypass_or_extra_validation(tmp_path, project):
    assert main(["mix-panel", "--board", "A:40x30", "--generate", str(tmp_path / "output")]) == 2
    assert main(_command("panelize", project, tmp_path) + ["--yin-yang"]) == 2
    assert main(_command("scan", project, tmp_path) + ["--dry-run"]) == 0
    for cmd in ("scan", "ci"):
        assert main([cmd, "--geometry", str(project[1]), "--out", str(tmp_path / cmd)]) == 0
    assert not (tmp_path / "output").exists()


def _tool(name, args):
    result = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}
    })["result"]
    return result["isError"], json.loads(result["content"][0]["text"])


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("paired", [False, True])
def test_mcp_query_separates_tool_errors_from_negative_results(project, mock_process, paired, state):
    args = {"file_path": str(project[1])}
    if paired:
        args["before_path"] = args["file_path"]
        mock_process(GOOD)
    mock_process(STATES[state])
    error, data = _tool("validate_epcb2", args)
    assert data["status"] == state
    assert error is (state in ("execution_failed", "unavailable"))


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("name", ["panelize_generate_project", "panelize_merge_projects", "dfm_writeback_project"])
def test_mcp_generation_gate(tmp_path, project, mock_process, name, state):
    args = {"out_dir": str(tmp_path / "output")}
    if name == "panelize_merge_projects":
        args["project_paths"] = [str(project[0])]
    else:
        mock_process(GOOD)
        args["source_project"] = str(project[0])
        if name == "dfm_writeback_project":
            args["geometry_path"] = str(project[1])
    mock_process(STATES[state])
    error, data = _tool(name, args)
    assert error is (state != "passed") and data["ok"] is not error
    assert data["validation"]["status"] == state
    assert bool(data.get("error")) == error
    assert "generated" in data or "writeback" in data


@pytest.mark.parametrize("state,expected", [("passed", 200), ("failed", 422),
                                            ("execution_failed", 502), ("unavailable", 503)])
def test_bridge_in_process(tmp_path, project, mock_process, state, expected):
    mock_process(GOOD, STATES[state])
    status, _, raw = server.handle_api_request("POST", "/api/panel-project", {
        "project_path": str(project[0]), "out_dir": str(tmp_path / "output"), "rows": 3, "cols": 2,
    })
    data = json.loads(raw)
    assert status == expected and data["ok"] is (state == "passed"), data
    assert data["validation"]["status"] == state and Path(data["result"]).is_file()
    assert bool(data.get("error")) == (status != 200)


@pytest.mark.parametrize("state", STATES)
def test_diagnostic_scripts_use_the_same_gate(project, monkeypatch, mock_process, state):
    pcb = project[1]
    monkeypatch.setattr(compare_validation, "ORIG", pcb)
    monkeypatch.setattr(compare_validation, "GEN", pcb)
    monkeypatch.setattr(validate_panel, "CASES", [("synthetic", pcb)])
    mock_process(GOOD, GOOD, GOOD, STATES[state], STATES[state])
    assert compare_validation.main() == validate_panel.main() == int(state != "passed")


@pytest.mark.parametrize("prior,remaining,expected", [
    ([], [WARN], False),                            # 2 个错误改成 1 个同码警告
    ([WARN], [WARN, WARN], False),                 # 3 → 2，同码警告 1 → 2
    ([INFO], [INFO, INFO], False),                 # 同码 info 也不能用减少的错误抵消
    ([WARN, dict(WARN, code="Y")], [WARN, WARN], False),  # 警告总数未变，X 替换 Y
    ([WARN], [dict(WARN, field="other")], False),  # 同码位置替换
    ([WARN], [WARN], True),                        # 仅消除原有错误
    ([WARN, WARN], [WARN], True),                  # 原有警告减少
])
def test_ci_recomputes_clean_when_total_falls(project, mock_process, prior, remaining, expected):
    error = dict(WARN, severity="error")
    mock_process({"ok": False, "problems": [error, error, *prior]},
                 {"ok": True, "problems": remaining})
    result = validate.compare(project[1], project[1])
    assert result.delta_total < 0 and result.delta_errors == -2 and not result.new_codes
    assert result.clean is expected and result.passed is expected and result.after.passed
    check = result.to_dict()
    data = {"ok": result.passed, "generated": "test.eprj3", "validation_skipped": False,
            "generated_validation": check}
    assert ci._panel_passed(json.dumps(data)) is expected
    # 即使上游错误标成成功，也要根据次数独立拒绝。
    data["ok"] = True
    check.update(status="passed", clean=True, ok=True)
    assert ci._panel_passed(json.dumps(data)) is expected
    assert "field" not in json.dumps(check["instance_counts"])
    check["instance_counts"] = []
    assert not ci._panel_passed(json.dumps(data))


def test_41128_summary_and_ci_preserve_info(project, mock_process):
    """按 07/08 的计数和字段缩减，仅保留校验所需字段。"""
    counts = {"error": 0, "warning": 311, "info": 1,
              "byCode": {"SCHEMA_REQUIRED": 311, "REF_UNVERIFIABLE": 1}}
    valid = {"ok": True, "problems": [WARN] * 311 + [INFO], "summary": counts}
    bad = {"ok": False, "problems": [*valid["problems"], dict(ERROR, code="HEAD_NOT_JSON")],
           "summary": dict(counts, error=1, byCode=dict(counts["byCode"], HEAD_NOT_JSON=1))}
    mock_process({"ok": True, "value": bad}, {"ok": True, "value": valid})
    result = validate.compare(project[1], project[1])
    assert result.before.status == "failed" and result.after.passed and result.passed
    assert result.after.problems == valid["problems"]
    assert (result.after.total, result.after.warnings, result.after.info) == (312, 311, 1)
    check = result.to_dict()
    assert check["after"]["byCode"] == counts["byCode"]
    assert [r for r in check["instance_counts"] if r["severity"] == "info"] == [
        dict(INFO, before=1, after=1)]
    data = {"ok": True, "generated": "demo.eprj3", "validation_skipped": False,
            "generated_validation": check}
    assert ci._panel_passed(json.dumps(data))
    # 总量与代码集合不变，也必须与实例分组的级别及每码次数相符。
    for change in ({"info": 0, "warnings": 312},
                   {"byCode": {"SCHEMA_REQUIRED": 310, "REF_UNVERIFIABLE": 2}},
                   {"info": True}, {"byCode": {"SCHEMA_REQUIRED": 311, "REF_UNVERIFIABLE": True}}):
        forged = dict(check, after={**check["after"], **change})
        assert not ci._panel_passed(json.dumps(dict(data, generated_validation=forged)))


@pytest.mark.parametrize("change", [
    {"warning": 2, "info": 0}, {"info": True}, {"info": -1}, {"byCode": None},
    {"byCode": {"SCHEMA_REQUIRED": 2}}, {"byCode": {"SCHEMA_REQUIRED": 1, "REF_UNVERIFIABLE": True}},
    {"byCode": {"SCHEMA_REQUIRED": 1, "REF_UNVERIFIABLE": 1, "EXTRA": 0}},
])
def test_summary_requires_exact_severity_and_code_counts(project, mock_process, change):
    summary = {"error": 0, "warning": 1, "info": 1,
               "byCode": {"SCHEMA_REQUIRED": 1, "REF_UNVERIFIABLE": 1}}
    mock_process({"ok": True, "value": {"ok": True, "problems": [WARN, INFO],
                                        "summary": {**summary, **change}}})
    assert validate.validate_file(project[1]).status == "execution_failed"


def test_implicit_truncation_when_not_at_requested_limit(project, mock_process):
    summary = {"error": 1, "warning": 671, "info": 1,
               "byCode": {"HEAD_NOT_JSON": 1, "SCHEMA_REQUIRED": 671, "REF_UNVERIFIABLE": 1}}
    mock_process({"ok": True, "value": {"ok": False, "summary": summary,
                                        "problems": [dict(ERROR, code="HEAD_NOT_JSON")] + [WARN] * 499}})
    result = validate.validate_file(project[1], max_problems=1000)
    assert result.status == "execution_failed" and "500" in result.reason and "673" in result.reason
    assert result.to_dict()["info"] is None and result.to_dict()["byCode"] is None


def test_ci_accepts_repaired_file_with_legacy_warning(project, mock_process):
    mock_process({"ok": False, "problems": [WARN, ERROR]}, {"ok": True, "problems": [WARN]})
    check = validate.compare(project[1], project[1])
    assert ci._panel_passed(json.dumps({"ok": True, "generated": "demo.eprj3",
                                        "validation_skipped": False, "generated_validation": check.to_dict()}))


def test_missing_inputs_prevent_ci_or_board_success(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "STEPS", [])
    monkeypatch.setattr(ci, "REFERENCE", tmp_path / "absent")
    assert ci.main() == 1
    monkeypatch.setattr(real_boards_verify, "ROOT", tmp_path)
    assert real_boards_verify.main() == 1


def test_incomplete_historical_results_are_not_proof():
    from generate_benchmarks import render_markdown
    report = render_markdown([], [], [])
    assert "脚本不执行官方格式校验" in report and "触及上限，增量未知" in report


def test_unreadable_board_rejected_before_writeback(tmp_path):
    source = cases._fixture(tmp_path / "bad", "A")
    pcb = source.parent / cases.PCB
    pcb.write_bytes(b"bad")
    out = tmp_path / "dest"
    assert main(["fix", "--project", str(pcb), "--out", str(out)]) == 3
    assert not (out / "fixed_project").exists()
    result = mcp_server.handle_request({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "dfm_writeback_project", "arguments": {
            "geometry_path": str(pcb), "source_project": str(source), "out_dir": str(out / "copy"),
        }},
    })["result"]
    assert result["isError"] and not (out / "copy").exists()


@pytest.mark.parametrize("case", ["passed", "unavailable", "execution_failed", "failed",
                                  "bad_json", "skipped", "empty", "nonzero", "timeout", "exception",
                                  "no_baseline", "bad_after", "false_zero", "bad_delta",
                                  "no_counts", "added_code", "missing_reason", "before_failed"])
def test_ci_requires_consistent_receipt_and_exit_zero(tmp_path, monkeypatch, project, case):
    monkeypatch.setattr(ci, "STEPS", [])
    monkeypatch.setattr(ci, "REFERENCE", project[0])
    sample = validate.ValidateResult(True, True)
    check = validate.CompareResult(True, sample, sample).to_dict()
    data = {"ok": True, "generated": "copy.eprj3", "validation_skipped": False,
            "generated_validation": check}
    if case in STATES:
        check["status"] = case
    if case == "no_baseline":
        check["before"] = None
    if case == "bad_after":
        check["after"]["available"] = False
    if case == "false_zero":
        check["after"]["errors"] = 1
        check["delta_errors"] = 1
    if case == "bad_delta":
        check["delta_total"] = -1
    if case == "no_counts":
        check["after"].pop("total")
    if case == "added_code":
        check["before"].update(total=1, warnings=1, codes=["W1"])
        check["after"].update(total=1, warnings=1, codes=["W2"])
    if case == "missing_reason":
        check.pop("reason")
    if case == "before_failed":
        check["before"]["status"] = "execution_failed"
    if case == "skipped":
        data["validation_skipped"] = True
    stdout = {"bad_json": "bad", "empty": "{}"}.get(case, json.dumps(data))

    def simulate_ci(args, **kwargs):
        assert args[3] == "panelize" and "--no-validate" not in args and kwargs["timeout"] > 0
        if case == "timeout":
            raise subprocess.TimeoutExpired(args, 1)
        if case == "exception":
            raise OSError()
        return subprocess.CompletedProcess(args, int(case == "nonzero"), stdout=stdout)

    monkeypatch.setattr(subprocess, "run", simulate_ci)
    assert ci.main() == int(case != "passed")


@pytest.mark.parametrize("state", STATES)
def test_real_board_driver_on_synthetic_tree(tmp_path, monkeypatch, mock_process, state):
    monkeypatch.setattr(real_boards_verify, "ROOT", tmp_path)
    for folder, name in [
        ("third_party/aidileide/case4-4layer-294part-audit/board", "prompt-badge-4layer"),
        ("third_party/aidileide/_fixtures/breath555-clean", "breath555"),
        (".cowork-temp/real_boards/industrial_dualldo", None),
        (".cowork-temp/real_boards/mosfet_loadswitch", None),
        (".cowork-temp/real_boards/blink_baseline", None),
    ]:
        src = cases._fixture(tmp_path / folder, "C")
        if name:
            src.rename(src.with_name(name + ".eprj3"))
    # 前五组完全正常，最后混拼单独注入负面结果。
    mock_process(*([GOOD] * 11), STATES[state])
    assert real_boards_verify.main() == int(state != "passed")


@pytest.mark.parametrize("w,h,nx,ny,axis", [
    (100, 100, 2, 3, "vertical"), (170, 100, 4, 3, "vertical"),
    (130, 130, 3, 4, "horizontal"),
])
def test_yin_yang_native_cli_mcp_match(project, tmp_path, capsys, mock_process, w, h, nx, ny, axis):
    from dfm_agent.epcb2 import parse_epcb2

    src, _ = project
    mock_process(*([GOOD] * 6))
    cmd = _command("panelize", project, tmp_path)
    assert main(cmd + ["--json", "--yin-yang", "--all-objects", "--panel-w", str(w),
                       "--panel-h", str(h)]) == 0
    cli = json.loads(capsys.readouterr().out)
    err, mcp = _tool("panelize_generate_project", {
        "source_project": str(src), "out_dir": str(tmp_path / "mcp"),
        "all_objects": True, "yin_yang": True, "panel_w": w, "panel_h": h,
    })
    assert not err and cli["ok"] and mcp["ok"]
    assert cli["generated_validation"] == mcp["validation"]
    assert cli["symmetry_axis"] == mcp["symmetry_axis"] == axis
    assert len(cli["slots"]) == nx * ny
    assert cli["dfm_check"]["guide"] == mcp["dfm_check"]["guide"]
    target = tmp_path / "output" / cases.PCB
    assert target.read_bytes() == (tmp_path / "mcp" / cases.PCB).read_bytes()
    status, _, raw = server.handle_api_request("POST", "/api/panel-project", {
        "project_path": str(src), "out_dir": str(tmp_path / "bridge"),
        "rows": ny, "cols": nx, "mirror_axis": axis, "all_objects": True,
    })
    assert status == 200 and json.loads(raw)["ok"], raw
    assert target.read_bytes() == (tmp_path / "bridge" / cases.PCB).read_bytes()
    panel = parse_epcb2(target).panelize
    assert (panel["column"], panel["row"]) == (nx, ny)
    assert panel["mirrorBoard"] and not panel["onlyOutline"]
    assert panel["mirrorEvenCol"] == (axis == "vertical")
    assert panel["mirrorEvenRow"] == (axis == "horizontal")
    assert panel["evenColRotation"] == panel["evenRowRotation"] == 0
    marks = [[d * 0.0254 for d in row] for row in panel["markPosition"]]
    assert len(marks) == 4
    for top, right, bottom, left in marks:
        assert min(top, bottom, left, right) == pytest.approx(3.9, abs=1e-5)
        assert top + bottom == pytest.approx(cli["panel_h"], abs=1e-5)
        assert left + right == pytest.approx(cli["panel_w"], abs=1e-5)
    if axis == "horizontal":
        holes = [[d * 0.0254 for d in row] for row in panel["positionHolePosition"]]
        assert len(holes) == 4
        for points in (marks, holes):
            assert points[1][1] - points[0][3] == pytest.approx(5, abs=1e-5)
            for (t, r, b, l), flipped in zip(points[:2], points[2:]):
                assert flipped == pytest.approx((b, r, t, l), abs=1e-5)
        for mark, hole in zip(marks, holes):
            assert abs(mark[3] - hole[3]) == pytest.approx(5, abs=1e-5)
            assert min(hole) == pytest.approx(2.5, abs=1e-5)
    else:
        assert panel["positionHolePosition"] is None
        assert marks[2][3] - marks[0][3] == pytest.approx(5, abs=1e-5)
        for (t, r, b, l), flipped in zip(marks[::2], marks[1::2]):
            assert flipped == pytest.approx((t, l, b, r), abs=1e-5)
    for slot in cli["slots"]:
        assert (slot["side"] == "TOP") == (slot["col" if panel["mirrorEvenCol"] else "row"] % 2 == 0)


def test_yin_yang_missing_inputs_stop_before_copy(project, tmp_path, capsys):
    cmd = _command("panelize", project, tmp_path) + [
        "--yin-yang", "--all-objects", "--panel-w", "100", "--panel-h", "100"]
    assert main(cmd + ["--strict-panel"]) == 1
    assert "待核" in capsys.readouterr().err
    for flag in ({"all_objects": False}, {"all_objects": True, "strict_panel": True}):
        result = mcp_server.handle_request({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "panelize_generate_project", "arguments": {
                "source_project": str(project[0]), "out_dir": str(tmp_path / "output"),
                "yin_yang": True, **flag,
            }},
        })["result"]
        assert result["isError"]
        text = result["content"][0]["text"]
        assert ("待核" if flag.get("strict_panel") else "all_objects") in text
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("state", ["failed", "execution_failed", "unavailable"])
def test_yin_yang_unvalidated_copy_not_published(project, tmp_path, capsys, mock_process, state):
    mock_process(GOOD, STATES[state])
    cmd = _command("panelize", project, tmp_path)
    assert main(cmd + ["--json", "--yin-yang", "--all-objects", "--pack-zip", str(tmp_path / "out.zip")]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False and data["generated_validation"]["status"] == state
    assert not (tmp_path / "out.zip").exists()


def test_regular_grid_clears_existing_flip_settings(project, tmp_path, capsys, mock_process):
    from dfm_agent.epcb2 import parse_epcb2

    mock_process(*([GOOD] * 4))
    cmd = _command("panelize", project, tmp_path)
    assert main(cmd + ["--json", "--yin-yang", "--all-objects"]) == 0
    yy = json.loads(capsys.readouterr().out)
    dest = tmp_path / "normal"
    assert main(["panelize", "--project", yy["generated"], "--generate", str(dest), "--all-objects"]) == 0
    panel = parse_epcb2(dest / cases.PCB).panelize
    assert not any(panel[k] for k in ("mirrorBoard", "mirrorEvenRow", "mirrorEvenCol",
                                       "evenRowRotation", "evenColRotation"))


@pytest.mark.parametrize("extra", [
    {"mirror_axis": "diagonal"}, {"mirror_axis": "vertical", "cols": 3},
    {"mirror_axis": "horizontal", "rows": 3}, {"mirror_axis": "vertical", "all_objects": False},
    {"mirror_axis": "vertical", "strict_panel": True}, {"yin_yang": True},
    {"mirror_axis": "vertical", "rail": 3.0}, {"strict_panel": "false"},
])
def test_bridge_rejects_ambiguous_mirrors_before_writing(project, tmp_path, extra):
    out = tmp_path / "new"
    status, _, _ = server.handle_api_request("POST", "/api/panel-project", {
        "project_path": str(project[0]), "out_dir": str(out), "cols": 2, "rows": 4,
        "all_objects": True, **extra,
    })
    assert status == 400 and not out.exists()


def test_multilayer_mirror_needs_manual_layer_mapping(tmp_path, capsys):
    src = cases._fixture(tmp_path / "multilayer", "C")
    pcb = src.parent / cases.PCB
    with pcb.open("a", encoding="utf-8") as stream:
        stream.write('\n{"type":"LAYER","id":"L16"}||{"layerId":16,"layerType":"INNER","use":true}|\n')
    cmd = _command("panelize", (src, pcb), tmp_path)
    assert main(cmd + ["--yin-yang", "--all-objects"]) == 1
    assert "双层" in capsys.readouterr().err and not (tmp_path / "output").exists()
