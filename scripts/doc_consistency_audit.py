"""文档-代码一致性审计：README/docs 里写的数字和命令，必须真能跑通。

这类不一致最容易被评委当场抓——"你文档说 12 条规则，实际只有 11 条？"
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
FAILS = []


def check(name, cond, detail=""):
    print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if not cond else ""))
    if not cond:
        FAILS.append(name)


readme = (ROOT / "README.md").read_text(encoding="utf-8")
skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
plan = (ROOT / "docs" / "PLAN.md").read_text(encoding="utf-8")
submit = (ROOT / "docs" / "SUBMIT.md").read_text(encoding="utf-8")

print("=== A. 规则数一致性 ===")
from dfm_agent.config import load_config
from dfm_agent.scanner import available_rules

actual = len(available_rules())
check(f"规则引擎实际 {actual} 条", actual == 13, f"实际 {actual}")

for pat, label in [
    (r"13 条工艺规则", "README 声称 13 条"),
    (r"rules-13", "README 徽章 13"),
]:
    check(label, re.search(pat, readme) is not None)

# 反向：不应再有旧规则数/过期测试数表述
bad_rules = re.findall(r"(?<!原 )(?:11|12) 条工艺规则|已注册规则 (?:11|12) 条", readme)
check("README 无旧「11/12 条」表述", len(bad_rules) == 0, f"发现 {len(bad_rules)} 处")
bad_tests = re.findall(r"257 passed|0 skipped|fatal 3|致命 3|致命 1 / 加价 2|环宽正好 0\.100", readme)
check("README 无过期测试数/误导性 0 skipped", len(bad_tests) == 0, f"发现 {bad_tests}")

print("\n=== B. 赛道口径一致 ===")
check("README 写工具生态", "工具生态赛道" in readme)
check("PLAN 写工具生态", "工具生态赛道" in plan)
check("SUBMIT 写工具生态", "工具生态赛道" in submit)
# SUBMIT 不应该再以 AI Agent 赛道作为自己的赛道
check(
    "SUBMIT 头部非 AI Agent 赛道",
    not re.search(r"参赛作品.*AI Agent 赛道", submit),
)

print("\n=== C. 参赛话题完整保留 ===")
topic = "#嘉立创EDA AI生态热身赛"
check("README 含话题", topic in readme)
check("SUBMIT 含话题", topic in submit)

print("\n=== D. 测试数与实际一致 ===")
proc = subprocess.run(
    [sys.executable, "-m", "pytest", "tests/", "-q", "--co"],
    cwd=ROOT, capture_output=True, text=True,
    env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
)
m = re.search(r"(\d+) tests? collected", proc.stdout + proc.stderr)
collected = int(m.group(1)) if m else -1
check(f"收集到 {collected} 项测试", collected > 0)

# README 里声称的测试总数（collected）须与 pytest --co 一致
claimed_total = set(re.findall(r"(\d+)\s*(?:collected|项)", readme))
print(f"    README 提到的测试总数: {sorted(claimed_total)}")
check(
    "README 的测试总数与实际收集数吻合",
    str(collected) in claimed_total,
    f"README={sorted(claimed_total)} vs 实际={collected}",
)

print("\n=== E. 三案例数字一致 ===")
for case, exp_total, exp_fatal in [
    ("case1_clearance", 4, 4),
    ("case2_mask", 4, 2),
    ("case3_baseline", 0, 0),
]:
    out = ROOT / "out" / f"docchk_{case}"
    subprocess.run(
        [sys.executable, "-m", "dfm_agent", "scan",
         "--geometry", str(ROOT / "cases" / case / "extracted.json"),
         "--out", str(out), "--quiet"],
        cwd=ROOT, capture_output=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    d = json.loads((out / "violations.json").read_text(encoding="utf-8"))
    check(
        f"{case} 总数={exp_total}",
        d["summary"]["total"] == exp_total,
        f"实际 {d['summary']['total']}",
    )
    check(
        f"{case} 致命={exp_fatal}",
        d["summary"]["fatal"] == exp_fatal,
        f"实际 {d['summary']['fatal']}",
    )

print("\n=== F. 文档中的命令可执行 ===")
for cmd, label in [
    (["version"], "dfm-guard version"),
    (["rules"], "dfm-guard rules"),
    (["--help"], "dfm-guard --help"),
]:
    p = subprocess.run(
        [sys.executable, "-m", "dfm_agent", *cmd],
        cwd=ROOT, capture_output=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    check(label, p.returncode == 0, f"exit={p.returncode}")

print("\n=== G. 无本机路径泄露 ===")
import glob

leaked = []
for pattern in ("**/*.md", "**/*.py", "**/*.yaml", "**/*.toml"):
    for f in ROOT.glob(pattern):
        if any(x in str(f) for x in ("out", ".pytest_cache", ".git")):
            continue
        txt = f.read_text(encoding="utf-8", errors="ignore")
        for bad in ("D:\\deeptutor", "D:\\lceda-pro", "C:\\Users\\29016"):
            if bad in txt:
                leaked.append(f"{f.relative_to(ROOT)}: {bad}")
check("无本机绝对路径", len(leaked) == 0, str(leaked[:3]))

print("\n=== H. README 阈值块与 config 一致 ===")
m = re.search(r"## 工艺阈值从哪来.*?```yaml\n(.*?)```", readme, re.S)
check("README 含可解析的阈值 YAML 块", m is not None)
if m:
    try:
        block = yaml.safe_load(m.group(1))
    except Exception as exc:  # noqa: BLE001
        block = None
        check("README 阈值 YAML 可解析", False, str(exc))
    if isinstance(block, dict):
        cfg_all = load_config()
        diffs = [(k, v, cfg_all.get(k)) for k, v in block.items() if cfg_all.get(k) != v]
        check("README 阈值块逐键等于 config", not diffs, f"不一致: {diffs}")
        missing = [k for k in cfg_all if k != "severity" and k not in block]
        check("README 阈值块覆盖 config 全部阈值键", not missing, f"缺少: {missing}")

print("\n" + "=" * 50)
if FAILS:
    print(f"发现 {len(FAILS)} 项不一致:")
    for f in FAILS:
        print(f"  - {f}")
    sys.exit(1)
print("文档与代码完全一致")
