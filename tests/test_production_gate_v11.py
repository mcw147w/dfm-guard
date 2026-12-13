"""v11 生产门禁深化回归测试。

覆盖：
  1. VcutMargin 内部 V-CUT 线对走线（铜层）与过孔 0.40mm 距离检查（修复漏报，非铜丝印不误报）
  2. `dfm-guard ci` 接入 `--baseline` / `--fail-on`（退出码、SARIF suppressions、JUnit skipped、JSON baseline_gate）
  3. JSON 输出 `schema_version` 版本化与 `deterministic_sha256()` 确定性摘要
  4. MCP Server `dfm_smt_audit` 工艺预设透传与异常输入结构化错误契约
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from dfm_agent.config import load_config
from dfm_agent.extractor import load_geometry
from dfm_agent.mcp_server import handle_request
from dfm_agent.models import Board, Geometry, Point, SCHEMA_VERSION, Track, Via
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    return subprocess.run(
        [sys.executable, "-m", "dfm_agent", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


def test_vcut_interior_line_catches_close_tracks_and_vias():
    cfg = load_config()
    board = Board(width=100.0, height=100.0, is_panel=True, vcut_enabled=True)
    setattr(board, "vcut_lines", [("v", 50.0)])

    # 1) 铜走线距内部 V-CUT 0.30mm (<0.40) -> 必须报违例；0.45mm -> 合规；丝印层走线 -> 忽略
    t_bad = Track(id="T_VCUT_BAD", net="N1", width=0.20, pts=[Point(50.40, 10.0), Point(50.40, 40.0)], layer="top")
    t_ok = Track(id="T_VCUT_OK", net="N1", width=0.20, pts=[Point(50.55, 10.0), Point(50.55, 40.0)], layer="top")
    t_silk = Track(id="T_SILK", net="", width=0.15, pts=[Point(50.10, 10.0), Point(50.10, 40.0)], layer="top_silk")

    res_bad = scan(Geometry(board=board, tracks=[t_bad]), cfg=cfg, only=["vcut_margin"])
    assert len(res_bad.violations) == 1
    assert "T_VCUT_BAD" in res_bad.violations[0].objects

    res_ok = scan(Geometry(board=board, tracks=[t_ok, t_silk]), cfg=cfg, only=["vcut_margin"])
    assert len(res_ok.violations) == 0

    # 2) 过孔外径 0.50mm（半径 0.25mm）：中心距 50.0 为 0.55mm -> 边距 0.30mm (<0.40) 违例；中心距 0.70mm -> 边距 0.45mm 合规
    v_bad = Via(id="V_VCUT_BAD", net="N1", x=50.55, y=25.0, drill=0.30, pad=0.50)
    v_ok = Via(id="V_VCUT_OK", net="N1", x=50.70, y=25.0, drill=0.30, pad=0.50)

    assert len(scan(Geometry(board=board, vias=[v_bad]), cfg=cfg, only=["vcut_margin"]).violations) == 1
    assert len(scan(Geometry(board=board, vias=[v_ok]), cfg=cfg, only=["vcut_margin"]).violations) == 0


def test_ci_command_honors_baseline_fail_on_sarif_junit_and_sha256(tmp_path: Path):
    case1 = str(ROOT / "cases" / "case1_clearance" / "extracted.json")
    bl_file = tmp_path / "case1.baseline.json"

    # 先保存 case1 的存量基线
    p_save = _run_cli("baseline", "save", "--geometry", case1, "--out", str(bl_file))
    assert p_save.returncode == 0, p_save.stderr
    assert bl_file.exists()

    sarif_path = tmp_path / "ci.sarif"
    junit_path = tmp_path / "ci.xml"

    # 用 --fail-on new-fatal 跑 ci：存量全部被抑制 -> 退出码 0，SARIF 带 suppressions，JUnit 全 skipped 且 failures=0
    p_ci = _run_cli(
        "ci",
        "--geometry", case1,
        "--out", str(tmp_path / "out_ci"),
        "--baseline", str(bl_file),
        "--fail-on", "new-fatal",
        "--sarif", str(sarif_path),
        "--junit", str(junit_path),
        "--deterministic",
        "--json",
    )
    assert p_ci.returncode == 0, p_ci.stderr
    payload = json.loads(p_ci.stdout)
    assert payload["schema_version"] == SCHEMA_VERSION
    assert payload["baseline_gate"]["suppressed"] == 3
    assert payload["baseline_gate"]["new_fatal"] == 0
    assert len(payload["deterministic_sha256"]) == 64

    sarif = json.loads(sarif_path.read_text(encoding="utf-8"))
    sarif_results = sarif["runs"][0]["results"]
    assert len(sarif_results) == 3
    assert all("suppressions" in r for r in sarif_results)

    jroot = ET.fromstring(junit_path.read_text(encoding="utf-8"))
    assert int(jroot.attrib["failures"]) == 0
    assert int(jroot.attrib["skipped"]) >= 1

    # 默认 --fail-on fatal 仍返回 1
    p_ci_fatal = _run_cli(
        "ci",
        "--geometry", case1,
        "--out", str(tmp_path / "out_ci_fatal"),
        "--baseline", str(bl_file),
        "--fail-on", "fatal",
    )
    assert p_ci_fatal.returncode == 1


def test_schema_version_and_deterministic_sha256_stability():
    cfg = load_config()
    geo = load_geometry(snapshot=str(ROOT / "cases" / "case1_clearance" / "extracted.json"))
    r1 = scan(geo, cfg=cfg)
    r2 = scan(geo, cfg=cfg)

    d1 = r1.to_dict(deterministic=True)
    assert d1["schema_version"] == "1.0.0"
    assert r1.deterministic_sha256() == r2.deterministic_sha256()
    assert len(r1.deterministic_sha256()) == 64


def test_mcp_smt_audit_profile_and_error_contract():
    # 1) 正常调用：jlc_6layer 预设可透传
    resp_ok = handle_request({
        "jsonrpc": "2.0",
        "id": 101,
        "method": "tools/call",
        "params": {
            "name": "dfm_smt_audit",
            "arguments": {
                "geometry_path": str(ROOT / "cases" / "case3_baseline" / "extracted.json"),
                "profile": "jlc_6layer",
            },
        },
    })
    assert resp_ok is not None
    assert resp_ok["result"]["isError"] is False
    data = json.loads(resp_ok["result"]["content"][0]["text"])
    assert "readiness_score" in data
    assert "fiducial_count" in data

    # 2) 非法 profile 返回结构化 isError=True 而非未捕获异常
    resp_bad_prof = handle_request({
        "jsonrpc": "2.0",
        "id": 102,
        "method": "tools/call",
        "params": {
            "name": "dfm_scan",
            "arguments": {
                "geometry_path": str(ROOT / "cases" / "case3_baseline" / "extracted.json"),
                "profile": "nonexistent_profile_xyz",
            },
        },
    })
    assert resp_bad_prof is not None
    assert resp_bad_prof["result"]["isError"] is True
