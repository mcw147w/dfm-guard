"""提取器单测：mil -> mm、形状解析、session id 解析。"""

from __future__ import annotations

import pytest

from dfm_agent.extractor import (
    _find_session_id,
    _parse_pad_shape,
    from_lceda_payload,
)


class TestSessionId:
    def test_dict(self):
        assert _find_session_id({"sessionId": 7}) == "7"
        assert _find_session_id({"session_id": "abc"}) == "abc"
        assert _find_session_id({"value": {"id": 3}}) == "3"

    def test_scalar(self):
        assert _find_session_id(5) == "5"
        assert _find_session_id("xyz") == "xyz"

    def test_missing(self):
        assert _find_session_id({"foo": "bar"}) == "bar"
        assert _find_session_id({}) is None


class TestPadShape:
    def test_ellipse_square_is_circle(self):
        shape, w, h, pts, unknown = _parse_pad_shape(["ELLIPSE", 40, 40])
        assert shape == "circle"
        assert w == 40 and h == 40
        assert pts is None
        assert unknown is False

    def test_ellipse_rect_is_obround(self):
        shape, w, h, _, _ = _parse_pad_shape(["ELLIPSE", 60, 40])
        assert shape == "obround"
        assert w == 60 and h == 40

    def test_rect(self):
        shape, w, h, _, _ = _parse_pad_shape(["RECT", 60, 30])
        assert shape == "rect"
        assert w == 60 and h == 30

    def test_polygon(self):
        shape, w, h, pts, unknown = _parse_pad_shape(
            ["POLYGON", [[0, 0], [100, 0], [100, 50], [0, 50]]]
        )
        assert shape == "polygon"
        assert w == 100 and h == 50
        assert len(pts) == 4
        assert unknown is False


class TestPayload:
    def test_mil_to_mm(self):
        payload = {
            "unit": "mil",
            "board": {"width": 1968.5, "height": 1574.8},  # 50 x 40 mm
            "pads": [
                {
                    "id": "P1", "net": "VCC",
                    "x": 393.7, "y": 393.7,  # 10 x 10 mm
                    "rot": 0, "pad": ["ELLIPSE", 39.37, 39.37],  # 1 mm circle
                    "layer": 1,
                }
            ],
            "vias": [
                {
                    "id": "V1", "net": "GND",
                    "x": 787.4, "y": 590.55,  # 20 x 15 mm
                    "drill": 11.811, "pad": 23.622,  # 0.3 / 0.6 mm
                }
            ],
            "lines": [
                {
                    "id": "T1", "net": "SIG", "layer": 1,
                    "x1": 0, "y1": 0, "x2": 393.7, "y2": 0,
                    "width": 9.8425,  # 0.25 mm
                }
            ],
        }
        geo = from_lceda_payload(payload)
        assert geo.board.width == pytest.approx(50.0, abs=0.01)
        assert geo.board.height == pytest.approx(40.0, abs=0.01)
        assert len(geo.pads) == 1
        pad = geo.pads[0]
        assert pad.x == pytest.approx(10.0, abs=0.01)
        assert pad.y == pytest.approx(10.0, abs=0.01)
        assert pad.shape == "circle"
        assert pad.w == pytest.approx(1.0, abs=0.001)
        assert len(geo.vias) == 1
        assert geo.vias[0].drill == pytest.approx(0.3, abs=0.001)
        assert geo.vias[0].pad == pytest.approx(0.6, abs=0.001)
        assert len(geo.tracks) == 1
        assert geo.tracks[0].width == pytest.approx(0.25, abs=0.001)
        assert geo.tracks[0].pts[1].x == pytest.approx(10.0, abs=0.01)

    def test_board_bbox_fallback(self):
        payload = {
            "board": {},
            "pads": [{"x": 393.7, "y": 393.7, "pad": ["RECT", 40, 40]}],
            "vias": [],
            "lines": [],
        }
        geo = from_lceda_payload(payload)
        assert geo.board.width > 10.0
        assert geo.board.height > 10.0
