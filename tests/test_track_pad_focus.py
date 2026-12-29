"""线盘净距只更新观察点，既有位置、基线和画布原点约定不变。"""
import unittest

from dfm_agent import Board, Geometry, Pad, Point, Track, load_config, scan
from dfm_agent.baseline import make_snapshot
from dfm_agent.geometry_engine import Circle, pad_shape, shape_distance
from dfm_agent.local_context import extract_violation_context
from dfm_agent.models import Severity
from dfm_agent.server import _attach_raw_location_mil


class TestTrackPadFocus(unittest.TestCase):
    def check_one(self, pad, pts, width=.20, net="SIG1"):
        track = Track("trace", net, width, [Point(x, y) for x, y in pts])
        geo = Geometry(Board(50., 40.), pads=[pad], tracks=[track])
        result = scan(geo, cfg=load_config(profile="jlc_default"), only=["clearance_track"])
        self.assertEqual(len(result.violations), 1)
        issue = result.violations[0]
        self.assertEqual(issue.objects, ["trace", pad.id])
        self.assertEqual(issue.severity, Severity.MORTAL)
        self.assertEqual(issue.location, Point(*pts[0]))
        self.assertIsNotNone(issue.focus_location)
        snap = make_snapshot(result)["items"][0]
        self.assertEqual((snap["x"], snap["y"]), (round(pts[0][0], 2), round(pts[0][1], 2)))
        shown = issue.to_dict()
        self.assertEqual(shown["location"], {"x": pts[0][0], "y": pts[0][1]})
        center = extract_violation_context(geo, issue)["location_mm"]
        self.assertEqual(center, [shown["focus_location"]["x"], shown["focus_location"]["y"]])
        return result, issue

    def test_trace_through_protected_pad(self):
        result, v = self.check_one(Pad("J1.2", "GND", 6.35, 12.7, 1.524, 1.524),
                                   [(3.81, 12.7), (11.43, 12.7)], .6096, "VDD24V")
        self.assertEqual(v.to_dict()["focus_location"], {"x": 6.35, "y": 12.7})
        self.assertAlmostEqual(v.measured, -.3048)
        self.assertNotIn("减小线宽", v.fix_hint)
        self.assertEqual(result.fixes[0].action.value, "manual")

    def test_edge_clearance_uses_closest_point(self):
        pad = Pad("R2.2", "GND", 18.53336, 12.7, .80648, .86401)
        result, v = self.check_one(pad, [(12.954, 12.7), (29.083, 14.605)], .2032)
        self.assertEqual(v.to_dict()["focus_location"], {"x": 18.109, "y": 13.309})
        self.assertAlmostEqual(v.measured, .07650974, places=7)
        self.assertEqual(result.fixes[0].action.value, "narrow_trace")

    def test_bridge_keeps_anchor_and_focus_separate(self):
        _, v = self.check_one(Pad("U1.1", "GND", 20., 10., 1., 1.),
                              [(4., 10.68), (35., 10.68)])
        item = v.to_dict()
        _attach_raw_location_mil({"violations": [item]}, None)
        self.assertNotIn("raw_focus_mil", item)
        self.assertNotIn("raw_location_mil", item)
        _attach_raw_location_mil({"violations": [item]}, (-50., 100.))
        self.assertEqual(item["raw_location_mil"], [107.48, 520.47])
        self.assertEqual(item["raw_focus_mil"], [737.4, 520.47])

    def test_projection_on_later_segment_and_reverse(self):
        pad = Pad("Q.1", "B", 12., 8., 1., 1., shape="circle")
        pts = [(2., 2.), (12., 2.), (12., 13.)]
        for route in (pts, pts[::-1]):
            _, v = self.check_one(pad, route)
            self.assertEqual(v.focus, Point(12., 8.))

    def test_singleton_duplicate_and_endpoint(self):
        pad = Pad("Q.1", "B", 8., 4., 1., 1.)
        for route in ([(7.4, 4.)], [(7.4, 4.)] * 2, [(4., 4.), (7.4, 4.)]):
            _, v = self.check_one(pad, route)
            self.assertEqual(v.focus, Point(7.4, 4.))

    def test_rotated_and_obround_and_concave(self):
        for pad in [Pad("R", "GND", 12., 9., 2., 1., rot=30.),
                    Pad("C", "GND", 12., 9., 2., .8, rot=45., shape="obround"),
                    Pad("P", "GND", 12., 9., 2., 2., shape="polygon",
                        points=[Point(11., 8.), Point(13., 8.), Point(13., 9.), Point(11.5, 9.),
                                Point(11.5, 10.), Point(11., 10.)])]:
            with self.subTest(pad=pad.id):
                _, v = self.check_one(pad, [(4., 10.01), (18., 10.01)])
                self.assertAlmostEqual(v.focus.y, 10.01)
                d = shape_distance(pad_shape(pad), Circle(v.focus.x, v.focus.y, 0.))
                self.assertAlmostEqual(d, v.measured + .10, places=6)

    def test_adequate_and_same_net_stay_clear(self):
        for net, y in [("GND", 4.), ("SIG1", 8.)]:
            board = Geometry(Board(50, 40), pads=[Pad("P", "GND", 8., 4., 1., 1.)],
                             tracks=[Track("trace", net, .2, [Point(2., y), Point(12., y)])])
            self.assertEqual(scan(board, only=["clearance_track"]).violations, [])
