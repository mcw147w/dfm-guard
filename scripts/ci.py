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

import os
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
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


def run(step: str, cmd: list[str]) -> bool:
    print()
    print("=" * 70)
    print(f"  {step}")
    print("=" * 70)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run(cmd, cwd=ROOT, env=env)
    ok = r.returncode == 0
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
    if not REFERENCE.exists():
        print("  SKIP：官方参考板未落盘")
        results.append(("[5/5] 拼板生成", "SKIP"))
    else:
        ok = run("[5/5] 拼板生成 + 官方格式校验", [
            PY, "-m", "dfm_agent", "panelize",
            "--project", str(REFERENCE),
            "--qty", "100", "--generate", "out/ci_panel",
            "--overwrite", "--json",
        ])
        results.append(("[5/5] 拼板生成", "PASS" if ok else "FAIL"))

    print()
    print("=" * 70)
    failed = [s for s, st in results if st == "FAIL"]
    passed_n = sum(1 for _, st in results if st == "PASS")
    skipped_n = sum(1 for _, st in results if st == "SKIP")
    if failed:
        print(f"  CI 失败（{passed_n} PASS / {skipped_n} SKIP / {len(failed)} FAIL）：")
        for s in failed:
            print(f"    ✗ {s}")
        print("=" * 70)
        return 1
    if skipped_n:
        print(f"  CI 通过（{passed_n} PASS / {skipped_n} SKIP）")
    else:
        print(f"  CI 全部通过（{passed_n}/{len(results)} PASS）")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())