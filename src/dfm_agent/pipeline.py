"""修复 -> 复验流水线：before / after 对比与逐条事务回归拦截。

这是“修复闭环”的核心：
  1. 先扫一遍，拿到违例和修复方案；
  2. 在几何副本上**逐条事务式**试应用可自动执行的修复；
     每次试应用后立刻全量复扫，一旦引入任何新增违例（例如放大过孔撞到邻近异网过孔）
     或导致 fatal 数上升，立即回滚该条修复并转人工（绝不把坏板修出短路还盖通过章）；
  3. 输出最终 before / after 对比与零回归确认。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable

from .fixer import apply_fixes
from .models import Fix, FixAction, Geometry, ScanResult, Violation
from .scanner import scan


def _key(v: Violation) -> tuple[str, tuple[str, ...]]:
    return (v.rule_id, tuple(sorted(v.objects)))


@dataclass
class FixRun:
    before: ScanResult
    after: ScanResult
    applied: list[Fix] = field(default_factory=list)
    skipped: list[Fix] = field(default_factory=list)

    @property
    def resolved(self) -> list[Violation]:
        after_keys = {_key(v) for v in self.after.violations}
        return [v for v in self.before.violations if _key(v) not in after_keys]

    @property
    def remaining(self) -> list[Violation]:
        return list(self.after.violations)

    @property
    def regressions(self) -> list[Violation]:
        before_keys = {_key(v) for v in self.before.violations}
        return [v for v in self.after.violations if _key(v) not in before_keys]

    @property
    def improved(self) -> bool:
        return len(self.after.violations) < len(self.before.violations)

    @property
    def clean(self) -> bool:
        return self.after.fatal_count == 0

    def summary(self) -> dict[str, Any]:
        return {
            "before": {
                "total": len(self.before.violations),
                **self.before.by_severity(),
            },
            "after": {
                "total": len(self.after.violations),
                **self.after.by_severity(),
            },
            "applied": len(self.applied),
            "skipped": len(self.skipped),
            "resolved": len(self.resolved),
            "remaining": len(self.remaining),
            "regressions": len(self.regressions),
            "improved": self.improved,
            "clean": self.clean,
        }


def _worsened_violations(
    before_vs: list[Violation],
    after_vs: list[Violation],
) -> list[str]:
    """检测同 key 已有违例在应用修复后是否发生数值恶化（例如间距从 0.03mm 进一步缩小到 0.01mm）。"""
    b_map = {_key(v): v for v in before_vs}
    worsened: list[str] = []
    for av in after_vs:
        k = _key(av)
        bv = b_map.get(k)
        if bv is None or bv.measured is None or av.measured is None:
            continue
        if av.rule_id == "paste_aperture":
            # 钢网开窗比以偏离 [0.90, 1.10] 的距离判定是否恶化
            def _dev(val: float) -> float:
                return max(0.0, 0.90 - val, val - 1.10)
            if _dev(av.measured) > _dev(bv.measured) + 1e-6:
                worsened.append(f"{av.rule_id}({bv.measured:.3f}->{av.measured:.3f})")
        else:
            # 间距/环宽/阻焊桥/线宽/板边距均为「越大越安全」，measured 变小即恶化
            if av.measured < bv.measured - 1e-6:
                worsened.append(f"{av.rule_id}({bv.measured:.3f}->{av.measured:.3f})")
    return worsened


def run_with_fixes(
    geo: Geometry,
    cfg: dict[str, Any] | None = None,
    only: Iterable[str] | None = None,
    skip: Iterable[str] | None = None,
) -> FixRun:
    before = scan(geo, cfg=cfg, only=only, skip=skip, with_fixes=True)
    cur_geo = geo
    cur_scan = before
    cur_keys = {_key(v) for v in before.violations}

    applied: list[Fix] = []
    skipped: list[Fix] = []

    for f in before.fixes:
        if f.action == FixAction.MANUAL:
            skipped.append(f)
            continue

        cand_geo, step_applied, step_skipped = apply_fixes(cur_geo, [f])
        if not step_applied:
            skipped.extend(step_skipped)
            continue

        cand_scan = scan(cand_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)
        cand_keys = {_key(v) for v in cand_scan.violations}
        new_keys = cand_keys - cur_keys

        worsened = _worsened_violations(cur_scan.violations, cand_scan.violations)

        # 事务回滚门禁：引入任何新增违例、导致已有违例恶化、或 fatal 数上升，立即回滚该条修复并转人工
        if new_keys or worsened or cand_scan.fatal_count > cur_scan.fatal_count:
            reasons: list[str] = []
            if new_keys:
                reasons.append("新增违例(" + ", ".join(sorted({rid for rid, _ in new_keys})) + ")")
            if worsened:
                reasons.append("已有违例恶化(" + ", ".join(worsened) + ")")
            if cand_scan.fatal_count > cur_scan.fatal_count and not new_keys:
                reasons.append("fatal数上升")
            rolled_back = replace(
                f,
                action=FixAction.MANUAL,
                confidence=0.0,
                expect=f"已拦截回滚：应用后导致{'、'.join(reasons)}，请人工复核",
            )
            skipped.append(rolled_back)
            continue

        cur_geo = cand_geo
        cur_scan = cand_scan
        cur_keys = cand_keys
        applied.extend(step_applied)

    return FixRun(before=before, after=cur_scan, applied=applied, skipped=skipped)
