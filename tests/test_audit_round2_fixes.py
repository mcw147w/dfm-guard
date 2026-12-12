"""回归测试：独立代码审查（Round 2）全部 P0 + P1 + V-CUT 去重项。

覆盖清单：
  P0-1: Pad.plated=False（NPTH 无铜安装孔）不触发 via_annular_ring
  P0-2: from_lceda_payload 非铜层分流（丝印进 silks、板框/机械层不进 tracks）+ TraceWidth/BoardEdgeMargin 铜层过滤
  P0-3: _choose_feasible_pad_shift 位移最小优先（0603 场景不甩出 1.05mm）
  P0-4: Pad.component 封装完整性保护（同器件内禁单动 -> MANUAL；异器件整体刚体平移 MOVE_COMPONENT）
  P1-5: soldermask_expansion_mm == 0 时 soldermask_bridge 不重复计数（only=["soldermask_bridge"] 仍可单跑）
  P1-6: board_edge_margin 置信度降至 0.70，默认 min_auto_confidence=0.80 实际生效拦截转人工
  P1-7: jlc_black_mask 的 min_pad_to_pad_mm == 0.13，0.11mm 间隙统一结论
  P1-8: from_lceda_payload 动态推导 layer_stack、提取 silks、统计 nets
  去重: V-CUT 板边不重复报 board_edge_margin + vcut_margin
"""

from __future__ import annotations

import math

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_dict, from_lceda_payload
from dfm_agent.models import Board, FixAction, Geometry, Pad, Point, Track
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan


class TestP0NpthPlatedFlag:
    def test_npth_mounting_hole_no_false_annular_ring_fatal(self):
        """M3 无铜安装孔（3.2mm 孔径、plated=False）不应触发 via_annular_ring。"""
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[
                Pad(
                    "NPTH_M3", "", x=5.0, y=5.0, w=3.2, h=3.2,
                    shape="circle", layer="through", is_smd=False,
                    paste=False, hole_diameter=3.2, plated=False,
                ),
            ],
        )
        res = scan(geo, load_config())
        assert not any(v.rule_id == "via_annular_ring" for v in res.violations)

    def test_plated_pth_zero_ring_still_caught(self):
        """有铜插件孔（plated=True）焊环为 0 仍须报 via_annular_ring。"""
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[
                Pad(
                    "PTH_BAD", "GND", x=10.0, y=10.0, w=1.0, h=1.0,
                    shape="circle", layer="through", is_smd=False,
                    paste=False, hole_diameter=1.0, plated=True,
                ),
            ],
        )
        res = scan(geo, load_config(), only=["via_annular_ring"])
        assert len(res.violations) == 1
        assert res.violations[0].objects == ["PTH_BAD"]

    def test_from_dict_and_lceda_payload_preserve_plated_and_component(self):
        geo_d = from_dict({
            "board": {"width": 30, "height": 20},
            "pads": [{
                "id": "H1", "net": "", "x": 5, "y": 5, "w": 3.2, "h": 3.2,
                "layer": "through", "is_smd": False, "hole_diameter": 3.2,
                "plated": False, "component": "MH1",
            }],
        })
        assert geo_d.pads[0].plated is False
        assert geo_d.pads[0].hole_diameter == pytest.approx(3.2)
        assert geo_d.pads[0].component == "MH1"

        geo_p = from_lceda_payload({
            "board": {"width": 1000, "height": 1000},
            "pads": [{
                "id": "H2", "net": "", "x": 200, "y": 200,
                "pad": ["CIRCLE", 126, 126], "layer": 99,
                "hole": 126, "plated": False, "component": "MH2",
            }],
            "vias": [], "lines": [],
        })
        assert geo_p.pads[0].plated is False
        assert geo_p.pads[0].component == "MH2"
        res = scan(geo_p, load_config())
        assert not any(v.rule_id == "via_annular_ring" for v in res.violations)


