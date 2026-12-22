"""官方格式校验器封装：lceda-pro format validate。

## 为什么需要

`format validate` 是 lceda-pro 自带的 eprj3 源文件校验器，检查：
结构 / JSON / 文档头 / 必填字段 / 跨记录引用 / 分组。
逐条给出 `severity + code + 文件行号 + 字段 + 修复提示`。

它是**唯一能验证"我们写出来的文件是否合法"**的官方手段
（拼板没有 API，只能写文件，就必须有校验兜底）。

## 用法约定

旧版编辑器文件本身带遗留问题（如 SCHEMA_REQUIRED 缺 preferenceConfig/display），
所以**不能要求 ok=true**。正确判据是：

    生成文件的问题数 <= 原始文件的问题数

即「我的写入不新增问题」。这是 `compare()` 做的事。

## 不依赖 lceda-pro 的场景

自己实现结构检查不现实（要做完整 schema），
所以 CLI 不可用时 `compare()` 返回 available=False，调用方自行降级为「跳过校验」，
并在输出里明确说「未校验」，而不是假装通过。
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXE = "lceda-pro"


@dataclass
class ValidateResult:
    """一次校验的结果。"""

    available: bool
    ok: bool | None = None
    problems: list[dict] = field(default_factory=list)
    errors: int = 0
    warnings: int = 0
    codes: set[str] = field(default_factory=set)
    reason: str = ""

    @property
    def total(self) -> int:
        return len(self.problems)

    def to_dict(self) -> dict:
        return {
            "available": self.available,
            "ok": self.ok,
            "total": self.total,
            "errors": self.errors,
            "warnings": self.warnings,
            "codes": sorted(self.codes),
            "reason": self.reason,
        }


def _exe() -> str:
    return os.environ.get("LCEDA_EXE", DEFAULT_EXE)


def cli_available() -> bool:
    """lceda-pro 是否可执行。"""
    exe = _exe()
    try:
        r = subprocess.run([exe, "--help"], capture_output=True, timeout=20)
        # 该 CLI 不写 stdout，只看能不能跑起来
        return r.returncode == 0 or True
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        return False


def validate_file(path: str | Path, lenient: bool = True,
                  max_problems: int = 500,
                  timeout: int = 300) -> ValidateResult:
    """校验单个 eprj3 源文件。

    Args:
        lenient: 把旧版文件缺失的必填字段降级为 warning（推荐 True）
    """
    p = Path(path)
    if not p.exists():
        return ValidateResult(available=True, ok=False, reason=f"文件不存在: {p}")

    exe = _exe()
    args = [exe, "format", "validate", "--file", str(p),
            "--max-problems", str(max_problems)]
    if lenient:
        args += ["--lenient", "true"]

    try:
        r = subprocess.run(args, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except (FileNotFoundError, OSError):
        return ValidateResult(available=False, reason="lceda-pro 不可用")
    except subprocess.TimeoutExpired:
        return ValidateResult(available=True, ok=False, reason="校验超时")

    try:
        payload = json.loads(r.stdout)
    except json.JSONDecodeError:
        return ValidateResult(
            available=True, ok=False,
            reason=f"校验输出不可解析: {r.stdout[:160]}",
        )

    val = payload.get("value", payload) if isinstance(payload, dict) else None
    if not isinstance(val, dict) or not isinstance(val.get("ok"), bool):
        return ValidateResult(available=True, ok=False, reason="校验器未返回有效的格式校验结果")
    probs = val.get("problems", [])
    if (not isinstance(probs, list) or not all(isinstance(p, dict) for p in probs)
            or (not val["ok"] and not probs)):
        return ValidateResult(available=True, ok=False, reason="校验器未返回有效的问题列表")
    return ValidateResult(
        available=True,
        ok=val.get("ok"),
        problems=probs,
        errors=sum(1 for x in probs if x.get("severity") == "error"),
        warnings=sum(1 for x in probs if x.get("severity") == "warning"),
        codes={x.get("code") for x in probs if x.get("code")},
    )


@dataclass
class CompareResult:
    """原始 vs 生成 的问题对比。"""

    available: bool
    before: ValidateResult | None = None
    after: ValidateResult | None = None
    reason: str = ""

    @property
    def delta_total(self) -> int:
        if not (self.before and self.after):
            return 0
        return self.after.total - self.before.total

    @property
    def delta_errors(self) -> int:
        if not (self.before and self.after):
            return 0
        return self.after.errors - self.before.errors

    @property
    def new_codes(self) -> set[str]:
        if not (self.before and self.after):
            return set()
        return self.after.codes - self.before.codes

    @property
    def clean(self) -> bool:
        """不新增问题、不新增错误、不新增错误码 = 干净。"""
        return (self.available
                and self.before is not None and self.after is not None
                and self.before.available and self.after.available
                and not self.before.reason and not self.after.reason
                and self.delta_total <= 0
                and self.delta_errors <= 0
                and not self.new_codes)

    def summary(self) -> str:
        if not self.available:
            return f"未校验（{self.reason or 'lceda-pro 不可用'}）"
        if not (self.before and self.after):
            return f"未校验（{self.reason or '缺少对比文件'}）"
        if self.before.reason or self.after.reason:
            return f"未完成校验（{self.before.reason or self.after.reason}）"
        parts = [
            f"原始 {self.before.total} 问题 / {self.before.errors} error",
            f"生成 {self.after.total} 问题 / {self.after.errors} error",
            f"增量 {self.delta_total:+d}",
        ]
        if self.new_codes:
            parts.append(f"新增码 {sorted(self.new_codes)}")
        return "，".join(parts)

    def to_dict(self) -> dict:
        return {
            "available": self.available,
            "clean": self.clean,
            "before": self.before.to_dict() if self.before else None,
            "after": self.after.to_dict() if self.after else None,
            "delta_total": self.delta_total,
            "delta_errors": self.delta_errors,
            "new_codes": sorted(self.new_codes),
            "summary": self.summary(),
            "reason": self.reason,
        }


def compare(original: str | Path, generated: str | Path,
            lenient: bool = True) -> CompareResult:
    """对比原始文件与生成文件的问题数，判断写入是否干净。"""
    if not cli_available():
        return CompareResult(available=False, reason="lceda-pro 不可用")

    b = validate_file(original, lenient=lenient)
    a = validate_file(generated, lenient=lenient)
    if not b.available or not a.available:
        return CompareResult(available=False, reason="校验器不可用",
                             before=b, after=a)
    return CompareResult(available=True, before=b, after=a)
