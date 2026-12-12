"""嘉立创多工艺预设 Profile（jlc_default / jlc_4layer / jlc_black_mask / jlc_2oz）测试。"""

from __future__ import annotations

import pytest

from dfm_agent.config import ConfigError, available_profiles, load_config
from dfm_agent.models import Board, Geometry, Pad, Point, Track
from dfm_agent.scanner import scan


class TestJlcProfiles:
    def test_all_builtin_profiles_valid(self):
        profs = available_profiles()
        assert {"jlc_default", "jlc_4layer", "jlc_black_mask", "jlc_2oz"} <= set(profs)
        for name in profs:
            cfg = load_config(profile=name)
            assert cfg["manufacturer"] == "JLC"

    def test_black_mask_catches_narrow_bridge_that_green_mask_passes(self):
        """0.11mm 阻焊桥：绿油（0.10mm 下限）通过，黑/白油墨（0.13mm 下限）精准拦截。"""
        # 两焊盘中心距 1.21mm，宽 1.0mm -> 焊盘间距 0.21mm；减 2*0.05 阻焊补偿 = 0.11mm 阻焊桥
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            pads=[
                Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0),
                Pad("P2", "GND", x=6.21, y=5.0, w=1.0, h=1.0),
            ],
        )
        r_green = scan(geo, cfg=load_config(profile="jlc_default"), only=["soldermask_bridge"])
        r_black = scan(geo, cfg=load_config(profile="jlc_black_mask"), only=["soldermask_bridge"])
        assert len(r_green.violations) == 0
        assert len(r_black.violations) == 1
        assert r_black.violations[0].measured == pytest.approx(0.11, abs=1e-4)

    def test_4layer_allows_009mm_trace_while_2layer_flags_it(self):
        """0.095mm 走线：单双面（0.10mm 下限）报加价，4 层板（0.09mm 下限）放行。"""
        geo = Geometry(
            board=Board(width=20.0, height=20.0),
            tracks=[Track("T1", "SIG", width=0.095, pts=[Point(2, 5), Point(10, 5)])],
        )
        r2 = scan(geo, cfg=load_config(profile="jlc_default"), only=["trace_width"])
        r4 = scan(geo, cfg=load_config(profile="jlc_4layer"), only=["trace_width"])
        assert len(r2.violations) == 1
        assert len(r4.violations) == 0

    def test_unknown_profile_raises(self):
        with pytest.raises(ConfigError, match="未知工艺预设"):
            load_config(profile="nonexistent_fab")
