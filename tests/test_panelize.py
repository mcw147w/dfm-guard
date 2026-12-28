"""拼板求解器测试。

重点：
  1. 网格求解的数学正确性（数量、尺寸、利用率）
  2. 旋转与混合朝向
  3. 按订单量优化的省钱效果
  4. V-CUT 线生成
  5. 规格校验（官方约束）
"""

from __future__ import annotations

import pytest

from dfm_agent.panelize import (
    CutType,
    PanelSpec,
    check_panel_dfm,
    panel_cost,
    recommend_panel_plans,
    solve_for_qty,
    solve_grid,
    to_panelize_record,
    vcut_plan,
)


def _spec(**kw) -> PanelSpec:
    base = dict(max_w=250, max_h=250, rail=5, spacing=0, cut=CutType.VCUT)
    base.update(kw)
    return PanelSpec(**base)


class TestGridSolver:
    def test_stamp_exact_fit_does_not_charge_a_trailing_gap(self):
        spec = _spec(max_w=78, max_h=75.6, cut=CutType.STAMP, spacing=1.6, allow_rotate=False)
        grid = solve_grid(68, 32, spec)
        assert (grid.total, grid.row_count, grid.panel_h) == (2, 2, 75.6)
        assert solve_for_qty(68, 32, 2, spec).per_panel == 2
        assert recommend_panel_plans(68, 32, spec, need_qty=2)[0].per_panel == 2
        spec.max_h -= 0.001
        assert solve_grid(68, 32, spec).total == 1
        assert solve_for_qty(68, 32, 2, spec).per_panel == 1

    def test_basic_250x250(self):
        """100×50 板在 250×250 拼板（工艺边5）上：可用 240×240。"""
        r = solve_grid(100, 50, _spec())
        assert r.ok
        # 240/50=4 列(旋转), 240/100=2 行 -> 8；或 240/100=2 列, 240/50=4 行 -> 8
        assert r.total == 8
        assert r.utilization > 0.8

    def test_too_big_board_fails(self):
        r = solve_grid(300, 100, _spec())
        assert not r.ok
        assert "放不下" in r.reason or "无可用区" in r.reason

    def test_rail_eats_space(self):
        """工艺边加大，容量应不增。"""
        a = solve_grid(40, 30, _spec(rail=5))
        b = solve_grid(40, 30, _spec(rail=20))
        assert b.total <= a.total

    def test_no_rotation(self):
        """禁止旋转时，只按原朝向排。"""
        r = solve_grid(40, 30, _spec(allow_rotate=False))
        assert r.ok
        assert all(not row.rotated for row in r.rows)

    def test_panel_size_within_spec(self):
        r = solve_grid(40, 30, _spec())
        assert r.panel_w <= 250 + 1e-6
        assert r.panel_h <= 250 + 1e-6

    def test_utilization_bounds(self):
        r = solve_grid(50, 50, _spec())
        assert 0 < r.utilization <= 1.0

    def test_zero_board_fails(self):
        assert not solve_grid(0, 30, _spec()).ok
        assert not solve_grid(40, 0, _spec()).ok

    def test_spacing_reduces_capacity(self):
        a = solve_grid(40, 30, _spec(spacing=0))
        b = solve_grid(40, 30, _spec(spacing=2.0))
        assert b.total <= a.total


