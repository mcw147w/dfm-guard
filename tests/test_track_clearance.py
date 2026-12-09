"""clearance_track 规则测试 —— 专门守住「加宽走线造成贴线」这个假修复。

背景：fixer 的 WIDEN_TRACE 会把窄线加宽到下限。如果邻线很近，加宽后铜可能贴上，
而修复前的规则集里没有任何走线间距检查，复扫会报「已解决 + 零回归」。
本文件锁死这条安全网。
"""

from __future__ import annotations

import pytest

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track
from dfm_agent.rules.base import registry


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _geo(tracks, pads=None, w=60.0, h=40.0) -> Geometry:
    return Geometry(
        board=Board(width=w, height=h),
        tracks=tracks,
        pads=pads or [],
    )


def _run(geo, cfg):
    return registry.get("clearance_track").check(geo, cfg)


class TestTrackToTrack:
    def test_parallel_too_close(self, cfg):
        """两条平行线，边到边 0.02 < 0.10，应报。"""
        geo = _geo([
            Track("A", "SIG", 0.10, [Point(10, 10), Point(30, 10)]),
            Track("B", "GND", 0.10, [Point(10, 10.12), Point(30, 10.12)]),
        ])
        hits = _run(geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured == pytest.approx(0.02, abs=1e-6)

    def test_parallel_far_enough(self, cfg):
        geo = _geo([
            Track("A", "SIG", 0.10, [Point(10, 10), Point(30, 10)]),
            Track("B", "GND", 0.10, [Point(10, 12), Point(30, 12)]),
        ])
        assert _run(geo, cfg) == []

    def test_same_net_exempt(self, cfg):
        """同网走线贴在一起是设计意图，不判违例。"""
        geo = _geo([
            Track("A", "GND", 0.10, [Point(10, 10), Point(30, 10)]),
            Track("B", "GND", 0.10, [Point(10, 10.05), Point(30, 10.05)]),
        ])
        assert _run(geo, cfg) == []

    def test_crossing_detected(self, cfg):
        """十字交叉必须报（间距为 0 / 负）。"""
        geo = _geo([
            Track("V", "SIG", 0.10, [Point(20, 5), Point(20, 25)]),
            Track("H", "GND", 0.10, [Point(10, 15), Point(30, 15)]),
        ])
        hits = _run(geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured < 0

    def test_different_layer_exempt(self, cfg):
        geo = _geo([
            Track("A", "SIG", 0.10, [Point(10, 10), Point(30, 10)], layer="top"),
            Track("B", "GND", 0.10, [Point(10, 10.02), Point(30, 10.02)], layer="bottom"),
        ])
        assert _run(geo, cfg) == []


class TestTrackToPad:
    def test_track_through_pad(self, cfg):
        """走线穿过异网焊盘，必须报。"""
        geo = _geo(
            [Track("T", "SIG", 0.10, [Point(10, 20), Point(30, 20)])],
            pads=[Pad("P", "GND", 20.0, 20.0, 1.0, 1.0)],
        )
        hits = _run(geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured < 0

    def test_track_near_pad(self, cfg):
        """走线到异网焊盘 0.03 < 0.10，应报。"""
        geo = _geo(
            [Track("T", "SIG", 0.10, [Point(10, 20), Point(30, 20)])],
            # 焊盘中心 y=21，半高 0.5 → 下边缘 20.5；走线上边缘 20.05；间距 0.45
            # 改小：焊盘中心 y=20.6，下边缘 20.1，间距 0.05
            pads=[Pad("P", "GND", 20.0, 20.6, 1.0, 1.0)],
        )
        hits = _run(geo, cfg)
        assert len(hits) == 1
        assert hits[0].measured == pytest.approx(0.05, abs=1e-6)

    def test_same_net_pad_exempt(self, cfg):
        geo = _geo(
            [Track("T", "SIG", 0.10, [Point(10, 20), Point(30, 20)])],
            pads=[Pad("P", "SIG", 20.0, 20.0, 1.0, 1.0)],
        )
        assert _run(geo, cfg) == []


class TestWidenTraceSafetyNet:
    """核心场景：加宽走线的修复必须能被复扫抓住。"""

    def test_widening_into_neighbor_is_caught(self, cfg):
        """0.08 线宽的线加宽到 0.10 后贴上邻线，复扫必须报。"""
        # 加宽前：两线间距 0.04，已违反；加宽后 0.02，更差
        before = _geo([
            Track("A", "SIG", 0.08, [Point(10, 10), Point(30, 10)]),
            Track("B", "GND", 0.08, [Point(10, 10.12), Point(30, 10.12)]),
        ])
        after = _geo([
            Track("A", "SIG", 0.10, [Point(10, 10), Point(30, 10)]),
            Track("B", "GND", 0.10, [Point(10, 10.12), Point(30, 10.12)]),
        ])
        hb = _run(before, cfg)
        ha = _run(after, cfg)
        assert len(hb) == 1 and len(ha) == 1
        # 加宽后间距更小 → 必须仍然报，且更严重
        assert ha[0].measured < hb[0].measured
