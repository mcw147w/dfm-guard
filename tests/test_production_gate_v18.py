"""Production Gate v18 — 锁定 v17 深度独立裁决的全部核心结论：
1. 竖直槽孔焊盘（pad.h > pad.w 且 hole_angle == 0）沿长轴解析焊环，三块真实开源板 fatal == 0；
2. 真欠尺槽孔焊盘仍准确报 fatal 且 fix_hint 同时给出短边/长边目标外廓；
3. 真值待标注队列（pending_jlcdfm_label）严禁混入 eprj3lens 合成语料；
4. 第三方语料基准文档分列真实开源导出与 eprj3lens 合成语料，不混淆口径。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from dfm_agent.config import load_config
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.models import Board, Geometry, Pad, Severity
from dfm_agent.pipeline import scan

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. 三块真实开源板（ra6e2 / prompt_badge_4layer / breath555_clean）槽孔零误报
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("rel_path", "profile"),
    [
        ("third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1.epcb2", "jlc_default"),
        ("third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2", "jlc_4layer"),
        ("third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2", "jlc_default"),
    ],
)
def test_v18_three_real_boards_zero_fatal_after_slot_axis_fix(rel_path: str, profile: str) -> None:
    p = ROOT / rel_path
    if not p.exists():
        pytest.skip(f"真实板不存在: {rel_path}")
    geo = from_dict(to_geometry_dict(parse_epcb2(p)))
    res = scan(geo, cfg=load_config(profile=profile), with_fixes=False)
    fatals = [v for v in res.violations if v.severity == Severity.MORTAL]
    assert fatals == [], f"{rel_path} 不应再报致命误报，实得: {[v.message for v in fatals]}"


# ---------------------------------------------------------------------------
# 2. 竖直槽孔（hole_length == pad.w）零误报；真欠尺槽孔仍报 fatal 且 fix_hint 正确
# ---------------------------------------------------------------------------
def test_v18_vertical_slot_annular_ring_and_fix_hint() -> None:
    cfg = load_config(profile="jlc_default")

    # 复现 ra6e2 USB1.13：w=1.2, h=1.8, 槽 0.6×1.2, hole_angle=0 -> 沿长轴测四向环宽均 0.30mm >= 0.18mm
    p_ok = Pad(
        id="USB1_13", net="GND", x=10.0, y=10.0, w=1.2, h=1.8,
        shape="oval", layer="through", is_smd=False,
        hole_diameter=0.6, hole_length=1.2, hole_angle=0.0,
    )
    assert scan(Geometry(board=Board(width=30.0, height=30.0), pads=[p_ok]), cfg=cfg, only=["via_annular_ring"], with_fixes=False).violations == []

    # 真欠尺竖直槽孔：w=1.2, h=1.4, 槽 0.6×1.3 -> 端环仅 (1.4-1.3)/2 = 0.05mm < 0.18mm，必须报 fatal 且 fix_hint 给出长边 >= 1.660mm
    p_bad = Pad(
        id="SLOT_SHORT", net="GND", x=10.0, y=10.0, w=1.2, h=1.4,
        shape="oval", layer="through", is_smd=False,
        hole_diameter=0.6, hole_length=1.3, hole_angle=0.0,
    )
    vs = scan(Geometry(board=Board(width=30.0, height=30.0), pads=[p_bad]), cfg=cfg, only=["via_annular_ring"], with_fixes=False).violations
    assert len(vs) == 1
    assert vs[0].measured == pytest.approx(0.05, abs=1e-3)
    assert "长边 ≥1.660 mm" in vs[0].fix_hint


# ---------------------------------------------------------------------------
# 3. 真值待标注队列严禁混入 eprj3lens 合成夹具
# ---------------------------------------------------------------------------
def test_v18_pending_real_board_queue_excludes_eprj3lens_synthetic() -> None:
    manifest = yaml.safe_load((ROOT / "data" / "jlcdfm_ground_truth_template.yaml").read_text(encoding="utf-8"))
    pending = [b for b in manifest["boards"] if b.get("ground_truth_source") == "pending_jlcdfm_label"]
    excluded = manifest.get("excluded_samples") or []
    # 待标注队列已清零：原 3 块 pending 空文档经实测无法分析，转入 excluded_samples（必须留痕）
    assert len(pending) == 0
    assert len(excluded) >= 3
    excluded_ids = {str(b.get("id")) for b in excluded}
    for bid in ("pending_7vlll_pcb1", "pending_7vlll_pcb2", "pending_kicad_cbb1"):
        assert bid in excluded_ids, f"{bid} 必须留在 excluded_samples 留痕"
    for b in pending + excluded:
        p = ROOT / b["path"]
        assert p.exists(), f"真板路径缺失: {b['path']}"
        first_line = p.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
        assert '"eprj3lens"' not in first_line, f"{b['id']} 为 eprj3lens 合成夹具，禁止混入真板标注队列"


# ---------------------------------------------------------------------------
# 4. 第三方基准报告透明拆分真实开源导出与 eprj3lens 合成语料
# ---------------------------------------------------------------------------
def test_v18_real_board_benchmarks_discloses_synthetic_split() -> None:
    txt = (ROOT / "docs" / "REAL_BOARD_BENCHMARKS.md").read_text(encoding="utf-8")
    assert "真实开源 EDA 导出" in txt
    assert "eprj3lens" in txt
    assert "不混淆为“45 块独立真板”" in txt
