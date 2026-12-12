"""精确几何引擎单测。"""

from __future__ import annotations

import math

import pytest

from dfm_agent.geometry_engine import (
    Capsule,
    Circle,
    Polygon,
    Rect,
    candidate_pairs,
    pad_mask_shape,
    pad_shape,
    shape_distance,
    shape_to_board_edge,
    shape_to_segment,
    track_shapes,
)
from dfm_agent.models import Board, Pad, Point, Track


class TestRect:
    def test_axis_aligned_distance(self):
        a = Rect(0, 0, 2, 2)
        b = Rect(3, 0, 2, 2)
        assert shape_distance(a, b) == pytest.approx(1.0)

    def test_overlap_is_zero(self):
        assert shape_distance(Rect(0, 0, 2, 2), Rect(1, 0, 2, 2)) == 0.0

    def test_rotated_bbox(self):
        r = Rect(0, 0, 2, 2, 45)
        x0, y0, x1, y1 = r.aabb()
        half = math.sqrt(2)
        assert x0 == pytest.approx(-half)
        assert x1 == pytest.approx(half)
        assert y0 == pytest.approx(-half)
        assert y1 == pytest.approx(half)

    def test_rotated_distance(self):
        a = Rect(0, 0, 2, 2, 45)
        b = Rect(3, 0, 2, 2)
        # 旋转正方形右边界 x=sqrt(2)，b 左边界 2
        assert shape_distance(a, b) == pytest.approx(2 - math.sqrt(2), abs=1e-6)


class TestCircle:
    def test_circle_rect(self):
        assert shape_distance(Circle(0, 0, 1), Rect(3, 0, 2, 2)) == pytest.approx(1.0)

    def test_circle_circle(self):
        assert shape_distance(Circle(0, 0, 1), Circle(3, 0, 1)) == pytest.approx(1.0)

    def test_circle_overlap(self):
        assert shape_distance(Circle(0, 0, 1), Circle(1.5, 0, 1)) == 0.0


class TestCapsule:
    def test_parallel_capsules(self):
        a = Capsule(Point(0, 0), Point(2, 0), 0.5)
        b = Capsule(Point(0, 3), Point(2, 3), 0.5)
        assert shape_distance(a, b) == pytest.approx(2.0)

    def test_capsule_rect(self):
        cap = Capsule(Point(0, 0), Point(2, 0), 0.5)
        rect = Rect(4, 0, 2, 2)  # 左边界 3.0，胶囊右端 2.5 -> 间距 0.5
        assert shape_distance(cap, rect) == pytest.approx(0.5)


class TestPolygon:
    def test_polygon_rect(self):
        poly = Polygon((Point(0, 0), Point(2, 0), Point(2, 2), Point(0, 2)))
        rect = Rect(4, 0, 2, 2)  # 左边界 3.0，多边形右边界 2.0 -> 间距 1.0
        assert shape_distance(poly, rect) == pytest.approx(1.0)

    def test_polygon_overlap(self):
        poly = Polygon((Point(0, 0), Point(2, 0), Point(2, 2), Point(0, 2)))
        assert shape_distance(poly, Rect(1, 0, 2, 2)) == 0.0

    def test_point_inside_polygon(self):
        poly = Polygon((Point(0, 0), Point(4, 0), Point(4, 4), Point(0, 4)))
        assert shape_distance(Circle(2, 2, 0.5), poly) == 0.0


class TestPadShapes:
    def test_circle_pad(self):
        s = pad_shape(Pad("P", "N", 10, 10, 2, 2, shape="circle"))
        assert isinstance(s, Circle)
        assert s.r == pytest.approx(1.0)

    def test_obround_pad_horizontal(self):
        s = pad_shape(Pad("P", "N", 10, 10, 3, 1, shape="obround"))
        assert isinstance(s, Capsule)
        assert s.p1 == Point(9, 10)
        assert s.p2 == Point(11, 10)
        assert s.r == pytest.approx(0.5)

    def test_rotated_rect_pad(self):
        s = pad_shape(Pad("P", "N", 10, 10, 2, 1, rot=90))
        assert isinstance(s, Rect)
        assert s.rot == 90

    def test_mask_expansion(self):
        p = Pad("P", "N", 10, 10, 2, 1)
        m = pad_mask_shape(p, 0.05)
        assert isinstance(m, Rect)
        assert m.w == pytest.approx(2.1)
        assert m.h == pytest.approx(1.1)


