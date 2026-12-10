"""终端界面测试：宽度计算、颜色开关、渲染健壮性。"""

from __future__ import annotations

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.scanner import scan
from dfm_agent.terminal_ui import (
    Term,
    bar,
    disp_width,
    pad,
    render_dashboard,
    supports_color,
)


class TestWidth:
    def test_ascii(self):
        assert disp_width("abc") == 3

    def test_chinese_double(self):
        assert disp_width("焊盘") == 4

    def test_mixed(self):
        assert disp_width("焊盘abc") == 7

    def test_empty(self):
        assert disp_width("") == 0


class TestPad:
    def test_pad_right_ascii(self):
        out = pad("ab", 5, "right")
        assert out == "   ab"
        assert disp_width(out) == 5

    def test_pad_left_chinese(self):
        out = pad("焊盘", 10, "left")
        assert disp_width(out) == 10

    def test_pad_truncate(self):
        out = pad("abcdefghij", 5)
        assert disp_width(out) == 5


class TestColor:
    def test_no_color_env(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        monkeypatch.delenv("DFM_FORCE_COLOR", raising=False)
        assert supports_color() is False

    def test_force_color_env(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("DFM_FORCE_COLOR", "1")
        assert supports_color() is True

    def test_term_nocolor_strips_ansi(self):
        t = Term(color=False)
        assert "\033[" not in t.fatal("x")
        assert t.fatal("x") == "x"

    def test_term_color_adds_ansi(self):
        t = Term(color=True)
        assert "\033[" in t.fatal("x")


class TestBar:
    def test_full(self):
        t = Term(color=False)
        b = bar(10, 10, width=10, term=t)
        assert b.count("█") == 10

    def test_zero(self):
        t = Term(color=False)
        b = bar(0, 10, width=10, term=t)
        assert b.count("█") == 0

    def test_half(self):
        t = Term(color=False)
        b = bar(5, 10, width=10, term=t)
        assert b.count("█") == 5


class TestRender:
    def test_render_no_color_clean(self):
        """纯文本模式不应残留 ANSI 码。"""
        cfg = load_config()
        r = scan(from_json_file("cases/case1_clearance/extracted.json"), cfg=cfg)
        out = render_dashboard(r, term=Term(color=False))
        assert "\033[" not in out
        assert "dfm-guard" in out

    def test_render_has_key_sections(self):
        cfg = load_config()
        r = scan(from_json_file("cases/case1_clearance/extracted.json"), cfg=cfg)
        out = render_dashboard(r, term=Term(color=False))
        assert "几何概览" in out
        assert "检查结果" in out

    def test_render_empty_result(self):
        """零违例也要能渲染，不崩。"""
        from dfm_agent.models import Board, Geometry, ScanResult

        r = ScanResult(geometry_stats={"pads": 0, "vias": 0, "tracks": 0, "nets": 0},
                       violations=[], elapsed_ms=1)
        out = render_dashboard(r, term=Term(color=False))
        assert "未发现违例" in out or "全部通过" in out

    def test_render_with_clusters(self):
        from dfm_agent.clustering import cluster
        from dfm_agent.cost import estimate

        cfg = load_config()
        r = scan(from_json_file("cases/case1_clearance/extracted.json"), cfg=cfg)
        cl = cluster(r.violations)
        cost = estimate(40, 30, layers=2, qty=5, fatal_count=r.fatal_count)
        out = render_dashboard(r, clusters=cl, cost=cost, term=Term(color=False))
        assert "告警聚类" in out
        assert "成本影响" in out