class TestQtyOptimization:
    def test_exact_fit_beats_surplus(self):
        """40×30 做 100 片：按量优化应能刚好或接近 100，且更便宜。"""
        spec = _spec()
        maxu = solve_grid(40, 30, spec)
        qty = solve_for_qty(40, 30, 100, spec)
        assert qty is not None
        assert qty.produced >= 100
        # 按量方案的余量应显著小于最大利用率方案
        maxu_panels = -(-100 // maxu.total)
        maxu_surplus = maxu_panels * maxu.total - 100
        assert qty.surplus <= maxu_surplus

    def test_saving_is_real(self):
        """验证省料在 40×30/100 场景下确实存在。"""
        spec = _spec()
        maxu = solve_grid(40, 30, spec)
        c = panel_cost(maxu, 40, 30, 100, spec)
        qty = solve_for_qty(40, 30, 100, spec)
        assert qty is not None
        assert qty.cost_cny < c["cost_actual"]

    def test_qty_covers_demand(self):
        for n in (10, 50, 100, 233):
            p = solve_for_qty(40, 30, n, _spec())
            assert p is not None
            assert p.produced >= n

    def test_zero_qty(self):
        assert solve_for_qty(40, 30, 0, _spec()) is None


class TestVcut:
    def test_grid_generates_lines(self):
        spec = _spec()
        r = solve_grid(40, 30, spec)
        lines = vcut_plan(r, 40, 30, spec)
        assert len(lines) > 0
        # 竖线数 = 每行(块数-1) 之和
        expect_v = sum(max(0, row.count - 1) for row in r.rows)
        assert sum(1 for l in lines if l.orientation == "v") == expect_v

    def test_stamp_mode_no_vcut(self):
        spec = _spec(cut=CutType.STAMP, spacing=1.6)
        r = solve_grid(40, 30, spec)
        assert vcut_plan(r, 40, 30, spec) == []

    def test_single_board_no_vcut(self):
        spec = _spec()
        r = solve_grid(200, 200, spec)   # 只能放 1 块
        if r.ok and r.total <= 1:
            assert vcut_plan(r, 200, 200, spec) == []


class TestSpecValidation:
    def test_rail_too_small(self):
        probs = _spec(rail=2).validate()
        assert any("工艺边" in p for p in probs)

    def test_stamp_spacing_too_small(self):
        probs = _spec(cut=CutType.STAMP, spacing=1.0).validate()
        assert any("邮票孔" in p for p in probs)

    def test_valid_spec_no_problem(self):
        assert _spec(rail=5, cut=CutType.STAMP, spacing=1.6).validate() == []

    def test_oversize_panel(self):
        probs = _spec(max_w=600, max_h=600).validate()
        assert any("上限" in p for p in probs)


class TestPanelizeRecord:
    def test_record_structure(self):
        spec = _spec()
        r = solve_grid(40, 30, spec)
        rec = to_panelize_record(r, spec)
        assert rec["on"] is True
        assert rec["row"] == len(r.rows)
        assert rec["column"] == r.max_cols
        # 单位是 mil
        assert "rowSpacing" in rec and "columnSpacing" in rec

    def test_failed_result_gives_off(self):
        bad = solve_grid(300, 300, _spec())
        rec = to_panelize_record(bad, _spec())
        assert rec["on"] is False


class TestPanelDfmLinkage:
    """DFM × 拼板联动预检测试。"""

    def test_safe_board_allows_vcut(self):
        from dfm_agent.models import Board, Geometry, Pad

        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0)],
        )
        spec = _spec()
        res = solve_grid(40.0, 30.0, spec)
        chk = check_panel_dfm(40.0, 30.0, spec, result=res, geo=geo)
        assert chk.geometry_checked is True
        assert chk.vcut_safe is True
        assert chk.stamp_safe is True
        assert chk.recommended_cut == "vcut"
        assert chk.conflicts == []

    def test_vcut_margin_conflict_recommends_stamp(self):
        """距板边 0.25mm（在 [0.20, 0.40) 区间）：锣边安全但 V-CUT 冲突 -> 推荐邮票孔。"""
        from dfm_agent.models import Board, Geometry, Pad

        # 中心 x=0.75, 宽 w=1.0 -> 左边缘到 x=0 板边距离为 0.25mm
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[Pad("P_EDGE", "GND", x=0.75, y=15.0, w=1.0, h=1.0)],
        )
        spec = _spec()
        res = solve_grid(40.0, 30.0, spec)
        chk = check_panel_dfm(40.0, 30.0, spec, result=res, geo=geo)
        assert chk.geometry_checked is True
        assert chk.stamp_safe is True
        assert chk.vcut_safe is False
        assert chk.recommended_cut == "stamp"
        assert len(chk.conflicts) == 1
        assert chk.conflicts[0].object_id == "P_EDGE"
        assert chk.conflicts[0].edge == "left"
        assert chk.conflicts[0].conflict_type == "vcut_margin"
        assert chk.conflicts[0].distance_mm == pytest.approx(0.25, abs=1e-4)

    def test_route_margin_conflict_requires_board_fix(self):
        """距板边 0.10mm (<0.20mm)：V-CUT 与邮票孔均有铣边露铜风险。"""
        from dfm_agent.models import Board, Geometry, Via

        # 过孔中心 y=0.40, 外径 pad=0.60 -> 底边距 bottom 边仅 0.10mm
        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            vias=[Via("V_CLOSE", "GND", x=10.0, y=0.40, drill=0.30, pad=0.60)],
        )
        spec = _spec()
        res = solve_grid(40.0, 30.0, spec)
        chk = check_panel_dfm(40.0, 30.0, spec, result=res, geo=geo)
        assert chk.stamp_safe is False
        assert chk.vcut_safe is False
        assert chk.recommended_cut == "fix_board_first"
        assert chk.conflicts[0].conflict_type == "route_margin"
        assert chk.conflicts[0].edge == "bottom"

    def test_small_panel_triggers_vcut_min_size_issue(self):
        """拼板总外形 < 70mm 时，V-CUT 机台无法夹持，应自动检出并建议改邮票孔。"""
        spec = _spec(max_w=65.0, max_h=65.0, rail=5.0, cut=CutType.VCUT)
        res = solve_grid(25.0, 25.0, spec)
        assert res.ok and res.total > 1
        assert res.panel_w < 70.0
        chk = check_panel_dfm(25.0, 25.0, spec, result=res, geo=None)
        assert chk.geometry_checked is False
        assert chk.vcut_safe is False
        assert chk.recommended_cut == "stamp"
        assert len(chk.size_issues) >= 1


