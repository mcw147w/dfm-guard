"""dfm-guard CI 门禁（跨平台）。

一次跑完全部验收项，任何一项失败即返回非零：

  1. 全量单测
  2. 对抗自审（14 项）
  3. 文档-代码一致性审计
  4. 内置案例预期值
  5. 拼板生成 + 官方 format validate（需要 lceda-pro）

用法：
    python scripts/ci.py
    LCEDA_EXE=/path/to/lceda-pro python scripts/ci.py

退出码：0 全通过 / 1 有失败
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

REFERENCE = (ROOT / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
                   / "board/rev3-4layer/prompt-badge-4layer.eprj3")

STEPS: list[tuple[str, list[str]]] = [
    ("[1/5] 全量单测", [PY, "-m", "pytest", "tests/", "-q"]),
    ("[2/5] 对抗自审", [PY, "scripts/self_audit.py"]),
    ("[3/5] 文档-代码一致性", [PY, "scripts/doc_consistency_audit.py"]),
    ("[4/5] 内置案例预期值",
     [PY, "-m", "pytest", "tests/test_expectations.py", "tests/test_cases.py", "-q"]),
]


def _single_result(row: object) -> bool:
    if not isinstance(row, dict) or row.get("available") is not True or row.get("reason") != "":
        return False
    if type(row.get("ok")) is not bool or row.get("status") != ("passed" if row["ok"] else "failed"):
        return False
    if any(type(row.get(k)) is not int or row[k] < 0 for k in ("errors", "warnings", "info", "total")):
        return False
    codes = row.get("codes")
    by_code = row.get("byCode")
    return (row["errors"] + row["warnings"] + row["info"] == row["total"]
            and isinstance(by_code, dict) and all(type(n) is int and n > 0 for n in by_code.values())
            and sum(by_code.values()) == row["total"]
            and (row["errors"] == 0 if row["ok"] else row["total"] > 0)
            and isinstance(codes, list) and bool(codes) == bool(row["total"])
            and all(isinstance(c, str) and c.strip() for c in codes)
            and set(codes) == set(by_code) and len(codes) == len(by_code))


def _no_added_instances(rows: object, before: dict, after: dict) -> bool:
    """分组与 compare.clean 一致。总量下降不能抵消另一组新增的问题。"""
    if (not isinstance(rows, list) or after["warnings"] > before["warnings"]
            or after["info"] > before["info"]):
        return False
    totals = {side: {"error": 0, "warning": 0, "info": 0} for side in ("before", "after")}
    codes = {"before": Counter(), "after": Counter()}
    for row in rows:
        if not isinstance(row, dict) or row.get("severity") not in ("error", "warning", "info"):
            return False
        code, old, new = row.get("code"), row.get("before"), row.get("after")
        if (not isinstance(code, str) or not code.strip() or type(old) is not int
                or type(new) is not int or old <= 0 or not 0 <= new <= old):
            return False
        for side, n in (("before", old), ("after", new)):
            totals[side][row["severity"]] += n
            if n:
                codes[side][code] += n
    for side, result in (("before", before), ("after", after)):
        if (totals[side] != {"error": result["errors"], "warning": result["warnings"], "info": result["info"]}
                or dict(codes[side]) != result["byCode"]):
            return False
    return True


def _panel_passed(stdout: str) -> bool:
    """即使进程退出 0，仍要独立检查回执中可复算的格式结论。"""
    try:
        data = json.loads(stdout)
    except (TypeError, ValueError, RecursionError):
        return False
    if (not isinstance(data, dict) or data.get("ok") is not True
            or not isinstance(data.get("generated"), str) or not data["generated"].strip()
            or data.get("validation_skipped") is not False):
        return False
    check = data.get("generated_validation")
    if (not isinstance(check, dict) or check.get("status") != "passed" or check.get("reason") != ""
            or any(check.get(key) is not True for key in ("ok", "available", "clean"))):
        return False
    before, after = check.get("before"), check.get("after")
    if not _single_result(before) or not _single_result(after) or not after["ok"]:
        return False
    for key in ("errors", "total"):
        delta = check.get("delta_" + key)
        if type(delta) is not int or delta > 0 or delta != after[key] - before[key]:
            return False
    return (check.get("new_codes") == []
            and _no_added_instances(check.get("instance_counts"), before, after))


def run(step: str, cmd: list[str], *, panel: bool = False) -> bool:
    print()
    print("=" * 70)
    print(f"  {step}")
    print("=" * 70)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        if panel:
            r = subprocess.run(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                               text=True, encoding="utf-8", timeout=900)
            print(r.stdout)
        else:
            r = subprocess.run(cmd, cwd=ROOT, env=env)
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        print(f"  -> FAIL（步骤执行失败: {exc}）")
        return False
    ok = r.returncode == 0
    if panel and not _panel_passed(r.stdout):
        print("  缺少完整的生成和官方校验通过回执")
        ok = False
    print(f"  -> {'PASS' if ok else 'FAIL'}")
    return ok


def main() -> int:
    results: list[tuple[str, str]] = []

    for step, cmd in STEPS:
        results.append((step, "PASS" if run(step, cmd) else "FAIL"))

    # 第 5 步：拼板生成 + 官方校验
    print()
    print("=" * 70)
    print("  [5/5] 拼板生成 + 官方格式校验")
    print("=" * 70)
    if not REFERENCE.is_file():
        print("  FAIL：缺少参考板，未完成必需的官方格式校验")
        results.append(("[5/5] 拼板生成 + 官方格式校验", "FAIL"))
    else:
        ok = run("[5/5] 拼板生成 + 官方格式校验", [
            PY, "-m", "dfm_agent", "panelize",
            "--project", str(REFERENCE),
            "--qty", "100", "--generate", "out/ci_panel",
            "--overwrite", "--json",
        ], panel=True)
        results.append(("[5/5] 拼板生成", "PASS" if ok else "FAIL"))

    print()
    print("=" * 70)
    failed = [s for s, st in results if st == "FAIL"]
    passed_n = sum(1 for _, st in results if st == "PASS")
    if failed:
        print(f"  CI 失败（{passed_n} PASS / {len(failed)} FAIL）：")
        for s in failed:
            print(f"    ✗ {s}")
        print("=" * 70)
        return 1
    print(f"  CI 全部通过（{passed_n}/{len(results)} PASS）")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
