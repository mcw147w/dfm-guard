"""合成线盘修复对照。自动收窄必须实际满足间距，不能只靠扫描容差放行。"""
import unittest

from dfm_agent import Board, Geometry, Pad, Point, Track, Via, load_config, scan
from dfm_agent.pipeline import run_with_fixes


class TestPadNarrowingPolicy(unittest.TestCase):
    def inspect(self, y, width=.2, net="SIG7", *, limit=.10, floor=.10):
        cfg = dict(load_config(profile="jlc_default"),
                   min_track_to_pad_mm=limit, min_trace_width_mm=floor)
        geo = Geometry(Board(42., 25.), pads=[Pad("U3.2", "GND", 24., 10., 1., 1.)],
                       tracks=[Track("e123", net, width, [Point(4., y), Point(37., y)])])
        run = run_with_fixes(geo, cfg)
        self.assertEqual(geo.tracks[0].width, width)
        self.assertEqual([v.rule_id for v in run.before.violations], ["clearance_track"])
        self.assertEqual(run.before.fatal_count, 1)
        return run

    def manual(self, run):
        fix, = run.before.fixes
        self.assertEqual(fix.action.value, "manual")
        self.assertEqual(fix.params, {})
        self.assertNotIn("减小线宽", run.before.violations[0].fix_hint)
        self.assertEqual(run.action_breakdown["manual_handoff_count"], 1)
        self.assertEqual(run.action_breakdown["rolled_back_count"], 0)
        self.assertEqual(run.applied, [])
        self.assertEqual(run.after.fatal_count, 1)
        self.assertEqual(run.after.violations[0].measured, run.before.violations[0].measured)

    def automatic(self, run):
        fix, = run.before.fixes
        self.assertEqual(fix.action.value, "narrow_trace")
        self.assertIn("减小线宽", run.before.violations[0].fix_hint)
        self.assertEqual(len(run.applied), 1)
        self.assertEqual(run.after.fatal_count, 0)
        self.assertFalse(run.regressions)

    def test_unprotected_trace_crosses_pad(self):
        self.manual(self.inspect(10.))

    def test_axis_touches_pad_boundary(self):
        self.manual(self.inspect(10.5))

    def test_positive_gap_still_too_small_at_min_width(self):
        self.manual(self.inspect(10.62))

    def test_respects_configured_min_width(self):
        self.manual(self.inspect(10.68, floor=.18))

    def test_respects_configured_pad_distance(self):
        self.manual(self.inspect(10.68, limit=.15))

    def test_sensitive_net_does_not_offer_narrowing(self):
        run = self.inspect(10.68, net="VDD24V")
        self.assertIn("电源", run.before.fixes[0].expect)
        self.manual(run)

    def test_ordinary_edge_gap_can_be_fixed(self):
        self.automatic(self.inspect(10.68))

    def test_wide_edge_overlap_can_be_fixed(self):
        run = self.inspect(10.69, width=.4)
        self.assertLess(run.before.violations[0].measured, 0.)
        self.automatic(run)

    def test_no_credit_for_gap_still_below_limit(self):
        self.manual(self.inspect(10.64995))

    def test_exact_limit_at_minimum_width(self):
        self.automatic(self.inspect(10.65))

    def test_minimum_trace_no_narrow_hint(self):
        self.manual(self.inspect(10.62, width=.1))

    def test_does_not_change_line_pair_or_via(self):
        cfg = load_config(profile="jlc_default")
        track = Track("e123", "SIG7", .2, [Point(4., 10.), Point(37., 10.)])
        for g in [Geometry(Board(42., 25.), tracks=[track,
                  Track("e124", "B", .2, [Point(4., 10.28), Point(37., 10.28)])]),
                  Geometry(Board(42., 25.), tracks=[track], vias=[Via("V1", "B", 15., 10.48, .3, .6)])]:
            res = scan(g, cfg, only=["clearance_track"], with_fixes=True)
            self.assertEqual([a.action.value for a in res.fixes], ["narrow_trace"])


if __name__ == "__main__":
    unittest.main()
