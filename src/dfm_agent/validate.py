"""官方格式校验。本地采用保守的返回契约，进程可启动不代表校验通过。

单文件 status 描述格式结论。compare 的 clean 只描述可比问题的增量，
要求校验的写回入口必须检查 passed（生成文件本身通过且无新增问题）。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXE = "lceda-pro"
_SEVERITIES = ("error", "warning", "info")
_LABELS = {
    "unavailable": "未校验（校验器不可用）",
    "execution_failed": "未完成校验（执行失败）",
    "passed": "校验通过",
    "failed": "校验未通过",
}


@dataclass
class ValidateResult:
    available: bool
    ok: bool | None = None
    problems: list[dict] = field(default_factory=list)
    errors: int = 0
    warnings: int = 0
    codes: set[str] = field(default_factory=set)
    reason: str = ""
    info: int = 0

    @property
    def status(self) -> str:
        if not self.available:
            return "unavailable"
        if self.reason or type(self.ok) is not bool:
            return "execution_failed"
        return "passed" if self.ok and not self.errors else "failed"

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    @property
    def completed(self) -> bool:
        return self.status in ("passed", "failed")

    @property
    def total(self) -> int:
        return len(self.problems)

    def summary(self) -> str:
        detail = (f"错误 {self.errors}，警告 {self.warnings}，信息 {self.info}" if self.completed
                  else self.reason or "缺少有效结果")
        return f"{_LABELS[self.status]}，{detail}"

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "available": self.available,
            "ok": self.passed if self.completed else None,
            "total": self.total if self.completed else None,
            "errors": self.errors if self.completed else None,
            "warnings": self.warnings if self.completed else None,
            "info": self.info if self.completed else None,
            "byCode": dict(Counter(p["code"] for p in self.problems)) if self.completed else None,
            "codes": sorted(self.codes) if self.completed else None,
            "reason": self.reason,
            "summary": self.summary(),
        }


def _exe(exe: str | None = None) -> str:
    return exe or os.environ.get("LCEDA_EXE") or DEFAULT_EXE


def cli_available(exe: str | None = None) -> bool:
    """只做路径发现，供可选测试使用。正式校验直接执行，不预跑 --help。"""
    name = _exe(exe)
    return shutil.which(name) is not None or Path(name).is_file()


def _unique_keys(items: list[tuple]) -> dict:
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("校验输出含重复键")
    return obj


def _check_summary(summary: object, levels: Counter, by_code: Counter) -> None:
    """4.1.128 的 summary 统计全部问题，即使 problems 已被上限截断。"""
    if (not isinstance(summary, dict) or set(summary) != {*_SEVERITIES, "byCode"}
            or any(type(summary[k]) is not int or summary[k] < 0 for k in _SEVERITIES)):
        raise ValueError("无效的校验分级摘要")
    reported = sum(summary[k] for k in _SEVERITIES)
    returned = sum(levels.values())
    if reported > returned:
        raise ValueError(f"问题列表已截断或不完整：返回 {returned} 条，摘要共 {reported} 条")
    if any(summary[k] != levels[k] for k in _SEVERITIES):
        raise ValueError("summary 分级计数与问题列表不符")
    codes = summary["byCode"]
    if (not isinstance(codes, dict) or any(type(n) is not int or n <= 0 for n in codes.values())
            or codes != dict(by_code)):
        raise ValueError("summary.byCode 与问题列表不符")


def _parse(stdout: str, limit: int) -> ValidateResult:
    data = json.loads(stdout, object_pairs_hook=_unique_keys,
                      parse_constant=_invalid_constant)
    if not isinstance(data, dict):
        raise ValueError("缺少校验对象")
    val = data.get("value", data)
    if not isinstance(val, dict) or type(val.get("ok")) is not bool:
        raise ValueError("缺少布尔型 ok")
    if val is not data and data.get("ok", True) is not True:
        raise ValueError("外层调用失败")
    if val is not data and "problems" in data:
        raise ValueError("校验输出包含两组问题列表")
    objects = (val,) if data is val else (data, val)
    for obj in objects:
        if (obj.get("error") not in (None, False, "") or obj.get("success", True) is not True
                or str(obj.get("status", "")).lower() in ("error", "failed", "unavailable", "execution_failed")
                or obj.get("failed", False) is not False):
            raise ValueError("校验器报告调用错误")
        if any(obj.get(k, False) is not False for k in ("truncated", "hasMore", "isTruncated",
                                                       "problemsTruncated")):
            raise ValueError("问题列表已截断")

    problems = val.get("problems")
    if not isinstance(problems, list) or (not val["ok"] and not problems):
        raise ValueError("缺少有效问题列表")
    for p in problems:
        if (not isinstance(p, dict) or p.get("severity") not in _SEVERITIES
                or not isinstance(p.get("code"), str) or not p["code"].strip()):
            raise ValueError("问题缺少有效的 severity 或 code")
    levels = Counter(p["severity"] for p in problems)
    by_code = Counter(p["code"] for p in problems)
    if "summary" in val:
        _check_summary(val["summary"], levels, by_code)
    if len(problems) >= limit:
        raise ValueError("达到问题上限，无法确认列表完整")
    errors, warnings, info = (levels[k] for k in _SEVERITIES)
    for key, expected in (("errors", errors), ("warnings", warnings), ("info", info),
                          ("infoCount", info),
                          ("totalProblems", len(problems)), ("problemCount", len(problems)),
                          ("total", len(problems)), ("errorCount", errors), ("warningCount", warnings)):
        for obj in objects:
            if key in obj and (type(obj[key]) is not int or obj[key] != expected):
                raise ValueError(f"{key} 与问题列表不符")
    if val["ok"] and errors:
        raise ValueError("ok 与错误列表矛盾")
    return ValidateResult(True, val["ok"], problems, errors, warnings, set(by_code), info=info)


def _invalid_constant(value: str):
    raise ValueError("非法 JSON 数值")


def validate_file(path: str | Path, lenient: bool = True, max_problems: int = 500,
                  timeout: int = 300, *, exe: str | None = None) -> ValidateResult:
    """只接受退出码 0、内容完整且自洽的 JSON。未知契约保守拒绝。"""
    try:
        p = Path(path)
        if not p.is_file():
            return ValidateResult(True, reason=f"文件不存在或非普通文件: {p}")
        if type(max_problems) is not int or max_problems <= 0:
            return ValidateResult(True, reason="无效的问题上限")
        args = [_exe(exe), "format", "validate", "--file", str(p),
                "--max-problems", str(max_problems)]
        if lenient:
            args += ["--lenient", "true"]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
    except FileNotFoundError:
        return ValidateResult(False, reason="未找到官方校验器")
    except subprocess.TimeoutExpired:
        return ValidateResult(True, reason="校验超时")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError, OverflowError) as exc:
        return ValidateResult(True, reason=f"调用校验器失败: {type(exc).__name__}")
    if r.returncode != 0:
        return ValidateResult(True, reason=f"校验器退出码 {r.returncode}")
    try:
        return _parse(r.stdout, max_problems)
    except (json.JSONDecodeError, UnicodeError, TypeError, RecursionError):
        return ValidateResult(True, reason="校验输出不可解析")
    except ValueError as exc:
        return ValidateResult(True, reason=f"校验输出无效: {exc}")


def _instances(result: ValidateResult) -> Counter:
    # 保留同码问题的次数、级别和位置标识。忽略副本路径和随写回移动的行号。
    keys = ("field", "recordId", "id", "documentId", "ref")
    return Counter((p["severity"], p["code"],
                    json.dumps({k: p[k] for k in keys if k in p}, sort_keys=True))
                   for p in result.problems)


@dataclass
class CompareResult:
    available: bool
    before: ValidateResult | None = None
    after: ValidateResult | None = None
    reason: str = ""

    @property
    def completed(self) -> bool:
        return bool(self.available and not self.reason and self.before and self.after
                    and self.before.completed and self.after.completed)

    @property
    def delta_total(self) -> int | None:
        return self.after.total - self.before.total if self.completed else None

    @property
    def delta_errors(self) -> int | None:
        return self.after.errors - self.before.errors if self.completed else None

    @property
    def new_codes(self) -> set[str]:
        return self.after.codes - self.before.codes if self.completed else set()

    @property
    def clean(self) -> bool:
        """只比较增量，不能据此声称生成文件已通过官方校验。"""
        return (self.completed and not (self.before.passed and not self.after.passed)
                and self.delta_total <= 0 and self.delta_errors <= 0 and not self.new_codes
                and not (_instances(self.after) - _instances(self.before)))

    @property
    def status(self) -> str:
        if not self.available or any(r and not r.available for r in (self.before, self.after)):
            return "unavailable"
        if not self.completed:
            return "execution_failed"
        return "passed" if self.after.passed and self.clean else "failed"

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def summary(self) -> str:
        label = _LABELS[self.status]
        if not self.completed:
            reason = self.reason or next((r.reason for r in (self.before, self.after)
                                          if r and r.reason), "缺少有效对比结果")
            return f"{label}，{reason}"
        parts = [label, f"原始 {self.before.total} 问题 / {self.before.errors} error",
                 f"生成 {self.after.total} 问题 / {self.after.errors} error",
                 f"增量 {self.delta_total:+d}", "无新增" if self.clean else "增量条件未满足"]
        if not self.after.passed:
            parts.append("生成文件本身未通过")
        if self.new_codes:
            parts.append(f"新增码 {sorted(self.new_codes)}")
        return "，".join(parts)

    def to_dict(self) -> dict:
        counts = None
        if self.completed:
            # 供 CI 按 clean 的同一分组复算。仅输出次数，不暴露字段、图元 ID 或路径。
            before, after = _instances(self.before), _instances(self.after)
            counts = [{"severity": key[0], "code": key[1], "before": before[key], "after": after[key]}
                      for key in sorted(before.keys() | after.keys())]
        return {
            "status": self.status,
            "available": self.available,
            "ok": self.passed if self.completed else None,
            "clean": self.clean,
            "instance_counts": counts,
            "before": self.before.to_dict() if self.before else None,
            "after": self.after.to_dict() if self.after else None,
            "delta_total": self.delta_total,
            "delta_errors": self.delta_errors,
            "new_codes": sorted(self.new_codes) if self.completed else None,
            "summary": self.summary(),
            "reason": self.reason,
        }


def compare(original: str | Path | None, generated: str | Path | None,
            lenient: bool = True, *, exe: str | None = None) -> CompareResult:
    """保留已取得的结果。基线执行失败时不再启动第二次校验。"""
    if not original or not generated:
        return CompareResult(True, reason="缺少明确的原始或生成文件")
    before = validate_file(original, lenient=lenient, exe=exe)
    if not before.completed:
        return CompareResult(before.available, before, reason=f"原始文件: {before.reason}")
    after = validate_file(generated, lenient=lenient, exe=exe)
    reason = "" if after.completed else f"生成文件: {after.reason}"
    return CompareResult(after.available, before, after, reason)