class TestBoardEdge:
    def test_inside_pad_distance(self):
        board = Board(width=50, height=40)
        p = Pad("P", "N", 10, 10, 1, 1)
        assert shape_to_board_edge(pad_shape(p), board) == pytest.approx(9.5)

    def test_crossing_pad_is_zero(self):
        board = Board(width=50, height=40)
        p = Pad("P", "N", 0.2, 10, 0.5, 0.5)
        assert shape_to_board_edge(pad_shape(p), board) == 0.0

    def test_track_capsules(self):
        t = Track("T", "N", 0.2, [Point(1, 1), Point(10, 1)])
        caps = track_shapes(t)
        assert len(caps) == 1
        assert caps[0].r == pytest.approx(0.1)


class TestCandidatePairs:
    def test_only_near_pairs(self):
        items = [
            ("A", (0, 0, 1, 1)),
            ("B", (0.5, 0, 1.5, 1)),
            ("C", (100, 100, 101, 101)),
        ]
        pairs = set(candidate_pairs(items, reach=1.0))
        assert ("A", "B") in pairs
        assert ("A", "C") not in pairs
        assert ("B", "C") not in pairs


class TestNonRectangularBoardOutline:
    """非矩形/异形板框（L 形凹槽、倒角）精确距边与外部防漏报测试。"""

    def test_l_shape_notch_edge_and_outside_detection(self):
        from dfm_agent.geometry_engine import point_in_polygon, shape_to_board_edge
        from dfm_agent.models import Board, Pad, Point

        # 40x40 外接矩形，右上角切掉 20x20 缺口形成 L 形
        l_outline = [
            Point(0, 0), Point(40, 0), Point(40, 20),
            Point(20, 20), Point(20, 40), Point(0, 40),
        ]
        board = Board(width=40.0, height=40.0, outline=l_outline)

        # 1) 焊盘落在右上缺口外部 (30, 30)：矩形近似会误判为安全 10mm，精确多边形必须返回 0.0
        assert point_in_polygon(Point(30, 30), l_outline) is False
        pad_out = Pad("P_OUT", "GND", x=30.0, y=30.0, w=1.0, h=1.0)
        assert shape_to_board_edge(pad_shape(pad_out), board) == pytest.approx(0.0, abs=1e-9)

        # 2) 焊盘紧贴 L 形内凹边 y=20：中心 (25, 19.35)，高 1.0 -> 上边缘 y=19.85，距凹槽边仅 0.15mm
        pad_near = Pad("P_NEAR", "VCC", x=25.0, y=19.35, w=1.0, h=1.0)
        assert shape_to_board_edge(pad_shape(pad_near), board) == pytest.approx(0.15, abs=1e-4)

        # 3) 焊盘在 L 形安全腹地 (10, 10)，距最近边 9.5mm
        pad_safe = Pad("P_SAFE", "VCC", x=10.0, y=10.0, w=1.0, h=1.0)
        assert shape_to_board_edge(pad_shape(pad_safe), board) == pytest.approx(9.5, abs=1e-4)

    def test_chamfered_board_catches_corner_violation(self):
        from dfm_agent.config import load_config
        from dfm_agent.models import Board, Geometry, Pad, Point
        from dfm_agent.scanner import scan

        # 右下角切斜角 45° 倒角 (10mm)
        chamfer = [
            Point(0, 0), Point(30, 0), Point(40, 10),
            Point(40, 40), Point(0, 40),
        ]
        geo = Geometry(
            board=Board(width=40.0, height=40.0, outline=chamfer),
            # 焊盘中心在 (38, 2)，位于被切掉的右下斜角外部
            pads=[Pad("P_CORNER", "GND", x=38.0, y=2.0, w=1.0, h=1.0)],
        )
        res = scan(geo, cfg=load_config(), only=["board_edge_margin"])
        assert len(res.violations) == 1
        assert res.violations[0].objects == ["P_CORNER"]
        assert res.violations[0].measured == pytest.approx(0.0, abs=1e-6)
