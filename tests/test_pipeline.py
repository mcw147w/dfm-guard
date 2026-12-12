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
        assert len(run.before.violations) == 4
        assert len(run.after.violations) == 0
        assert len(run.applied) == 3
        assert len(run.skipped) == 0  # 重复修复已由前序动作覆盖，不产生人工动作
        assert len(run.resolved) == 4
        assert run.regressions == []
        assert run.clean
        assert run.improved


class TestCase2FixLoop:
    def test_partial_auto_fix(self):
        run = _run("case2_mask")
        assert len(run.before.violations) == 4
        assert len(run.applied) == 2
        assert len(run.skipped) == 1  # paste aperture -> manual（重复修复不再计入）
        assert len(run.after.violations) == 1
        assert run.after.fatal_count == 0
        assert len(run.resolved) == 3
        assert run.regressions == []


class TestCase3FixLoop:
    def test_noop(self):
        run = _run("case3_baseline")
        assert run.before.violations == []
        assert run.after.violations == []
        assert run.applied == []
        assert run.skipped == []
        assert run.clean
