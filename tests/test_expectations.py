"""校验每个案例的 expect.json 与实际扫描/修复结果一致。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
CASE_NAMES = ["case1_clearance", "case2_mask", "case3_baseline"]


@pytest.fixture(scope="module")
def cfg():
    return load_config()


@pytest.mark.parametrize("case", CASE_NAMES)
def test_expect_scan(case, cfg):
    expect = json.loads((CASES / case / "expect.json").read_text(encoding="utf-8"))
    geo = from_json_file(CASES / case / "extracted.json")
    result = scan(geo, cfg=cfg)
    s = result.by_severity()
    assert len(result.violations) == expect["expected_total"], case
    assert s["fatal"] == expect["expected_fatal"], case
    assert s["cost"] == expect["expected_cost"], case
    assert s["delay"] == expect["expected_delay"], case
    assert set(result.by_rule()) == set(expect["expected_rules"]), case


@pytest.mark.parametrize("case", CASE_NAMES)
def test_expect_after_apply(case, cfg):
    expect = json.loads((CASES / case / "expect.json").read_text(encoding="utf-8"))
    geo = from_json_file(CASES / case / "extracted.json")
    run = run_with_fixes(geo, cfg=cfg)
    after = expect["expected_after_apply"]
    assert len(run.after.violations) == after["total"], case
    assert run.after.fatal_count == after["fatal"], case
    assert len(run.applied) == after["applied"], case
    assert len(run.skipped) == after["skipped"], case
    assert len(run.regressions) == after["regressions"], case
