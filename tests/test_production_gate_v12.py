"""v12 生产门禁与可观测性回归测试。

覆盖：
  1. `dfm-guard rules --json` / `--profile jlc_6layer` / `--profile jlc_2026q1` 与非法 profile 错误码
  2. `FixRun.action_breakdown` 透出到 `scan --apply --json` stdout 与 `write_fix_run()` 生成的 `fix_plan.json`
  3. `config/jlc_2026q1.yaml` 通过 `load_config(profile="jlc_2026q1")` 加载且与 `jlc_default` 核心工艺阈值一致
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from dfm_agent.config import REQUIRED_KEYS, load_config
from dfm_agent.extractor import load_geometry
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.reporter import write_fix_run

ROOT = Path(__file__).resolve().parents[1]

RULE_REQUIRED_FIELDS = (
    "id",
    "name",
    "default_severity",
    "effective_severity",
    "basis",
    "source_url",
)

ACTION_BREAKDOWN_FIELDS = (
    "applied_total",
    "applied_by_action",
    "rolled_back_count",
    "manual_handoff_count",
    "manual_total_count",
    "manual_ratio",
)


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


def _assert_rules_schema(payload: dict) -> dict[str, dict]:
    assert payload["schema_version"] == "1.0.0"
    assert payload["count"] == 15
    rules = payload["rules"]
    assert isinstance(rules, list)
    assert len(rules) == 15
    by_id: dict[str, dict] = {}
    for entry in rules:
        for field in RULE_REQUIRED_FIELDS:
            assert field in entry, f"规则 {entry.get('id')} 缺少字段 {field}"
        assert isinstance(entry["id"], str) and entry["id"]
        assert isinstance(entry["name"], str) and entry["name"]
        assert isinstance(entry["basis"], str) and entry["basis"]
        assert isinstance(entry["source_url"], str) and entry["source_url"].startswith("https://")
        by_id[entry["id"]] = entry
    return by_id


def _assert_action_breakdown(bd: dict) -> None:
    for field in ACTION_BREAKDOWN_FIELDS:
        assert field in bd, f"action_breakdown 缺少字段 {field}"
    assert isinstance(bd["applied_total"], int)
    assert isinstance(bd["applied_by_action"], dict)
    assert isinstance(bd["rolled_back_count"], int)
    assert isinstance(bd["manual_handoff_count"], int)
    assert isinstance(bd["manual_total_count"], int)
    assert isinstance(bd["manual_ratio"], (int, float))
    assert sum(bd["applied_by_action"].values()) == bd["applied_total"]
    assert bd["rolled_back_count"] + bd["manual_handoff_count"] == bd["manual_total_count"]
    assert 0.0 <= bd["manual_ratio"] <= 1.0


def test_rules_json_default_schema():
    proc = _run_cli("rules", "--json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    by_id = _assert_rules_schema(payload)
    assert payload["config"]["profile"] == "jlc_default"
    assert "0.10 mm" in by_id["trace_width"]["basis"]
    assert "0.20 mm" in by_id["drill_to_copper"]["basis"]


def test_rules_json_jlc_6layer_profile_basis():
    proc = _run_cli("rules", "--profile", "jlc_6layer", "--json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    by_id = _assert_rules_schema(payload)
    assert payload["config"]["profile"] == "jlc_6layer"

    # trace_width: "嘉立创官方工艺：最小线宽物理极限 0.09 mm（低于极限无法生产）"
    trace_basis = by_id["trace_width"]["basis"]
    assert "0.09 mm" in trace_basis

    # drill_to_copper: "嘉立创官方工艺：钻孔壁到异网铜皮外层最小 0.20 mm / 内层最小 0.17 mm"
    drill_basis = by_id["drill_to_copper"]["basis"]
    assert "外层最小 0.20 mm" in drill_basis
    assert "内层最小 0.17 mm" in drill_basis


def test_rules_json_jlc_2026q1_profile_metadata():
    proc = _run_cli("rules", "--profile", "jlc_2026q1", "--json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    _assert_rules_schema(payload)
    assert payload["config"]["profile"] == "jlc_2026q1"
    assert payload["config"]["version"] == "2026Q1-jlc-verified"
    assert payload["config"]["effective_date"] == "2026-01-01"


def test_rules_invalid_profile_returns_nonzero():
    proc = _run_cli("rules", "--profile", "nonexistent_profile_v12", "--json")
    assert proc.returncode != 0
    assert "Traceback" not in proc.stderr, proc.stderr
    assert proc.stderr.strip() != ""


def test_scan_apply_json_exposes_action_breakdown_and_fix_plan(tmp_path: Path):
    case1 = str(ROOT / "cases" / "case1_clearance" / "extracted.json")
    out_dir = tmp_path / "scan_apply_out"
    proc = _run_cli(
        "scan",
        "--geometry",
        case1,
        "--apply",
        "--json",
        "--out",
        str(out_dir),
    )
    assert proc.returncode in (0, 1), proc.stderr

    payload = json.loads(proc.stdout)
    assert "action_breakdown" in payload
    _assert_action_breakdown(payload["action_breakdown"])

    fix_plan_path = out_dir / "fix_plan.json"
    assert fix_plan_path.exists()
    fix_plan = json.loads(fix_plan_path.read_text(encoding="utf-8"))
    assert "action_breakdown" in fix_plan
    _assert_action_breakdown(fix_plan["action_breakdown"])
    assert fix_plan["action_breakdown"] == payload["action_breakdown"]


def test_write_fix_run_writes_action_breakdown_to_fix_plan(tmp_path: Path):
    cfg = load_config()
    geo = load_geometry(snapshot=str(ROOT / "cases" / "case1_clearance" / "extracted.json"))
    run = run_with_fixes(geo, cfg=cfg)
    paths = write_fix_run(run, tmp_path / "direct_fix_run", deterministic=True)

    fix_plan_path = paths["fix_plan"]
    assert fix_plan_path.exists()
    fix_plan = json.loads(fix_plan_path.read_text(encoding="utf-8"))
    assert "action_breakdown" in fix_plan
    _assert_action_breakdown(fix_plan["action_breakdown"])
    assert fix_plan["action_breakdown"] == run.action_breakdown


def test_jlc_2026q1_profile_loads_and_matches_jlc_default_thresholds():
    cfg_q1 = load_config(profile="jlc_2026q1")
    cfg_default = load_config(profile="jlc_default")

    assert cfg_q1["manufacturer"] == "JLC"
    assert cfg_q1["version"] == "2026Q1-jlc-verified"
    assert cfg_q1["effective_date"] == "2026-01-01"

    core_keys = (
        *REQUIRED_KEYS,
        "min_via_to_via_mm",
        "min_hole_to_hole_mm",
        "min_panel_rail_mm",
        "min_panel_rail_smt_mm",
        "severity",
    )
    for key in core_keys:
        assert cfg_q1[key] == cfg_default[key], f"jlc_2026q1 与 jlc_default 在 {key} 上不一致"


def test_slot_hole_relative_angle_eliminates_false_positive_and_ra6e2_pcb1():
    """槽孔 relativeAngle=90 叠加器件 rot=270 应还原为水平槽孔，不再误报 drill_to_copper。"""
    from dfm_agent.config import load_config
    from dfm_agent.epcb2 import parse_epcb2
    from dfm_agent.extractor import from_dict
    from dfm_agent.models import Board, Geometry, Pad, Point, Track
    from dfm_agent.scanner import scan

    cfg = load_config()
    # 1) 合成回归：焊盘 1.2×2.0, 槽孔 0.6×1.5 relativeAngle=90, rot=270 -> 板上实际水平槽孔 Y 半径 0.30mm
    #    走线在 y=6.096, w=0.2032 (上沿 6.1976); 焊盘中心 y=7.105 -> 真实孔壁距铜 0.6074mm (>=0.20mm 应合规)
    pad = Pad(
        id="USB1.14", net="GND", x=6.298, y=7.105, w=1.20, h=2.00,
        shape="obround", rot=270.0, layer="multi", is_smd=False, paste=False,
        hole_diameter=0.60, hole_length=1.50, hole_angle=90.0, plated=True,
    )
    trk = Track(id="e4071", net="D+", width=0.2032, pts=[Point(4.0, 6.096), Point(8.0, 6.096)], layer="top")
    res = scan(Geometry(board=Board(width=53.3, height=22.9), pads=[pad], tracks=[trk]), cfg=cfg, only=["drill_to_copper"])
    assert len(res.violations) == 0

    # 2) 真实板验证（若仓库含该第三方开源板）
    ra6 = ROOT / "third_party" / "open_boards" / "ra6e2_devboard" / "pcb1.epcb2"
    if not ra6.exists():
        matches = list((ROOT / "third_party").rglob("*ra6e2*.epcb2"))
        ra6 = matches[0] if matches else ra6
    if ra6.exists():
        geo = from_dict(parse_epcb2(ra6).to_extracted_dict())
        r_real = scan(geo, cfg=cfg)
        assert r_real.fatal_count == 0, f"ra6e2_pcb1 修复槽孔角度后不应有致命误报: {r_real.violations}"


def test_mcp_protocol_and_input_validation_hardening():
    """MCP 协议层非 dict 载荷与非法工具参数均须返回结构化错误而非未捕获异常。"""
    from dfm_agent.mcp_server import handle_request

    # 1) 非 dict 请求 / 非 dict params
    r_bad_req = handle_request([1, 2])  # type: ignore[arg-type]
    assert r_bad_req is not None and r_bad_req["error"]["code"] == -32600

    r_bad_params = handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": [1]})
    assert r_bad_params is not None and r_bad_params["error"]["code"] == -32602

    # 2) 非法 cut / 负尺寸 / 空 boards 均返回 isError=True
    r_smt = handle_request({
        "jsonrpc": "2.0", "id": 2, "method": "tools/call",
        "params": {
            "name": "dfm_smt_audit",
            "arguments": {"geometry_path": str(ROOT / "cases/case3_baseline/extracted.json"), "cut": "laser"},
        },
    })
    assert r_smt is not None and r_smt["result"]["isError"] is True

    r_neg = handle_request({
        "jsonrpc": "2.0", "id": 3, "method": "tools/call",
        "params": {"name": "panelize_solve", "arguments": {"board_w": -10, "board_h": 30}},
    })
    assert r_neg is not None and r_neg["result"]["isError"] is True

    r_empty = handle_request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "panelize_multi_board", "arguments": {"boards": []}},
    })
    assert r_empty is not None and r_empty["result"]["isError"] is True
