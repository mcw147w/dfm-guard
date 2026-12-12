"""剩余审计项回归测试（V-CUT 板边、分档料价、丝印字符、内层命名、未知形状）。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from dfm_agent.config import REQUIRED_KEYS, load_config
from dfm_agent.extractor import from_lceda_payload
from dfm_agent.models import Board, Geometry, Pad, Point, Silkscreen
from dfm_agent.panelize import (
    COST_DISCLAIMER,
    PanelSpec,
    default_price_per_m2,
    panel_cost,
    recommend_panel_plans,
    solve_grid,
)
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]


class TestMinAutoConfidenceConfig:
    def test_required_key_and_all_profiles(self):
        assert "min_auto_confidence" in REQUIRED_KEYS
        for name in ("jlc_default", "jlc_4layer", "jlc_black_mask", "jlc_2oz"):
            assert load_config(profile=name)["min_auto_confidence"] == 0.80


class TestBoardEdgeVcut:
    @staticmethod
    def _geo(vcut: bool) -> Geometry:
        board = Board(width=20.0, height=20.0, vcut_enabled=vcut)
        if vcut:
            board.vcut_lines = [["v", 0.0], ["v", 20.0], ["h", 0.0], ["h", 20.0]]
        return Geometry(
            board=board,
            pads=[Pad("P_EDGE", "N1", x=0.5, y=10.0, w=0.4, h=0.4)],
        )

    def test_vcut_edge_uses_040(self):
        res = scan(self._geo(True), load_config(), only=["board_edge_margin"])
        assert len(res.violations) == 1
        assert res.violations[0].limit == 0.40
        assert "V-CUT" in res.violations[0].message

    def test_route_edge_keeps_020(self):
        res = scan(self._geo(False), load_config(), only=["board_edge_margin"])
        assert res.violations == []


class TestPanelizePricing:
    def test_layer_price_defaults(self):
        assert default_price_per_m2(2) == 410.0
        assert default_price_per_m2(4) == 460.0
        spec = PanelSpec()
        packing = solve_grid(40.0, 30.0, spec)
        c2 = panel_cost(packing, 40.0, 30.0, 30, spec, layers=2)
        c4 = panel_cost(packing, 40.0, 30.0, 30, spec, layers=4)
        assert c2["cost_actual"] == round(c2["panel_area_m2"] * 410.0, 2)
        assert c4["cost_actual"] == round(c4["panel_area_m2"] * 460.0, 2)
        assert c2["cost_note"] == COST_DISCLAIMER

    def test_special_box_prioritized(self):
        plans = recommend_panel_plans(40.0, 30.0, PanelSpec(), need_qty=30)
        assert plans
        assert plans[0].within_100x100 is True
        assert plans[0].to_dict()["cost_note"] == COST_DISCLAIMER


class TestSilkCharacterChecks:
    @staticmethod
    def _geo(gap: float) -> Geometry:
        # 折线字符：水平线段；胶囊半径 0.10，中心线抬高 0.10+gap 后距焊盘 gap
        y = 10.0 + 0.5 + 0.10 + gap
        silk = Silkscreen(
            "S1", x=9.8, y=y, w=0.4, h=0.2,
            pts=[Point(9.8, y), Point(10.2, y)],
            stroke=0.20,
        )
        return Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[Pad("P1", "N1", x=10.0, y=10.0, w=1.0, h=1.0)],
            silks=[silk],
        )

    def test_near_pad_008_warns(self):
        res = scan(self._geo(0.08), load_config(), only=["silk_on_pad"])
        assert len(res.violations) == 1
        assert abs((res.violations[0].measured or 0.0) - 0.08) < 1e-6
        assert res.violations[0].limit == 0.15

    def test_near_pad_020_ok(self):
        res = scan(self._geo(0.20), load_config(), only=["silk_on_pad"])
        assert res.violations == []


class TestConvertInnerLayers:
    def test_inner_layers_distinct(self):
        path = ROOT / "scripts" / "convert_v2.py"
        spec = importlib.util.spec_from_file_location("convert_v2_under_test", path)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.layer_name(1) == "top"
        assert mod.layer_name(2) == "bottom"
        assert mod.layer_name(15) == "inner_15"
        assert mod.layer_name(16) == "inner_16"


class TestUnknownPadShape:
    def test_unknown_shape_counted(self):
        payload = {
            "outline": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
            "pads": [
                {"id": "P_UNKNOWN", "net": "N1", "x": 500, "y": 500,
                 "pad": ["WEIRD", 40, 40], "layer": 1},
                {"id": "P_RECT", "net": "N2", "x": 600, "y": 600,
                 "pad": ["RECT", 40, 40], "layer": 1},
            ],
            "vias": [],
            "lines": [],
        }
        geo = from_lceda_payload(payload)
        assert geo.unknown_pad_shapes == 1
        res = scan(geo, load_config())
        assert res.geometry_stats["unknown_pad_shapes"] == 1
