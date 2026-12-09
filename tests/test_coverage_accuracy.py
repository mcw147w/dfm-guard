"""coverage 精度测试：不能因「标志位存在」就宣称可覆盖。

GPT 指出的三种高估场景，逐一锁死：
  A. is_panel=True 但缺 unit_spacing
  B. vcut_enabled=True 但缺 vcut_lines / vcut_tab_widths
  C. 焊盘有 paste_ratio 属性但值为 None
"""

from __future__ import annotations

import pytest

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.scanner import scan


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _base_geo() -> Geometry:
    return Geometry(
        board=Board(width=50.0, height=40.0),
        pads=[Pad("P1", "SIG", 20.0, 20.0, 1.0, 1.0)],
        vias=[Via("V1", "VCC", 10.0, 10.0, 0.3, 0.7)],
        tracks=[Track("T1", "VCC", 0.25, [Point(5, 5), Point(30, 5)])],
    )


class TestPanelCoverageAccuracy:
    def test_flag_without_spacing_does_not_trigger(self, cfg):
        """is_panel=True 但没有 unit_spacing，规则实际不触发。"""
        geo = _base_geo()
        geo.board.is_panel = True
        # 故意不设 unit_spacing
        result = scan(geo, cfg=cfg)
        assert "panel_spacing" not in result.by_rule()

    def test_flag_with_spacing_triggers(self, cfg):
        geo = _base_geo()
        geo.board.is_panel = True
        geo.board.unit_spacing = 1.0  # < 1.60 下限
        result = scan(geo, cfg=cfg)
        assert "panel_spacing" in result.by_rule()


class TestVcutCoverageAccuracy:
    def test_flag_without_lines_does_not_trigger(self, cfg):
        """vcut_enabled=True 但没有 vcut_lines / vcut_tab_widths，规则不触发。"""
        geo = _base_geo()
        geo.board.vcut_enabled = True
        result = scan(geo, cfg=cfg)
        assert "vcut_margin" not in result.by_rule()

    def test_flag_with_lines_triggers(self, cfg):
        geo = _base_geo()
        geo.board.vcut_enabled = True
        geo.board.vcut_lines = [("h", 20.0)]
        result = scan(geo, cfg=cfg)
        assert "vcut_margin" in result.by_rule()


class TestPasteCoverageAccuracy:
    def test_none_ratio_does_not_trigger(self, cfg):
        """paste_ratio 属性存在但为 None，规则不触发。"""
        geo = _base_geo()
        geo.pads[0].paste_ratio = None
        result = scan(geo, cfg=cfg)
        assert "paste_aperture" not in result.by_rule()

    def test_real_ratio_triggers(self, cfg):
        geo = _base_geo()
        geo.pads[0].paste_ratio = 1.35
        result = scan(geo, cfg=cfg)
        assert "paste_aperture" in result.by_rule()

    def test_non_smd_skipped(self, cfg):
        """通孔元件没有钢网开窗，即使有 ratio 也不该判。"""
        geo = _base_geo()
        geo.pads[0].paste_ratio = 1.35
        geo.pads[0].is_smd = False
        result = scan(geo, cfg=cfg)
        assert "paste_aperture" not in result.by_rule()
