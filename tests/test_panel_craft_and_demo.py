"""测试 SMT 工艺边（非对称 Mark 点 / 定位孔 / 邮票孔避铜安全区）与 5 幕评委一键演示脚本。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from dfm_agent.mcp_server import handle_request
from dfm_agent.models import Board, Geometry, Pad
from dfm_agent.panelize import plan_smt_craft_rails

ROOT = Path(__file__).resolve().parents[1]


def test_smt_craft_rails_asymmetric_fiducials_and_stamp_avoidance():
    """5mm 工艺边应产出 3 枚非对称 Mark 点、4 枚 2mm 定位孔，并精准避开板边焊盘给出邮票孔安全区。"""
    geo = Geometry(
        board=Board(width=40.0, height=30.0),
        pads=[
            # 在底边中部 x=20 放置宽 8mm 的板边连接器焊盘 -> 底边中间 [15, 25] 禁止打邮票孔
            Pad("USB_EDGE", "GND", x=20.0, y=0.4, w=8.0, h=1.0),
        ],
    )
    craft = plan_smt_craft_rails(90.0, 70.0, rail_mm=5.0, board_w=40.0, board_h=30.0, geo=geo)
    assert craft["smt_ready"] is True
    assert len(craft["fiducials"]) == 3
    assert len(craft["tooling_holes"]) == 4
    from dfm_agent.smt_audit import audit_smt_readiness

    cfg = {"min_panel_rail_smt_mm": 6.0}
    narrow = audit_smt_readiness(geo, rail_mm=5, cfg=cfg)
    ready = audit_smt_readiness(geo, rail_mm=6, cfg=cfg)
    assert narrow.readiness_score < ready.readiness_score
    assert any("6mm" in w and "夹持" in w for w in narrow.warnings)
    # 验证 3 枚 Mark 点非对称（左上角 X != 左下角 X，防 180° 贴反）
    fids = {f["id"]: f for f in craft["fiducials"]}
    assert fids["FID3"]["x"] != fids["FID1"]["x"]
    # 验证底边邮票孔安全区避开了 x=20 处连接器
    bot = craft["stamp_safe_zones"]["bottom"]
    assert bot["safe"] is True
    for a, b in bot["safe_intervals_mm"]:
        assert not (a <= 20.0 <= b)


def test_smt_craft_rails_disabled_when_rail_below_5mm():
    craft = plan_smt_craft_rails(90.0, 70.0, rail_mm=3.0)
    assert craft["smt_ready"] is False
    assert craft["fiducials"] == []
    assert craft["tooling_holes"] == []


def test_mcp_panelize_solve_includes_smt_craft():
    resp = handle_request({
        "jsonrpc": "2.0",
        "id": 77,
        "method": "tools/call",
        "params": {
            "name": "panelize_solve",
            "arguments": {"board_w": 40.0, "board_h": 30.0, "qty": 30, "rail": 5.0},
        },
    })
    assert resp is not None and resp["result"]["isError"] is False
    import json
    data = json.loads(resp["result"]["content"][0]["text"])
    assert "smt_craft" in data
    assert data["smt_craft"]["smt_ready"] is True
    assert len(data["smt_craft"]["fiducials"]) == 3


def test_judge_demo_script_runs_cleanly():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/run_judge_demo.py")],
        cwd=ROOT,
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "src"),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "5 幕演练全部通过" in proc.stdout
