"""规则单测：逐条验证边界值行为。"""

from __future__ import annotations

import pytest

from dfm_agent.config import load_config
from dfm_agent.models import (
    Board,
    Geometry,
    Pad,
    Point,
    Silkscreen,
    Track,
    Via,
)
from dfm_agent.rules.base import registry


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _geo(board: Board, **kw) -> Geometry:
    return Geometry(board=board, **kw)


def _board(w=50.0, h=40.0, **kw) -> Board:
    return Board(width=w, height=h, **kw)


def _run(rule_id: str, geo: Geometry, cfg: dict):
    return registry.get(rule_id).check(geo, cfg)


# ---------------------------------------------------------------- clearance
class TestClearancePadPad:
    def test_violation_when_below_limit(self, cfg):
        # 官方硬下限 0.10mm。A 占 9.7~10.3，B 占 10.36~10.96 -> 间距 0.06
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 10.0, 10.0, 1.0, 0.6),
                Pad("B", "GND", 10.0, 10.66, 1.0, 0.6),
            ],
        )
        hits = _run("clearance_pad_pad", geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured == pytest.approx(0.06, abs=1e-6)

    def test_no_violation_when_above_limit(self, cfg):
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 10.0, 10.0, 1.0, 0.6),
                Pad("B", "GND", 10.0, 12.0, 1.0, 0.6),  # 间距 = 1.4
            ],
        )
        assert _run("clearance_pad_pad", geo, cfg) == []

    def test_same_net_exempt(self, cfg):
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 10.0, 10.0, 1.0, 0.6),
                Pad("B", "VCC", 10.0, 10.3, 1.0, 0.6),
            ],
        )
        assert _run("clearance_pad_pad", geo, cfg) == []

    def test_overlap_detected(self, cfg):
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 10.0, 10.0, 2.0, 2.0),
                Pad("B", "GND", 10.2, 10.2, 2.0, 2.0),
            ],
        )
        hits = _run("clearance_pad_pad", geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured == pytest.approx(0.0, abs=1e-9)

    def test_different_layer_exempt(self, cfg):
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 10.0, 10.0, 1.0, 0.6, layer="top"),
                Pad("B", "GND", 10.0, 10.1, 1.0, 0.6, layer="bottom"),
            ],
        )
        assert _run("clearance_pad_pad", geo, cfg) == []


# ------------------------------------------------------------ annular ring
class TestViaAnnularRing:
    @pytest.mark.parametrize(
        "drill,pad,expect_hit",
        [
            (0.30, 0.38, True),    # 环宽 0.04 < 0.05
            (0.30, 0.50, False),   # 环宽 0.10 == 下限
            (0.30, 0.60, False),   # 环宽 0.15
            (0.20, 0.28, True),    # 环宽 0.04 < 0.05
        ],
    )
    def test_boundary(self, cfg, drill, pad, expect_hit):
        geo = _geo(_board(), vias=[Via("V", "VCC", 20.0, 15.0, drill, pad)])
        hits = _run("via_annular_ring", geo, cfg)
        assert bool(hits) is expect_hit


# -------------------------------------------------------------- trace width
class TestTraceWidth:
    @pytest.mark.parametrize(
        "width,expect_hit",
        [(0.08, True), (0.10, False), (0.25, False)],
    )
    def test_boundary(self, cfg, width, expect_hit):
        geo = _geo(
            _board(),
            tracks=[Track("T", "SIG", width, [Point(5, 5), Point(10, 5)])],
        )
        hits = _run("trace_width", geo, cfg)
        assert bool(hits) is expect_hit


# ---------------------------------------------------------- soldermask bridge
class TestSoldermaskBridge:
    def test_violation(self, cfg):
        # 开窗 = 焊盘 + 0.05 单边  ->  两盘间隙 0.08 时开窗间隙 = -0.02 -> 记 0
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 15.0, 10.0, 0.6, 0.5),
                Pad("B", "GND", 15.0, 10.58, 0.6, 0.5),
            ],
        )
        hits = _run("soldermask_bridge", geo, cfg)
        assert len(hits) == 1

    def test_no_violation_wide_gap(self, cfg):
        geo = _geo(
            _board(),
            pads=[
                Pad("A", "VCC", 15.0, 10.0, 0.6, 0.5),
                Pad("B", "GND", 15.0, 13.0, 0.6, 0.5),
            ],
        )
        assert _run("soldermask_bridge", geo, cfg) == []


