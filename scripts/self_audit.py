"""对抗式自审：验证修复闭环真的安全，而不只是单元测试绿。

逐项检查：
  1. 修复后是否引入新违例（回归检测是否可靠）
  2. 修复是否可能把问题从一处搬到另一处
  3. 三案例在 --deterministic 下是否字节稳定
  4. 空几何 / 极端输入是否崩溃
  5. 规则是否互相干扰
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
FAILS = []


def check(name, cond, detail=""):
    mark = "PASS" if cond else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


print("=== 1. 修复后无新增回归 ===")
for case in ("case1_clearance", "case2_mask", "case3_baseline"):
    out = ROOT / "out" / f"adv_{case}"
    subprocess.run(
        [sys.executable, "-m", "dfm_agent", "run", case, "--apply",
         "--out", str(out), "--quiet"],
        cwd=ROOT, capture_output=True,
        env={**__import__("os").environ,
             "PYTHONPATH": str(ROOT / "src")},
    )
    fp = out / "fix_plan.json"
    if not fp.exists():
        check(f"{case} 产出 fix_plan", False, "文件不存在")
        continue
    plan = json.loads(fp.read_text(encoding="utf-8"))
    reg = plan["summary"].get("regressions", 0)
    check(f"{case} 新增回归 = 0", reg == 0, f"实际 {reg}")

print("\n=== 2. 修复后不存在未处理的致命项（或明确转人工） ===")
for case in ("case1_clearance", "case2_mask"):
    out = ROOT / "out" / f"adv_{case}" / "after.json"
    d = json.loads(out.read_text(encoding="utf-8"))
    fatal = d["summary"]["fatal"]
    check(f"{case} 修复后 fatal = 0", fatal == 0, f"实际 {fatal}")

print("\n=== 3. deterministic 下三案例字节稳定 ===")
env = {**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")}
for case in ("case1_clearance", "case2_mask", "case3_baseline"):
    hashes = []
    for i in (1, 2):
        out = ROOT / "out" / f"det_{case}_{i}"
        subprocess.run(
            [sys.executable, "-m", "dfm_agent", "scan",
             "--geometry", str(ROOT / "cases" / case / "extracted.json"),
             "--out", str(out), "--quiet", "--deterministic"],
            cwd=ROOT, capture_output=True, env=env,
        )
        hashes.append((out / "violations.json").read_bytes())
    check(f"{case} 两次字节一致", hashes[0] == hashes[1])

print("\n=== 4. 极端输入不崩溃 ===")
from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry
from dfm_agent.scanner import scan

cfg = load_config()

# 空几何
try:
    r = scan(Geometry(board=Board(width=10, height=10)), cfg=cfg)
    check("空几何不崩溃", r.violations == [] or r.violations is not None)
except Exception as e:
    check("空几何不崩溃", False, repr(e))

# 零尺寸板
try:
    r = scan(Geometry(board=Board(width=0, height=0)), cfg=cfg)
    check("零尺寸板不崩溃", True)
except Exception as e:
    check("零尺寸板不崩溃", False, repr(e))

# 负坐标
from dfm_agent.models import Pad
try:
    g = Geometry(
        board=Board(width=10, height=10),
        pads=[Pad("P", "A", -5.0, -5.0, 1, 1)],
    )
    r = scan(g, cfg=cfg)
    check("负坐标不崩溃", True)
except Exception as e:
    check("负坐标不崩溃", False, repr(e))

print("\n=== 5. 规则互不干扰（单跑 vs 全跑同一条规则结果一致）===")
from dfm_agent.extractor import from_json_file

geo = from_json_file(ROOT / "cases" / "case1_clearance" / "extracted.json")
full = scan(geo, cfg=cfg)
only_pad = scan(geo, cfg=cfg, only=["clearance_pad_pad"])
full_pad = [v for v in full.violations if v.rule_id == "clearance_pad_pad"]
check(
    "clearance_pad_pad 单跑=全跑",
    len(only_pad.violations) == len(full_pad),
    f"单跑 {len(only_pad.violations)} vs 全跑 {len(full_pad)}",
)

print("\n=== 6. 修复不改原始几何（copy-first） ===")
geo2 = from_json_file(ROOT / "cases" / "case1_clearance" / "extracted.json")
before = [(p.id, p.x, p.y, p.w, p.h) for p in geo2.pads]
from dfm_agent.pipeline import run_with_fixes

run_with_fixes(geo2, cfg=cfg)
after = [(p.id, p.x, p.y, p.w, p.h) for p in geo2.pads]
check("原几何未被修改", before == after)

print("\n" + "=" * 50)
if FAILS:
    print(f"发现 {len(FAILS)} 项问题:")
    for f in FAILS:
        print(f"  - {f}")
    sys.exit(1)
print("全部通过")
