"""对比原始与生成文件的校验结果：证明我的写入没有引入新错误。

官方 format validate 对旧版编辑器文件会报 SCHEMA_REQUIRED（缺 preferenceConfig/display），
文档说明这是 legacy 格式问题，可用 --lenient 降级为警告。
所以判断标准是：生成文件的错误**不多于**原始文件，且 PANELIZE 相关无新增错误。
"""
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
EXE = os.environ.get("LCEDA_EXE", "lceda-pro")
ROOT = Path(__file__).resolve().parents[1]

ORIG = (ROOT / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
               "/board/rev3-4layer/pcb/PCB1.epcb2")
GEN = ROOT / "out/panel_cli/pcb/PCB1.epcb2"


def validate(path: Path, lenient: bool = False):
    args = [EXE, "format", "validate", "--file", str(path), "--max-problems", "500"]
    if lenient:
        args += ["--lenient", "true"]
    r = subprocess.run(args, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"_raw": r.stdout[:500]}


def summarize(v):
    val = v.get("value") or v
    probs = val.get("problems") or []
    codes = Counter(p.get("code") for p in probs)
    errors = sum(1 for p in probs if p.get("severity") == "error")
    warns = sum(1 for p in probs if p.get("severity") == "warning")
    return {
        "ok": val.get("ok"),
        "total": len(probs),
        "errors": errors,
        "warnings": warns,
        "codes": codes,
        "raw": val,
    }


print("=" * 70)
print("A. 严格模式（默认）")
print("=" * 70)
a = summarize(validate(ORIG))
b = summarize(validate(GEN))
for label, s in (("原始", a), ("生成", b)):
    print(f"  {label}: ok={s['ok']}  问题 {s['total']} "
          f"(error {s['errors']} / warning {s['warnings']})")
    print(f"       错误码: {dict(s['codes'])}")

print()
print("=" * 70)
print("B. lenient 模式（旧版编辑器文件适用）")
print("=" * 70)
a2 = summarize(validate(ORIG, lenient=True))
b2 = summarize(validate(GEN, lenient=True))
for label, s in (("原始", a2), ("生成", b2)):
    print(f"  {label}: ok={s['ok']}  问题 {s['total']} "
          f"(error {s['errors']} / warning {s['warnings']})")
    print(f"       错误码: {dict(s['codes'])}")

print()
print("=" * 70)
print("C. 结论")
print("=" * 70)
delta_err = b2["errors"] - a2["errors"]
delta_all = b2["total"] - a2["total"]
print(f"  lenient 下错误数变化: {a2['errors']} -> {b2['errors']} "
      f"(增量 {delta_err:+d})")
print(f"  问题总数变化:        {a2['total']} -> {b2['total']} "
      f"(增量 {delta_all:+d})")
if delta_err <= 0 and delta_all <= 0:
    print("  ✅ 我的写入没有引入任何新错误/新问题")
elif delta_err <= 0:
    print("  ⚠ 无新增错误，但问题总数增加（可能是 PANELIZE 字段提示）")
    # 找出新增的问题码
    new_codes = b2["codes"] - a2["codes"]
    print(f"     新增错误码: {dict(new_codes)}")
else:
    print("  ❌ 引入了新错误，需要修复")
    new_codes = b2["codes"] - a2["codes"]
    print(f"     新增错误码: {dict(new_codes)}")