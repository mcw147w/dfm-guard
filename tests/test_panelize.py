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
    panel_cost,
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
