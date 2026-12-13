"""修复 -> 复验流水线测试。"""

from __future__ import annotations

from pathlib import Path

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.pipeline import run_with_fixes

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"


def _run(case: str):
    geo = from_json_file(CASES / case / "extracted.json")
    return run_with_fixes(geo, cfg=load_config())


class TestCase1FixLoop:
    def test_before_after(self):
        run = _run("case1_clearance")
        assert len(run.before.violations) == 3
        assert len(run.after.violations) == 0
        assert len(run.applied) == 3
        assert len(run.skipped) == 0
        assert len(run.resolved) == 3
        assert run.regressions == []
        assert run.clean
        assert run.improved


class TestCase2FixLoop:
    def test_partial_auto_fix(self):
        run = _run("case2_mask")
        assert len(run.before.violations) == 3
        assert len(run.applied) == 2
        assert len(run.skipped) == 1  # paste aperture -> manual
        assert len(run.after.violations) == 1
        assert run.after.fatal_count == 0
        assert len(run.resolved) == 2
        assert run.regressions == []


class TestCase3FixLoop:
    def test_noop(self):
        run = _run("case3_baseline")
        assert run.before.violations == []
        assert run.after.violations == []
        assert run.applied == []
        assert run.skipped == []
        assert run.clean


class TestConnectivityPadPartitions:
    def test_pad_partition_detects_2_to_2_split(self):
        """分量数维持 2→2 但原有连通焊盘对被拆开、另一对合并时，必须判为断网。"""
        from dfm_agent.connectivity import _pad_partitions, find_broken_nets, net_components
        from dfm_agent.models import Board, Geometry, Pad, Point, Track

        # 修复前：{P1, P2} 由走线 T1 连通，{P3} 孤立 -> 共 2 个分量
        before = Geometry(
            board=Board(width=30.0, height=30.0),
            pads=[
                Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P2", "VCC", x=10.0, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P3", "VCC", x=12.0, y=5.0, w=1.0, h=1.0, layer="top"),
            ],
            tracks=[
                Track("T1", "VCC", width=0.3, pts=[Point(5.0, 5.0), Point(10.0, 5.0)], layer="top"),
            ],
        )
        # 修复后：P2 被移走与 T1 断开，却贴到了 P3 -> {P1+T1} 与 {P2+P3} 仍是 2 个分量，但 {P1, P2} 已断！
        after = Geometry(
            board=Board(width=30.0, height=30.0),
            pads=[
                Pad("P1", "VCC", x=5.0, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P2", "VCC", x=11.5, y=5.0, w=1.0, h=1.0, layer="top"),
                Pad("P3", "VCC", x=12.0, y=5.0, w=1.0, h=1.0, layer="top"),
            ],
            tracks=[
                Track("T1", "VCC", width=0.3, pts=[Point(5.0, 5.0), Point(10.0, 5.0)], layer="top"),
            ],
        )
        assert net_components(before, ["VCC"])["VCC"] == 2
        assert net_components(after, ["VCC"])["VCC"] == 2
        assert {"P1", "P2"} in _pad_partitions(before, "VCC")
        assert find_broken_nets(before, after, ["VCC"]) == ["VCC"]