# ------------------------------------------------------------- paste aperture
class TestPasteAperture:
    def test_ratio_too_big(self, cfg):
        pad = Pad("A", "SIG", 25.0, 20.0, 0.4, 0.6)
        pad.paste_ratio = 1.35
        geo = _geo(_board(), pads=[pad])
        hits = _run("paste_aperture", geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured == pytest.approx(1.35)

    def test_ratio_ok(self, cfg):
        pad = Pad("A", "SIG", 25.0, 20.0, 0.4, 0.6)
        pad.paste_ratio = 1.00
        geo = _geo(_board(), pads=[pad])
        assert _run("paste_aperture", geo, cfg) == []

    def test_no_paste_skipped(self, cfg):
        pad = Pad("A", "SIG", 25.0, 20.0, 0.4, 0.6, paste=False)
        pad.paste_ratio = 2.0
        geo = _geo(_board(), pads=[pad])
        assert _run("paste_aperture", geo, cfg) == []


# ----------------------------------------------------------------- silk on pad
class TestSilkOnPad:
    def test_overlap(self, cfg):
        geo = _geo(
            _board(),
            pads=[Pad("P", "SIG", 35.0, 30.0, 1.0, 0.6)],
            silks=[Silkscreen("S", 34.7, 29.9, 1.6, 0.25)],
        )
        assert len(_run("silk_on_pad", geo, cfg)) == 1

    def test_clear(self, cfg):
        geo = _geo(
            _board(),
            pads=[Pad("P", "SIG", 35.0, 30.0, 1.0, 0.6)],
            silks=[Silkscreen("S", 30.0, 20.0, 1.6, 0.25)],
        )
        assert _run("silk_on_pad", geo, cfg) == []


# ------------------------------------------------------------- board edge
class TestBoardEdgeMargin:
    def test_too_close(self, cfg):
        geo = _geo(
            _board(w=50.0, h=40.0),
            pads=[Pad("A", "VCC", 0.20, 20.0, 0.5, 0.5)],
        )
        assert len(_run("board_edge_margin", geo, cfg)) >= 1

    def test_safe_distance(self, cfg):
        geo = _geo(
            _board(w=50.0, h=40.0),
            pads=[Pad("A", "VCC", 10.0, 20.0, 0.5, 0.5)],
        )
        assert _run("board_edge_margin", geo, cfg) == []


# ------------------------------------------------------------ panel / vcut
class TestPanelAndVcut:
    def test_panel_spacing_skipped_when_not_panel(self, cfg):
        geo = _geo(_board(is_panel=False))
        assert _run("panel_spacing", geo, cfg) == []

    def test_panel_spacing_violation(self, cfg):
        board = _board(is_panel=True)
        board.unit_spacing = 1.0
        geo = _geo(board)
        hits = _run("panel_spacing", geo, cfg)
        assert len(hits) == 1

    def test_vcut_skipped_when_disabled(self, cfg):
        geo = _geo(_board(vcut_enabled=False))
        assert _run("vcut_margin", geo, cfg) == []

    def test_vcut_clearance_violation(self, cfg):
        board = _board(vcut_enabled=True)
        board.vcut_lines = [("h", 30.0)]
        geo = _geo(board, pads=[Pad("P", "SIG", 20.0, 30.1, 0.5, 0.5)])
        hits = _run("vcut_margin", geo, cfg)
        assert len(hits) >= 1

    def test_vcut_tab_too_narrow(self, cfg):
        board = _board(vcut_enabled=True)
        board.vcut_tab_widths = [1.5]  # 官方极限 2.0mm，1.5 应触发
        geo = _geo(board)
        hits = _run("vcut_margin", geo, cfg)
        assert len(hits) == 1
