"""修复 -> 复验流水线：before / after 对比。

这是“修复闭环”的核心：
  1. 先扫一遍，拿到违例和修复方案；
  2. 在几何副本上应用可自动执行的修复；
  3. 再扫一遍，比较解决了多少、是否引入新问题。
接 `.eprj3` 时，第 2 步换成官方 API 写回，第 3 步换成官方 DFM + DRC。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .fixer import apply_fixes
from .models import Fix, Geometry, ScanResult, Violation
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


def run_with_fixes(
    geo: Geometry,
    cfg: dict[str, Any] | None = None,
    only: Iterable[str] | None = None,
    skip: Iterable[str] | None = None,
) -> FixRun:
    before = scan(geo, cfg=cfg, only=only, skip=skip, with_fixes=True)
    new_geo, applied, skipped = apply_fixes(geo, before.fixes)
    after = scan(new_geo, cfg=cfg, only=only, skip=skip, with_fixes=False)
    return FixRun(before=before, after=after, applied=applied, skipped=skipped)