class TestP0NonCopperLayerFiltering:
    def test_silk_and_outline_lines_not_treated_as_copper_tracks(self):
        """顶层丝印线(layer=3)与板框线(layer=11)在 from_lceda_payload 中严禁进入 tracks。"""
        payload = {
            "board": {"width": 1000, "height": 1000},  # 25.4 x 25.4 mm
            "pads": [],
            "vias": [],
            "lines": [
                # 顶层丝印线：线宽 0.12mm，距板边 0.1mm
                {"id": "SILK_EDGE", "net": "", "layer": 3, "x1": 4, "y1": 100, "x2": 4, "y2": 500, "width": 4.72},
                # 板框线：线宽 0.05mm，贴着板边 0
                {"id": "OUTLINE_L", "net": "", "layer": 11, "x1": 0, "y1": 0, "x2": 1000, "y2": 0, "width": 2.0},
                # 正常顶层铜走线：线宽 0.25mm，远离板边
                {"id": "COPPER_OK", "net": "VCC", "layer": 1, "x1": 200, "y1": 200, "x2": 600, "y2": 200, "width": 10.0},
            ],
        }
        geo = from_lceda_payload(payload)
        assert [t.id for t in geo.tracks] == ["COPPER_OK"]
        assert [s.id for s in geo.silks] == ["SILK_EDGE"]
        res = scan(geo, load_config())
        assert res.violations == []

    def test_trace_width_and_board_edge_ignore_non_copper_tracks_directly(self):
        """即使离线 JSON 中误混入非铜层 Track，TraceWidth 与 BoardEdgeMargin 也须过滤。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            tracks=[
                Track("SILK_1", "", width=0.05, pts=[Point(0.05, 2.0), Point(0.05, 10.0)], layer="top_silk"),
                Track("OUT_1", "", width=0.05, pts=[Point(0.0, 0.0), Point(20.0, 0.0)], layer="outline"),
            ],
        )
        res = scan(geo, load_config(), only=["trace_width", "board_edge_margin"])
        assert res.violations == []


class TestP0MinimalDisplacementAndComponentIntegrity:
    def test_minimal_displacement_beats_large_clearance_jump(self):
        """0603 场景复现：0.17mm 即可合规，绝不应为了更大净空甩出 1.05mm。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("U1_1", "N1", x=5.0, y=5.0, w=0.8, h=0.8, layer="top"),
                Pad("U1_2", "N2", x=6.6, y=5.0, w=0.8, h=0.8, layer="top"),
                # 邻近异网焊盘紧贴 U1_2 右侧，使 0° 方向受阻但小位移可解
                Pad("R1_1", "N3", x=7.4, y=5.0, w=0.8, h=0.8, layer="top"),
            ],
        )
        run = run_with_fixes(geo, load_config())
        for f in run.applied:
            if f.action == FixAction.MOVE_PAD:
                disp = math.hypot(f.params.get("dx", 0.0), f.params.get("dy", 0.0))
                assert disp < 0.5, f"位移过大（{disp:.3f}mm），未遵循最小位移优先"

    def test_same_component_pads_cannot_be_split_returns_manual(self):
        """同一封装内部两焊盘间距不足：禁止拆散单动，必须转 MANUAL。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("U1.1", "N1", x=5.0, y=5.0, w=0.8, h=0.8, layer="top", component="U1"),
                Pad("U1.2", "N2", x=5.85, y=5.0, w=0.8, h=0.8, layer="top", component="U1"),
            ],
        )
        run = run_with_fixes(geo, load_config())
        assert run.applied == []
        assert len(run.skipped) == 1
        assert run.skipped[0].action == FixAction.MANUAL
        assert "U1" in run.skipped[0].expect

    def test_different_component_moves_whole_footprint_rigidly(self):
        """不同器件焊盘冲突：整体刚体平移整个封装，保持内部焊盘间距不变。"""
        geo = Geometry(
            board=Board(width=30.0, height=30.0),
            pads=[
                Pad("R1.1", "VCC", x=5.0, y=10.0, w=0.8, h=0.8, layer="top", component="R1"),
                Pad("R1.2", "GND", x=6.6, y=10.0, w=0.8, h=0.8, layer="top", component="R1"),
                # R2 与 R1.2 间距仅 0.05mm（中心距 0.85mm）
                Pad("R2.1", "SIG", x=7.45, y=10.0, w=0.8, h=0.8, layer="top", component="R2"),
                Pad("R2.2", "OUT", x=9.05, y=10.0, w=0.8, h=0.8, layer="top", component="R2"),
            ],
        )
        run = run_with_fixes(geo, load_config())
        assert run.clean
        assert len(run.applied) == 1
        assert run.applied[0].action == FixAction.MOVE_COMPONENT
        assert run.applied[0].target == "R2"


class TestP1AuditClosure:
    def test_board_edge_move_gated_by_default_min_auto_confidence(self):
        """默认 min_auto_confidence=0.80 须真实拦截高风险的 board_edge_margin 移动（confidence=0.70）。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[Pad("P_EDGE", "VCC", x=0.55, y=10.0, w=1.0, h=1.0, layer="top")],
        )
        run = run_with_fixes(geo, load_config())
        assert run.applied == []
        assert len(run.skipped) == 1
        assert run.skipped[0].action == FixAction.MANUAL
        assert "低于自动应用门槛" in run.skipped[0].expect

    def test_soldermask_bridge_deduplicated_under_ldi_1to1(self):
        """LDI 1:1（expansion=0）下，clearance_pad_pad 与 soldermask_bridge 不重复计数。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P2", "GND", x=6.08, y=5.0, w=1.0, h=1.0, layer="top"),
            ],
        )
        full = scan(geo, load_config())
        assert len(full.violations) == 1
        assert full.violations[0].rule_id == "clearance_pad_pad"
        # 单独指定 only=["soldermask_bridge"] 时仍可独立检测
        only_sm = scan(geo, load_config(), only=["soldermask_bridge"])
        assert len(only_sm.violations) == 1
        assert only_sm.violations[0].rule_id == "soldermask_bridge"

    def test_black_mask_011mm_reports_soldermask_bridge_not_copper_clearance(self):
        """jlc_black_mask 下铜间距仍为 0.10mm，0.11mm 间隙铜间距合法，仅由 soldermask_bridge(0.13mm) 拦截。"""
        cfg = load_config(profile="jlc_black_mask")
        assert cfg["min_pad_to_pad_mm"] == pytest.approx(0.10)
        assert cfg["min_soldermask_bridge_mm"] == pytest.approx(0.13)
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P2", "GND", x=6.11, y=5.0, w=1.0, h=1.0, layer="top"),
            ],
        )
        res = scan(geo, cfg)
        assert len(res.violations) == 1
        assert res.violations[0].rule_id == "soldermask_bridge"
        assert res.violations[0].limit == pytest.approx(0.13)

    def test_vcut_board_edge_not_double_reported(self):
        """V-CUT 板边只报 1 条 board_edge_margin（0.40mm），不重复报 vcut_margin。"""
        board = Board(width=20.0, height=20.0, vcut_enabled=True)
        board.vcut_lines = [["v", 0.0], ["v", 20.0], ["h", 0.0], ["h", 20.0]]
        geo = Geometry(
            board=board,
            pads=[Pad("P_VCUT", "VCC", x=0.80, y=10.0, w=1.0, h=1.0, layer="top")],
        )
        res = scan(geo, load_config())
        rules = [v.rule_id for v in res.violations]
        assert rules == ["board_edge_margin"]
        assert res.violations[0].limit == pytest.approx(0.40)

    def test_lceda_payload_populates_layer_stack_silks_and_nets(self):
        """6 层板经过 from_lceda_payload 不再硬编码成 2 层，且自动填充 silks 与 nets。"""
        payload = {
            "board": {"width": 1000, "height": 1000},
            "pads": [
                {"id": "P1", "net": "VCC", "x": 200, "y": 200, "pad": ["RECT", 40, 40], "layer": 1},
            ],
            "vias": [],
            "lines": [
                {"id": "T_IN1", "net": "GND", "layer": 15, "x1": 100, "y1": 100, "x2": 400, "y2": 100, "width": 10},
                {"id": "T_IN2", "net": "VCC", "layer": 16, "x1": 100, "y1": 200, "x2": 400, "y2": 200, "width": 10},
                {"id": "T_IN3", "net": "SIG1", "layer": 17, "x1": 100, "y1": 300, "x2": 400, "y2": 300, "width": 10},
                {"id": "T_IN4", "net": "SIG2", "layer": 18, "x1": 100, "y1": 400, "x2": 400, "y2": 400, "width": 10},
                {"id": "S_TOP", "net": "", "layer": 3, "x1": 500, "y1": 500, "x2": 600, "y2": 500, "width": 6},
            ],
        }
        geo = from_lceda_payload(payload)
        assert len(geo.board.layer_stack) == 6
        assert len(geo.silks) == 1
        assert geo.nets == {"VCC": 2, "GND": 1, "SIG1": 1, "SIG2": 1}
