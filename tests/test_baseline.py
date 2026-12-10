"""基线快照与回归告警的测试。

重点验证三件事：
  1. 同输入两次快照必须完全一致（否则基线没法用）
  2. 改坏能识别成「退化」，改好能识别成「改善」
  3. 回归时退出码为 1（CI 门禁）
"""

from __future__ import annotations

import pytest

from dfm_agent.baseline import (
    BASELINE_VERSION,
    compare,
    load_baseline,
    make_snapshot,
    save_baseline,
)
from dfm_agent.config import load_config
from dfm_agent.models import Point, ScanResult, Severity, Violation


def _result(vs: list[Violation]) -> ScanResult:
    return ScanResult(geometry_stats={"pads": 10}, violations=vs)


def _v(rule: str, obj: str, measured: float, x: float, y: float,
       severity=Severity.MORTAL) -> Violation:
    return Violation(
        rule_id=rule, severity=severity, message="t",
        objects=[obj], location=Point(x, y),
        measured=measured, limit=0.10, basis="b", fix_hint="h",
    )


class TestSnapshot:
    def test_deterministic(self):
        """同输入两次快照必须字节一致 —— 基线能用的前提。"""
        vs = [_v("clearance_pad_pad", "A", 0.08, 10, 10),
              _v("trace_width", "T", 0.06, 20, 20, Severity.COST)]
        s1 = make_snapshot(_result(vs), source="x")
        s2 = make_snapshot(_result(vs), source="x")
        # created_at 会不同，比较 items 部分
        assert s1["items"] == s2["items"]

    def test_items_sorted_stably(self):
        """输入顺序不同，快照内容应一致（排序稳定）。"""
        a = [_v("trace_width", "T1", 0.06, 5, 5, Severity.COST),
             _v("clearance_pad_pad", "P1", 0.08, 10, 10)]
        b = list(reversed(a))
        assert make_snapshot(_result(a))["items"] == make_snapshot(_result(b))["items"]

    def test_version_recorded(self):
        s = make_snapshot(_result([]))
        assert s["version"] == BASELINE_VERSION


class TestCompare:
    def test_self_compare_no_change(self):
        vs = [_v("clearance_pad_pad", "A", 0.08, 10, 10)]
        r = _result(vs)
        d = compare(make_snapshot(r), r)
        assert d.worse == 0 and d.better == 0
        assert d.unchanged == 1
        assert d.exit_code() == 0

    def test_regression_detected(self):
        """同一对象 measured 变小 = 改坏了。"""
        base = make_snapshot(_result([_v("clearance_pad_pad", "A", 0.09, 10, 10)]))
        now = _result([_v("clearance_pad_pad", "A", 0.05, 10, 10)])
        d = compare(base, now)
        assert len(d.regressed) == 1
        assert d.fixed == []
        assert d.exit_code() == 1

    def test_improvement_detected(self):
        """同一对象 measured 变大 = 改好了。"""
        base = make_snapshot(_result([_v("clearance_pad_pad", "A", 0.05, 10, 10)]))
        now = _result([_v("clearance_pad_pad", "A", 0.09, 10, 10)])
        d = compare(base, now)
        assert len(d.fixed) == 1
        assert d.regressed == []
        assert d.exit_code() == 0

    def test_new_violation_detected(self):
        """新出现的违例对象。"""
        base = make_snapshot(_result([_v("clearance_pad_pad", "A", 0.05, 10, 10)]))
        now = _result([
            _v("clearance_pad_pad", "A", 0.05, 10, 10),
            _v("clearance_pad_pad", "B", 0.04, 20, 20),
        ])
        d = compare(base, now)
        assert len(d.added) == 1
        assert d.exit_code() == 1

    def test_removed_violation_detected(self):
        """违例对象消失 = 改善。"""
        base = make_snapshot(_result([
            _v("clearance_pad_pad", "A", 0.05, 10, 10),
            _v("clearance_pad_pad", "B", 0.04, 20, 20),
        ]))
        now = _result([_v("clearance_pad_pad", "A", 0.05, 10, 10)])
        d = compare(base, now)
        assert len(d.removed) == 1
        assert d.better == 1

    def test_severity_worsening_is_regression(self):
        """同一对象严重级从 cost 升到 fatal = 退化。"""
        base = make_snapshot(_result([_v("trace_width", "T", 0.09, 5, 5, Severity.COST)]))
        now = _result([_v("trace_width", "T", 0.09, 5, 5, Severity.MORTAL)])
        d = compare(base, now)
        assert len(d.regressed) == 1

    def test_verdict_text(self):
        base = make_snapshot(_result([_v("clearance_pad_pad", "A", 0.05, 10, 10)]))
        # 纯改善
        d = compare(base, _result([_v("clearance_pad_pad", "A", 0.09, 10, 10)]))
        assert d.verdict() == "纯改善"
        # 纯退化
        d2 = compare(base, _result([_v("clearance_pad_pad", "A", 0.02, 10, 10)]))
        assert d2.verdict() == "纯退化"
        # 无变化
        d3 = compare(base, _result([_v("clearance_pad_pad", "A", 0.05, 10, 10)]))
        assert d3.verdict() == "无变化"

    def test_net_score(self):
        base = make_snapshot(_result([
            _v("clearance_pad_pad", "A", 0.05, 10, 10),
            _v("clearance_pad_pad", "B", 0.05, 20, 20),
        ]))
        now = _result([
            _v("clearance_pad_pad", "A", 0.09, 10, 10),   # 改善
            _v("clearance_pad_pad", "B", 0.02, 20, 20),   # 退化
        ])
        d = compare(base, now)
        assert d.better == 1 and d.worse == 1
        assert d.net == 0


class TestPersistence:
    def test_save_and_load(self, tmp_path):
        p = tmp_path / "b.json"
        snap = make_snapshot(_result([_v("clearance_pad_pad", "A", 0.08, 10, 10)]))
        save_baseline(snap, p)
        assert p.exists()
        loaded = load_baseline(p)
        assert loaded["items"] == snap["items"]

    def test_load_missing_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_baseline(tmp_path / "nope.json")

    def test_version_mismatch_raises(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text('{"version": 999, "items": []}', encoding="utf-8")
        with pytest.raises(ValueError, match="版本不匹配"):
            load_baseline(p)
