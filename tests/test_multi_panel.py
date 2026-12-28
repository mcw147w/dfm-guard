"""多板混拼 Guillotine 求解器与 V-CUT 贯通校验测试。"""

from __future__ import annotations

import json

import pytest

from dfm_agent.__main__ import main
from dfm_agent.multi_panel import (
    BoardItem,
    parse_board_spec,
    render_multi_panel_html,
    render_multi_panel_svg,
    solve_multi_board,
)
from dfm_agent.panelize import CutType


def _no_overlap(placements, spacing: float) -> bool:
    eps = 1e-5
    for i in range(len(placements)):
        a = placements[i]
        for j in range(i + 1, len(placements)):
            b = placements[j]
            sep_x = (a.x + a.w + spacing <= b.x + eps) or (b.x + b.w + spacing <= a.x + eps)
            sep_y = (a.y + a.h + spacing <= b.y + eps) or (b.y + b.h + spacing <= a.y + eps)
            if not (sep_x or sep_y):
                return False
    return True


class TestMultiBoardPacking:
    def test_pack_three_boards_into_100x100(self):
        """主板 + 按键板 + 传感器板混拼进 100×100mm 特价框，绝不重叠。"""
        items = [
            BoardItem("MCU", 50.0, 40.0, qty=1),
            BoardItem("KeyPad", 35.0, 20.0, qty=2),
            BoardItem("Sensor", 30.0, 20.0, qty=1),
        ]
        res = solve_multi_board(items, max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0)
        assert res.ok
        assert len(res.placements) == 4
        assert res.within_100x100 is True
        assert res.panel_w <= 100.0 + 1e-6
        assert res.panel_h <= 100.0 + 1e-6
        assert _no_overlap(res.placements, spacing=0.0)
        assert res.cost_comparison["area_saving_pct"] > 0

    def test_stamp_spacing_enforced(self):
        """邮票孔模式下相邻子板间距必须严格 >= 1.6mm。"""
        items = [
            BoardItem("A", 40.0, 30.0, qty=2),
            BoardItem("B", 30.0, 25.0, qty=2),
        ]
        res = solve_multi_board(
            items, max_w=200.0, max_h=200.0, rail=5.0, spacing=1.6, cut=CutType.STAMP,
        )
        assert res.ok
        assert _no_overlap(res.placements, spacing=1.6)

    def test_guillotine_detects_blocked_vcut_and_recommends_stamp(self):
        """当两排不同高度/宽度交错导致切线被相邻子板阻挡时，必须检出并推荐邮票孔。"""
        items = [
            BoardItem("Main", 55.0, 40.0, qty=1),
            BoardItem("SubA", 30.0, 25.0, qty=1),
            BoardItem("SubB", 30.0, 15.0, qty=1),
            BoardItem("SubC", 25.0, 35.0, qty=1),
        ]
        res = solve_multi_board(items, max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0)
        assert res.ok
        blocked = [c for c in res.cuts if not c.through_panel]
        if blocked:
            assert res.full_vcut_feasible is False
            assert res.recommended_cut == "stamp"
            assert any("无法贯通" in w for w in res.warnings)

    def test_jlc_official_limits_warnings(self):
        """超过 5 款、0.6mm 薄板超 100mm 时应触发嘉立创官网工艺告警。"""
        items = [BoardItem(f"B{i}", 30.0, 25.0, qty=1) for i in range(6)]
        res = solve_multi_board(items, max_w=200.0, max_h=200.0, rail=5.0, thickness_mm=0.6)
        assert res.ok
        assert any("5 款" in w for w in res.warnings)
        assert any("0.6mm" in w for w in res.warnings)
        strict = solve_multi_board(items, rail=3.5, cfg={"min_panel_rail_mm": 4})
        assert strict.ok and any("工艺边" in w and "4mm" in w for w in strict.warnings)
        assert not any("工艺边" in w for w in solve_multi_board(items, rail=3.5).warnings)

    def test_parse_and_cli_mix_panel_svg(self, tmp_path, capsys):
        b = parse_board_spec("MCU:50x40:2")
        assert (b.name, b.w, b.h, b.qty) == ("MCU", 50.0, 40.0, 2)

        out_html = tmp_path / "mix.html"
        rc = main([
            "mix-panel",
            "--board", "MCU:50x40:1",
            "--board", "KeyPad:35x20:2",
            "--panel-w", "100", "--panel-h", "100",
            "--html", str(out_html),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["within_100x100"] is True
        assert out_html.exists()
        txt = out_html.read_text(encoding="utf-8")
        assert "<svg" in txt
        assert "toggleMixLayer" in txt
        assert "#嘉立创EDA AI生态热身赛" in txt

    def test_single_panel_thickness_warning(self, capsys):
        rc = main([
            "panelize",
            "--geometry", "cases/case1_clearance/extracted.json",
            "--thickness", "0.6",
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert any("0.6mm" in w for w in payload["warnings"])

    def test_ultrathin_04mm_forbids_vcut_and_emits_stamp_fallback(self):
        """0.4mm 超薄板禁用 V-CUT，必须强制推荐 STAMP 并自动给出 1.6mm 重排对照。"""
        items = [
            BoardItem("A", 40.0, 35.0, qty=2),
            BoardItem("B", 35.0, 35.0, qty=2),
        ]
        res = solve_multi_board(
            items, max_w=200.0, max_h=200.0, rail=5.0,
            spacing=0.0, cut=CutType.VCUT, thickness_mm=0.4,
        )
        assert res.ok
        assert res.full_vcut_feasible is False
        assert res.recommended_cut == "stamp"
        assert any("0.4mm" in w or "0.6mm" in w for w in res.warnings)
        assert res.stamp_fallback is not None
        assert res.stamp_fallback["ok"] is True
        assert res.stamp_fallback["spacing"] == 1.6

    def test_interactive_workbench_exports_svg_and_inspector(self):
        """离线工作台 HTML 应含 SVG 导出、悬停检查器与 STAMP 对照表。"""
        items = [
            BoardItem("Main", 55.0, 40.0, qty=1),
            BoardItem("SubA", 30.0, 25.0, qty=1),
            BoardItem("SubB", 30.0, 15.0, qty=1),
            BoardItem("SubC", 25.0, 35.0, qty=1),
        ]
        res = solve_multi_board(
            items, max_w=120.0, max_h=120.0, rail=5.0,
            spacing=0.0, cut=CutType.VCUT, thickness_mm=0.4,
        )
        html_doc = render_multi_panel_html(res)
        assert "exportMixSvg" in html_doc
        assert "mix-inspector" in html_doc
        assert "data-name=" in html_doc
        assert "STAMP 邮票孔" in html_doc
