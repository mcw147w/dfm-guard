"""核对检出结果与预期埋点是否一致。"""

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]


def check(case: str) -> None:
    out = ROOT / "out" / case / "violations.json"
    if not out.exists():
        print(f"[跳过] {case}: 未找到 {out}")
        return
    data = json.loads(out.read_text(encoding="utf-8"))
    print(f"===== {case} =====")
    for v in data["violations"]:
        print(f"  [{v['severity']:<5}] {v['rule']:<20} {v['message'][:80]}")
    print(f"  汇总: {data['summary']['by_rule']}")
    print()


for c in ("case1_clearance", "case2_mask", "case3_baseline"):
    check(c)
