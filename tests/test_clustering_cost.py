"""聚类与成本估算的测试。"""

from __future__ import annotations

import pytest

from dfm_agent.clustering import cluster
from dfm_agent.cost import compare_finish, estimate, estimate_violation_impact
from dfm_agent.models import Point, Severity, Violation


def _v(rule: str, x: float, y: float, measured: float,
       severity=Severity.MORTAL) -> Violation:
    return Violation(
        rule_id=rule, severity=severity, message="test",
        objects=[f"O{int(x)}_{int(y)}"], location=Point(x, y),
        measured=measured, limit=0.15, basis="b", fix_hint="h",
    )


class TestClustering:
    def test_empty(self):
        assert cluster([]) == []

    def test_single_violation(self):
        cl = cluster([_v("clearance_pad_pad", 10, 10, 0.13)])
        assert len(cl) == 1
        assert cl[0].count == 1
        assert cl[0].basis == "single"

    def test_nearby_same_value_groups_together(self):
        """同一元件周围 4 条同值违例应聚成 1 组。"""
        vs = [_v("clearance_pad_pad", 10 + i * 0.5, 10, 0.130) for i in range(4)]
        cl = cluster(vs, adjacent_radius=4.0)
        assert len(cl) == 1
        assert cl[0].count == 4
        assert cl[0].basis == "root_cause"

    def test_far_apart_stays_separate(self):
        """相距很远的违例不能合并，否则丢失行动粒度。"""
        vs = [
            _v("clearance_pad_pad", 10, 10, 0.130),
            _v("clearance_pad_pad", 50, 50, 0.130),
        ]
        cl = cluster(vs, adjacent_radius=4.0)
        assert len(cl) == 2
        assert all(c.count == 1 for c in cl)

    def test_different_value_not_merged(self):
        """实测值差异大的不应视为同根因。"""
        vs = [
            _v("clearance_pad_pad", 10, 10, 0.130),
            _v("clearance_pad_pad", 10.5, 10, 0.020),
        ]
        cl = cluster(vs, adjacent_radius=4.0)
        assert len(cl) == 2

    def test_different_rule_separate(self):
        vs = [
            _v("clearance_pad_pad", 10, 10, 0.130),
            _v("trace_width", 10, 10, 0.080, severity=Severity.COST),
        ]
        cl = cluster(vs)
        assert len(cl) == 2
        assert {c.rule_id for c in cl} == {"clearance_pad_pad", "trace_width"}

    def test_compression_ratio(self):
        """11 个元件 × 4 条 = 44 条，应压成 11 组。"""
        vs = []
        for comp in range(11):
            ox = 10 + (comp % 4) * 8
            oy = 10 + (comp // 4) * 8
            for k in range(4):
                vs.append(_v("clearance_pad_pad", ox + k * 0.5, oy, 0.130))
        cl = cluster(vs, adjacent_radius=4.0)
        assert len(vs) == 44
        assert len(cl) == 11, f"期望 11 组，实际 {len(cl)}"

    def test_fatal_sorted_first(self):
        vs = [
            _v("trace_width", 10, 10, 0.08, severity=Severity.COST),
            _v("clearance_pad_pad", 20, 20, 0.13),
        ]
        cl = cluster(vs)
        assert cl[0].severity == "fatal"

    def test_action_text_present(self):
        cl = cluster([_v("clearance_pad_pad", 10, 10, 0.13)])
        assert cl[0].action


class TestCost:
    def test_basic_estimate(self):
        e = estimate(100, 100, layers=2, qty=5, finish="osp")
        # 0.01 m2 × 410 × 5 = 20.5
        assert e.board_cost_cny == pytest.approx(20.5, abs=0.01)
        assert e.finish_cost_cny == 0.0
        assert e.total_cny == pytest.approx(20.5, abs=0.01)

    def test_layers_price_tier(self):
        e2 = estimate(100, 100, layers=2, qty=1)
        e4 = estimate(100, 100, layers=4, qty=1)
        assert e4.board_cost_cny > e2.board_cost_cny

    def test_hasl_costs_more_than_osp(self):
        rows = compare_finish(100, 100, 2, 5)
        hasl = next(r for r in rows if r["finish"] == "hasl_leadfree")
        osp = next(r for r in rows if r["finish"] == "osp")
        assert hasl["total_cny"] > osp["total_cny"]
        assert osp["saving_vs_hasl_cny"] > 0

    def test_rework_only_when_fatal(self):
        no_fatal = estimate(100, 100, 2, 5, fatal_count=0)
        with_fatal = estimate(100, 100, 2, 5, fatal_count=3)
        assert no_fatal.avoidable_rework_cny == 0
        assert with_fatal.avoidable_rework_cny > 0

    def test_notes_mention_source(self):
        e = estimate(100, 100, 4, 5)
        assert any("4 层" in n for n in e.notes)


class TestViolationImpact:
    def test_empty_violations(self):
        imp = estimate_violation_impact([])
        assert imp.surcharge_cny == 0.0
        assert imp.rework_risk_cny == 0.0
        assert imp.delay_days == 0
        assert imp.items == []

    def test_dedup_cost_and_eq_delay(self):
        """同规则多条 cost 违例按单份工程单去重计费；delay 项触发 EQ 延期。"""
        vs = [
            _v("trace_width", 10, 10, 0.08, severity=Severity.COST),
            _v("trace_width", 20, 10, 0.08, severity=Severity.COST),
            _v("silk_on_pad", 30, 10, 0.0, severity=Severity.DELAY),
        ]
        imp = estimate_violation_impact(vs, qty=5)
        assert imp.surcharge_cny == 50.0
        assert imp.rework_risk_cny == 0.0
        assert imp.delay_days == 1
        d = imp.to_dict()
        assert len(d["items"]) == 2
        assert d["surcharge_cny"] == 50.0

    def test_fatal_rework_and_html_report_embed(self):
        from dfm_agent.extractor import load_geometry
        from dfm_agent.reporter import render_html
        from dfm_agent.scanner import scan

        geo = load_geometry(snapshot="cases/case1_clearance/extracted.json")
        res = scan(geo)
        imp = estimate_violation_impact(res.violations)
        assert imp.rework_risk_cny > 0
        assert imp.delay_days >= 3
        doc = render_html(res)
        assert "成本与交期影响估算" in doc
