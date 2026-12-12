"""针对深度代码审计暴露的 P0/P1/P2 缺陷的永久回归测试。"""

from __future__ import annotations

from dfm_agent.config import load_config
from dfm_agent.extractor import from_lceda_payload
from dfm_agent.models import Board, Geometry, Pad, Point, Silkscreen, Track
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan


class TestAuditP0LayerAndHoleNormalization:
    """P0-1: from_lceda_payload 数字层号归一化 + hole 字段提取 + 插件孔参与全铜层间距检查。"""

    def test_layer_99_pth_overlapping_layer_1_smd_must_report_fatal(self):
        payload = {
            "outline": [[0, 0], [1000, 0], [1000, 1000], [0, 1000]],
            "pads": [
                {
                    "id": "PTH_99",
                    "net": "GND",
                    "x": 500,
                    "y": 500,
                    "pad": ["ELLIPSE", 60, 60],
                    "hole": ["ROUND", 31.496],  # 0.80 mm
                    "layer": 99,
                },
                {
                    "id": "SMD_1",
                    "net": "VCC",
                    "x": 500,
                    "y": 500,
                    "pad": ["RECT", 40, 40],
                    "layer": 1,
                },
            ],
            "vias": [],
            "lines": [
                {
                    "id": "TRK_1",
                    "net": "SIG",
                    "layer": 1,
                    "width": 10,
                    "x1": 500,
                    "y1": 500,
                    "x2": 700,
                    "y2": 500,
                }
            ],
        }
        geo = from_lceda_payload(payload)
        pth = next(p for p in geo.pads if p.id == "PTH_99")
        smd = next(p for p in geo.pads if p.id == "SMD_1")
        assert pth.layer == "through"
        assert smd.layer == "top"
        assert pth.hole_diameter == 0.8
        assert pth.is_smd is False

        res = scan(geo, load_config())
        rules_hit = {v.rule_id for v in res.violations}
        assert "clearance_pad_pad" in rules_hit
        assert "clearance_track" in rules_hit
        assert "drill_to_copper" in rules_hit


class TestAuditP1PthAnnularAndHoleSpacing:
    """P1: 插件孔焊环（双面 >=0.18mm / 多层 >=0.15mm）与插件孔-插件孔 0.45mm 孔边距。"""

    def test_zero_annular_pth_pad_triggers_fatal(self):
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("PTH_ZERO", "GND", x=10.0, y=10.0, w=1.0, h=1.0, layer="through", is_smd=False, hole_diameter=1.0),
            ],
        )
        res = scan(geo, load_config(), only=["via_annular_ring"])
        assert len(res.violations) == 1
        assert res.violations[0].measured == 0.0
        assert res.violations[0].limit == 0.18

    def test_pth_to_pth_hole_edge_enforces_045mm(self):
        # 两颗插件孔直径 1.0mm，中心距 1.30mm -> 孔边到孔边 0.30mm < 官方 0.45mm -> 必报 fatal
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("PTH_A", "N1", x=5.0, y=10.0, w=1.4, h=1.4, layer="through", is_smd=False, hole_diameter=1.0),
                Pad("PTH_B", "N2", x=6.30, y=10.0, w=1.4, h=1.4, layer="through", is_smd=False, hole_diameter=1.0),
            ],
        )
        res = scan(geo, load_config(), only=["clearance_via_via"])
        assert len(res.violations) == 1
        assert res.violations[0].limit == 0.45


class TestAuditP0PipelineDedupeConfidenceAndDataQuality:
    """P0-2/P0-3/P0-4: 去重避免二次推移 + confidence 门控 + 空网络数据质量计数 + SilkOnPad 分层。"""

    def test_no_double_push_and_confidence_gate(self):
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P1", "N1", x=5.00, y=5.0, w=0.6, h=0.6),
                Pad("P2", "N2", x=5.68, y=5.0, w=0.6, h=0.6),
            ],
        )
        cfg = load_config()
        run = run_with_fixes(geo, cfg)
        # clearance_pad_pad 与 soldermask_bridge 同处违例，仅应移动 P2 一次，不发生 0.08 -> 0.14 双倍推移
        move_fixes = [f for f in run.applied if f.target == "P2"]
        assert len(move_fixes) == 1
        assert run.after.fatal_count == 0

        # 提高 min_auto_confidence=0.99 -> confidence=0.92 的 MOVE_PAD 应被门控拦截转人工
        strict_cfg = dict(cfg, min_auto_confidence=0.99)
        run_strict = run_with_fixes(geo, strict_cfg)
        assert len(run_strict.applied) == 0
        assert any("置信度" in (f.expect or "") for f in run_strict.skipped)

    def test_unassigned_net_stats_and_silk_layer_isolation(self):
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P_NONET", "", x=5.0, y=5.0, w=0.6, h=0.6, layer="top"),
                Pad("P_TOP", "VCC", x=10.0, y=10.0, w=1.0, h=1.0, layer="top"),
            ],
            silks=[
                # 底层丝印压在顶层 SMD 焊盘正下方 -> 不同层不应误报
                Silkscreen("SILK_BOT", x=10.0, y=10.0, w=1.0, h=1.0, layer="bottom_silk"),
            ],
        )
        res = scan(geo, load_config())
        assert res.geometry_stats.get("unassigned_net_pads") == 1
        assert not any(v.rule_id == "silk_on_pad" for v in res.violations)