class TestTopPlansRecommendation:
    """TOP-3 多方案经济与工艺协同求解测试。"""

    def test_includes_100x100_special_box_plan(self):
        """40×30mm 小板应能产出卡入 <=100×100mm 特价框的候选方案。"""
        plans = recommend_panel_plans(40.0, 30.0, _spec(), need_qty=30)
        assert 1 <= len(plans) <= 3
        assert sum(1 for p in plans if p.recommended) == 1
        assert plans[0].recommended is True
        special = [p for p in plans if p.within_100x100]
        assert len(special) >= 1
        for sp in special:
            assert sp.panel_w <= 100.0 + 1e-6
            assert sp.panel_h <= 100.0 + 1e-6

    def test_edge_conflict_promotes_stamp_to_top1(self):
        """当单板边缘存在 <0.40mm 焊盘冲突时，TOP-1 推荐必须自动切换为安全的邮票孔方案。"""
        from dfm_agent.models import Board, Geometry, Pad

        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[Pad("P_USB", "VBUS", x=39.25, y=15.0, w=1.0, h=1.0)],  # 右边距 0.25mm
        )
        plans = recommend_panel_plans(40.0, 30.0, _spec(), need_qty=36, geo=geo)
        assert len(plans) >= 1
        top1 = plans[0]
        assert top1.recommended is True
        assert top1.dfm_safe is True
        assert top1.cut == "stamp"
        assert top1.spacing_mm >= 1.6

    def test_cli_panelize_json_and_auto_safe(self, tmp_path, capsys):
        """CLI panelize --geometry --json 与 --auto-safe 端到端契约测试。"""
        import json
        from dfm_agent.__main__ import main

        snap = tmp_path / "edge_board.json"
        snap.write_text(
            json.dumps({
                "board": {"width": 40.0, "height": 30.0, "layer_stack": ["L1", "L2"]},
                "pads": [
                    {"id": "P1", "net": "GND", "x": 0.75, "y": 15.0,
                     "w": 1.0, "h": 1.0, "shape": "rect", "rot": 0, "layer": "top"}
                ],
                "vias": [],
                "tracks": [],
                "silks": [],
                "nets": {"GND": 1},
            }),
            encoding="utf-8",
        )

        rc = main([
            "panelize", "--geometry", str(snap),
            "--qty", "30", "--auto-safe", "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert "dfm_check" in payload
        assert "top_plans" in payload
        assert payload["dfm_check"]["geometry_checked"] is True
        assert payload["dfm_check"]["recommended_cut"] == "stamp"
        # 开启 --auto-safe 后，主 spec 自动切换为 TOP-1 的 stamp 安全方案
        assert payload["spec"]["cut"] == "stamp"
        assert len(payload["top_plans"]) >= 1
        assert payload["top_plans"][0]["recommended"] is True

        from dfm_agent.config import load_config
        import yaml

        profile = tmp_path / "rails.yaml"
        profile.write_text(yaml.safe_dump(dict(load_config(), min_panel_rail_mm=4)), encoding="utf-8")
        for cmd in (["panelize", "--geometry", str(snap)], ["mix-panel", "--board", "A:40x30:2"]):
            assert main([*cmd, "--rail", "3.5", "--profile", "jlc_default", "--json"]) == 0
            capsys.readouterr()
            assert main([*cmd, "--rail", "3.5", "--config", str(profile)]) == 2
            assert "4mm" in capsys.readouterr().err
            assert main([*cmd, "--rail", "4", "--config", str(profile), "--json"]) == 0
            capsys.readouterr()
            assert main([*cmd, "--profile", "missing_rails"]) == 2
            assert "missing_rails" in capsys.readouterr().err


class TestPanelSvgAndHtmlReport:
    """拼板内联 SVG 工程图与单文件 HTML 报告测试。"""

    def test_vcut_and_stamp_svg_elements(self):
        from dfm_agent.reporter import render_panel_svg

        # V-CUT 模式应画出虚线走刀线
        spec_v = _spec(max_w=100, max_h=100, rail=5, cut=CutType.VCUT)
        res_v = solve_grid(40.0, 30.0, spec_v)
        svg_v = render_panel_svg(40.0, 30.0, res_v, spec_v)
        assert svg_v.startswith("<svg") and svg_v.endswith("</svg>")
        assert "stroke-dasharray" in svg_v
        assert "≤100mm 特价框" in svg_v

        # STAMP 邮票孔模式应画出圆孔桥接且无 V-CUT 虚线
        spec_s = _spec(max_w=100, max_h=100, rail=5, spacing=1.6, cut=CutType.STAMP)
        res_s = solve_grid(40.0, 30.0, spec_s)
        svg_s = render_panel_svg(40.0, 30.0, res_s, spec_s)
        assert "邮票孔桥接" in svg_s
        assert "stroke-dasharray" not in svg_s

    def test_infeasible_svg_fallback(self):
        from dfm_agent.reporter import render_panel_svg

        bad = solve_grid(400.0, 400.0, _spec())
        svg = render_panel_svg(400.0, 400.0, bad, _spec())
        assert "无法生成可行拼板排布" in svg

    def test_panel_html_offline_and_topic_tag(self, tmp_path):
        from dfm_agent.models import Board, Geometry, Pad
        from dfm_agent.reporter import write_panel_html

        geo = Geometry(
            board=Board(width=40.0, height=30.0),
            pads=[Pad("P_EDGE", "GND", x=0.75, y=15.0, w=1.0, h=1.0)],
        )
        spec = _spec()
        res = solve_grid(40.0, 30.0, spec)
        chk = check_panel_dfm(40.0, 30.0, spec, result=res, geo=geo)
        plans = recommend_panel_plans(40.0, 30.0, spec, need_qty=30, geo=geo)
        cost = panel_cost(res, 40.0, 30.0, 30, spec)

        out_html = tmp_path / "panel_report.html"
        write_panel_html(out_html, 40.0, 30.0, res, spec,
                         cost=cost, dfm_check=chk, top_plans=plans)
        txt = out_html.read_text(encoding="utf-8")
        assert "<svg" in txt
        assert "#嘉立创EDA AI生态热身赛" in txt
        assert "TOP-3 候选拼板方案对比" in txt
        assert "P_EDGE" in txt
        # 交互式工作台要素（图层开关、方案切换模板与一键复制命令）
        assert "toggleLayer" in txt
        assert "selectPlan" in txt
        assert "plan-svg-1" in txt
        assert "layer-tooling" in txt
        assert "copyCli" in txt
        # 零外部资源依赖（无外部 CDN 脚本或样式表）
        assert "<script src=" not in txt
        assert "<link rel=\"stylesheet\"" not in txt

    def test_cli_panelize_writes_html_and_scan_shows_clusters(self, tmp_path):
        from dfm_agent.__main__ import main

        out_panel_html = tmp_path / "p.html"
        rc = main([
            "panelize",
            "--geometry", "cases/case1_clearance/extracted.json",
            "--qty", "30",
            "--html", str(out_panel_html),
        ])
        assert rc == 0
        assert out_panel_html.exists()
        assert "<svg" in out_panel_html.read_text(encoding="utf-8")

        out_scan = tmp_path / "scan_out"
        main([
            "scan",
            "--geometry", "cases/case1_clearance/extracted.json",
            "--out", str(out_scan),
            "--quiet",
        ])
        scan_html = (out_scan / "report.html").read_text(encoding="utf-8")
        assert "告警根因聚类" in scan_html
