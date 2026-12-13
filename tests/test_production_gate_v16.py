"""Production Gate v16 — 锁定 v15 外部复核全部 4 项验收结论：
1. 混淆矩阵真值对齐 expect.json + 新增黑油阻焊桥真值板 + 板级/规则级双口径零漏报门禁；
2. 矩形板框 O(1) 解析距离数学等价性与千级图元大合成板 / 官方 4 层参考板性能预算门禁；
3. action.yml 补齐 jlc_6layer 预设说明；
4. 文档数字闭合防漂移（README / SUBMIT / SHOWCASE_DATA）。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.geometry_engine import (
    Capsule,
    Circle,
    Polygon,
    Rect,
    shape_to_board_edge,
    shape_to_segment,
)
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.pipeline import scan

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 真值与 expect.json 对齐 + 双口径混淆矩阵严格通过
# ---------------------------------------------------------------------------
def test_v16_confusion_matrix_dual_metrics_and_truth_alignment() -> None:
    manifest = yaml.safe_load((ROOT / "data" / "jlcdfm_ground_truth_template.yaml").read_text(encoding="utf-8"))
    by_id = {b["id"]: b for b in manifest["boards"]}

    # case1 / case2 真值必须严格等于各自 expect.json 中的 fatal 规则
    for cid in ("case1_clearance", "case2_mask"):
        exp = json.loads((ROOT / "cases" / cid / "expect.json").read_text(encoding="utf-8"))
        exp_fatals = sorted({inj["rule"] for inj in exp["injected"] if inj["expect_severity"] == "fatal"})
        assert sorted(by_id[cid]["expected_fatal_rules"]) == exp_fatals

    # 黑油阻焊桥案例必须单独覆盖 soldermask_bridge
    assert by_id["case4_black_mask_bridge"]["expected_fatal_rules"] == ["soldermask_bridge"]

    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "confusion_matrix.py"), "--strict", "--json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(proc.stdout)
    assert data["board_level_mortal"]["fn"] == 0
    assert data["board_level_mortal"]["fp"] == 0
    assert data["rule_level_summary"]["fn"] == 0
    assert data["rule_level_summary"]["fp"] == 0
    assert "soldermask_bridge" in data["rule_level_mortal"]
    assert data["rule_level_mortal"]["soldermask_bridge"]["tp"] >= 1


# ---------------------------------------------------------------------------
# 2. 矩形板框 O(1) 解析解与逐边精确解数学等价性
# ---------------------------------------------------------------------------
def test_v16_rect_board_edge_fastpath_matches_exact_segments() -> None:
    rect_board = Board(width=60.0, height=40.0)
    # 构造显式 outline 强制走通用多边形分支作为真值参照
    poly_board = Board(
        width=60.0,
        height=40.0,
        outline=[Point(0.0, 0.0), Point(60.0, 0.0), Point(60.0, 40.0), Point(0.0, 40.0)],
    )
    shapes = [
        Circle(10.0, 5.0, 1.2),
        Rect(58.0, 20.0, 2.0, 1.0, 45.0),
        Capsule(Point(2.0, 3.0), Point(8.0, 12.0), 0.25),
        Polygon((Point(5.0, 35.0), Point(12.0, 38.5), Point(8.0, 32.0))),
        Circle(0.1, 10.0, 0.5),  # 压边返回 0.0
    ]
    for sh in shapes:
        d_fast = shape_to_board_edge(sh, rect_board)
        d_exact = shape_to_board_edge(sh, poly_board)
        assert d_fast == pytest.approx(d_exact, abs=1e-9)


# ---------------------------------------------------------------------------
# 3. 千级图元大合成板 + 官方 4 层参考板性能预算门禁（防 2× 回归复发）
# ---------------------------------------------------------------------------
def test_v16_large_board_performance_budget() -> None:
    pads = [
        Pad(id=f"P{i}", net=f"N{i%50}", x=5.0 + (i % 40) * 2.0, y=5.0 + (i // 40) * 4.0, w=0.8, h=1.2, layer="top", is_smd=True)
        for i in range(400)
    ]
    tracks = [
        Track(
            id=f"T{i}",
            net=f"N{i%50}",
            width=0.15,
            pts=[Point(2.0 + (i // 40) * 8.0, 3.0 + (i % 40) * 1.0), Point(8.0 + (i // 40) * 8.0, 3.0 + (i % 40) * 1.0)],
            layer="top",
        )
        for i in range(400)
    ]
    vias = [
        Via(id=f"V{i}", net=f"N{i%50}", x=4.0 + (i % 20) * 4.0, y=4.0 + (i // 20) * 4.0, drill=0.3, pad=0.6)
        for i in range(200)
    ]
    geo = Geometry(board=Board(width=100.0, height=60.0), pads=pads, tracks=tracks, vias=vias)
    cfg = load_config(None)

    t0 = time.perf_counter()
    scan(geo, cfg=cfg, with_fixes=False)
    dt_synth = time.perf_counter() - t0
    assert dt_synth < 0.50, f"1000-primitive synthetic board took {dt_synth:.3f}s (> 0.50s budget)"

    off_geo = from_json_file(ROOT / "cases" / "official" / "extracted.json")
    off_cfg = load_config(profile="jlc_4layer")
    t1 = time.perf_counter()
    scan(off_geo, cfg=off_cfg, with_fixes=False)
    dt_off = time.perf_counter() - t1
    assert dt_off < 0.40, f"official_4layer_ref took {dt_off:.3f}s (> 0.40s budget)"


# ---------------------------------------------------------------------------
# 4. action.yml profile 描述包含 jlc_6layer
# ---------------------------------------------------------------------------
def test_v16_action_yml_includes_jlc_6layer() -> None:
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    prof_desc = action["inputs"]["profile"]["description"]
    assert "jlc_6layer" in prof_desc


# ---------------------------------------------------------------------------
# 5. SHOWCASE_DATA.md 与内置案例实测违例数一致（禁止旧 4 项/4 fatal 漂移）
# ---------------------------------------------------------------------------
def test_v16_showcase_data_matches_live_cases() -> None:
    txt = (ROOT / "docs" / "SHOWCASE_DATA.md").read_text(encoding="utf-8")
    assert "case1_clearance | 3 项 (fatal 3)" in txt
    assert "case2_mask | 3 项 (fatal 1)" in txt
