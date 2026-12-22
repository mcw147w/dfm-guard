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
check(f"规则引擎实际 {actual} 条（13 工艺几何 + 2 物理查表）", actual == 15, f"实际 {actual}")

for pat, label in [
    (r"15 条内置规则|13 条工艺几何", "README 声称 15 条（13 工艺几何 + 2 物理查表）"),
    (r"rules-15", "README 徽章 15"),
]:
    check(label, re.search(pat, readme) is not None)

# 反向：不应再有旧规则数/过期测试数表述
bad_rules = re.findall(r"(?<!原 )(?:11|12) 条工艺规则|已注册规则 (?:11|12) 条", readme)
check("README 无旧「11/12 条」表述", len(bad_rules) == 0, f"发现 {len(bad_rules)} 处")
check("IPC-2221 双源对照表存在", (ROOT / "docs" / "IPC2221_CROSSCHECK.md").exists())
check("IPC-2221B 电压间距双源对照表存在", (ROOT / "docs" / "IPC2221B_CLEARANCE_CROSSCHECK.md").exists())
bad_tests = re.findall(r"257 passed|0 skipped|环宽正好 0\.100", readme)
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
    cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"},
)
m = re.search(r"(\d+) tests? collected", proc.stdout + proc.stderr)
collected = int(m.group(1)) if m else -1
check(f"收集到 {collected} 项测试", proc.returncode == 0 and collected > 0, proc.stderr[:500])

demo_pages = {
    path.relative_to(ROOT).as_posix(): path.read_text(encoding="utf-8")
    for path in sorted((ROOT / "docs/demo").rglob("*.html"))
}
demo_index = demo_pages["docs/demo/index.html"]
test_docs = {
    "README.md": readme, "docs/SUBMIT.md": submit,
    "docs/CLI_REFERENCE.md": (ROOT / "docs/CLI_REFERENCE.md").read_text(encoding="utf-8"),
    "docs/VIDEO-SCRIPT.md": (ROOT / "docs/VIDEO-SCRIPT.md").read_text(encoding="utf-8"),
    **demo_pages,
}
for doc_name, doc_txt in test_docs.items():
    totals = re.findall(r"(\d+)\s*collected|collected (\d+) items|tests-(\d+)%20collected", doc_txt)
    counts = {int(a or b or c) for a, b, c in totals}
    # Markdown 还会分文件列出测试数。演示页用「项测试」表示套件总数。
    if doc_name.endswith(".html"):
        counts.update(map(int, re.findall(r"(\d+)\s*项测试", doc_txt)))
    for total, passed, skipped in re.findall(
        r"(\d+)\s*项测试[（ ·]+(\d+)\s*通过[、 ·]+(\d+)\s*跳过", doc_txt
    ):
        check(f"{doc_name} 中文通过数与跳过数合计正确", int(total) == int(passed) + int(skipped) == collected)
    if counts or doc_name == "docs/demo/index.html" or doc_name.endswith(".md"):
        check(f"{doc_name} 测试数一致", counts == {collected}, f"发现 {sorted(counts)}")

# README 里声称的测试总数（collected）须与 pytest --co 一致
claimed_total = set(re.findall(r"(\d+)\s*(?:collected|项)", readme))
print(f"    README 提到的测试总数: {sorted(claimed_total)}")
check(
    "README 的测试总数与实际收集数吻合",
    str(collected) in claimed_total,
    f"README={sorted(claimed_total)} vs 实际={collected}",
)
check(
    f"README 徽章显示 tests-{collected}%20collected",
    f"tests-{collected}%20collected" in readme,
    f"README 徽章未对齐 {collected}",
)
check(
    f"README 验收表显示 **{collected} collected**",
    f"**{collected} collected**" in readme,
    f"README 表格未对齐 {collected}",
)
for doc_name, doc_txt in test_docs.items():
    if not doc_name.endswith(".md"):
        continue
    pairs = [(int(a), int(b)) for a, b in re.findall(r"(\d+)\s+passed\s*[,/]\s*(\d+)\s+skipped", doc_txt)]
    bad_pairs = [(a, b) for a, b in pairs if a + b != collected]
    check(
        f"{doc_name} passed+skipped 等于实际收集数 {collected}",
        len(pairs) > 0 and len(bad_pairs) == 0,
        f"发现不闭合: {bad_pairs} (应为 {collected})",
    )
submit_claimed = set(re.findall(r"(\d+)\s*(?:collected|项)", submit))
check(
    "docs/SUBMIT.md 的测试总数与实际收集数吻合",
    str(collected) in submit_claimed,
    f"SUBMIT={sorted(submit_claimed)} vs 实际={collected}",
)
showcase_path = ROOT / "docs" / "SHOWCASE_DATA.md"
if showcase_path.exists():
    sc_txt = showcase_path.read_text(encoding="utf-8")
    check("SHOWCASE_DATA.md case1_clearance 实测数一致", "case1_clearance | 3 项 (fatal 3)" in sc_txt)
    check("SHOWCASE_DATA.md case2_mask 实测数一致", "case2_mask | 3 项 (fatal 1)" in sc_txt)

print("\n=== E. 三案例数字一致 ===")
from dfm_agent.extractor import load_board_size

for page, source in (
    ("workbench.html", "cases/case1_clearance/extracted.json"),
    ("ra6e2_real_board_workbench.html", "third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2"),
):
    body = demo_pages.get(f"docs/demo/{page}", "")
    embedded = re.search(r'<script id="workbench-data" type="application/json">(.*?)</script>', body, re.S)
    data = json.loads(embedded[1]) if embedded else {}
    expected = load_board_size(snapshot=ROOT / source)[:2]
    shown = (data.get("board_w"), data.get("board_h"))
    check(f"{page} 拼板尺寸来自源板板框", shown == expected, f"页面={shown}, 板框={expected}")

for case, exp_total, exp_fatal in [
    ("case1_clearance", 3, 3),
    ("case2_mask", 3, 1),
    ("case3_baseline", 0, 0),
]:
    out = ROOT / "out" / f"docchk_{case}"
    run = subprocess.run(
        [sys.executable, "-m", "dfm_agent", "scan",
         "--geometry", str(ROOT / "cases" / case / "extracted.json"),
         "--out", str(out), "--quiet"],
        cwd=ROOT, capture_output=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    check(f"{case} 扫描退出码正确", run.returncode == int(exp_fatal > 0), f"exit={run.returncode}")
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
local_path = re.compile(r"[A-Z]:[\\/]+(?:Users[\\/]+\d+|deeptutor|lceda-pro)\b", re.I)
leaked = []
text_suffixes = {".md", ".py", ".yaml", ".yml", ".toml", ".json", ".ts", ".mjs", ".html", ".ps1", ".txt"}
ignored = {".git", ".venv", "venv", "dist", "build", "out", ".cowork-temp", "node_modules", "__pycache__"}
for f in ROOT.rglob("*"):
    if f.suffix not in text_suffixes or ignored.intersection(f.relative_to(ROOT).parts):
        continue
    if f.is_file() and local_path.search(f.read_text(encoding="utf-8", errors="ignore")):
        leaked.append(f.relative_to(ROOT).as_posix())
check("无本机绝对路径", not leaked, str(leaked[:3]))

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

print("\n=== I. 真板标注队列纯度（禁止混入 eprj3lens 合成夹具）===")
gt_path = ROOT / "data" / "jlcdfm_ground_truth_template.yaml"
if gt_path.exists():
    gt_data = yaml.safe_load(gt_path.read_text(encoding="utf-8")) or {}
    bad_gt = []
    for item in gt_data.get("boards") or []:
        if item.get("ground_truth_source") == "pending_jlcdfm_label":
            bp = ROOT / item["path"]
            if bp.exists():
                first = bp.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
                if '"eprj3lens"' in first:
                    bad_gt.append(item["id"])
    check("真板队列 DOCHEAD client != eprj3lens", len(bad_gt) == 0, f"发现合成夹具: {bad_gt}")

print("\n=== J. 相对链接与扩展资产死链 ===")
link_proc = subprocess.run(
    [sys.executable, str(ROOT / "scripts" / "check_links.py")],
    cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
)
check(
    "Markdown 相对链接与扩展图标资产全部可达",
    link_proc.returncode == 0,
    ((link_proc.stdout or "") + (link_proc.stderr or "")).strip()[:500],
)

print("\n=== K. 规则数全仓防回退 ===")
rule_docs = [
    ("README.md", readme),
    ("SKILL.md", skill),
    ("docs/SUBMIT.md", submit),
    ("docs/DIFFERENTIATION.md", (ROOT / "docs" / "DIFFERENTIATION.md").read_text(encoding="utf-8")),
    ("docs/COVERAGE_MATRIX.md", (ROOT / "docs" / "COVERAGE_MATRIX.md").read_text(encoding="utf-8")),
    ("docs/CLI_REFERENCE.md", (ROOT / "docs" / "CLI_REFERENCE.md").read_text(encoding="utf-8")),
    *demo_pages.items(),
]
stale_rule_patterns = [
    r"13 条内置规则",
    r"13 条核心几何子集",
    r"13 条核心规则",
    r"(?<!原 )(?:11|12) 条工艺规则",
    r"(?:11|12)/12 条工艺规则",
    r"13\s*条\s*(?:2026\s*)?嘉立创(?:产线)?工艺(?:规则|红线|边界)?(?!几何)",
]
stale_rule_hits: list[str] = []
for doc_name, doc_txt in rule_docs:
    for pat in stale_rule_patterns:
        for m in re.finditer(pat, doc_txt):
            stale_rule_hits.append(f"{doc_name}: {m.group(0)}")
check(
    "主文档与静态演示页无过时规则数旧口径（13 条内置规则 / 13 条核心几何子集 / 11/12 条工艺规则 / 13 条嘉立创工艺）",
    len(stale_rule_hits) == 0,
    f"发现: {stale_rule_hits[:5]}",
)
check(
    "docs/demo/index.html 写明 15 条内置规则口径",
    re.search(r"15\s*条(?:内置规则|规则扫描)", demo_index) is not None,
)

print("\n=== L. MCP 工具数动态核验 ===")
from dfm_agent.mcp_server import handle_request as _mcp_handle_request

_tools_resp = _mcp_handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
actual_mcp_tools = len((_tools_resp or {}).get("result", {}).get("tools", []))
check(f"MCP Server 实际注册 {actual_mcp_tools} 个工具", actual_mcp_tools == 14, f"实际 {actual_mcp_tools}")
mcp_docs = [
    ("SKILL.md", skill),
    ("docs/DIFFERENTIATION.md", (ROOT / "docs" / "DIFFERENTIATION.md").read_text(encoding="utf-8")),
    ("docs/CLI_REFERENCE.md", (ROOT / "docs" / "CLI_REFERENCE.md").read_text(encoding="utf-8")),
    ("docs/SHOWCASE_DATA.md", (ROOT / "docs" / "SHOWCASE_DATA.md").read_text(encoding="utf-8")),
    ("docs/VIDEO-SCRIPT.md", (ROOT / "docs" / "VIDEO-SCRIPT.md").read_text(encoding="utf-8")),
    ("docs/demo/index.html", demo_index),
]
for doc_name, doc_txt in mcp_docs:
    ok = re.search(rf"{actual_mcp_tools}\s*个?\s*(?:确定性\s*)?(?:MCP\s*)?工具", doc_txt) is not None
    check(f"{doc_name} 写明 {actual_mcp_tools} 工具", ok)
residual_mcp_hits: list[str] = []
for doc_name, doc_txt in {**test_docs, **dict(mcp_docs)}.items():
    for m in re.finditer(r"(?:12|13)\s*个?\s*(?:确定性\s*)?(?:MCP\s*)?工具", doc_txt):
        residual_mcp_hits.append(f"{doc_name}: {m.group(0)}")
check("文档中 0 处残留「12/13 工具」/「12/13 个确定性工具」", len(residual_mcp_hits) == 0, f"发现: {residual_mcp_hits[:5]}")

print("\n=== M. 工艺预设套数动态核验 ===")
from dfm_agent.config import available_profiles

actual_profiles = len(available_profiles())
check(f"内置工艺预设实际 {actual_profiles} 套", actual_profiles == 7, f"实际 {actual_profiles}")
for doc_name, doc_txt in test_docs.items():
    if doc_name in ("README.md", "docs/SUBMIT.md", "docs/demo/index.html"):
        ok = re.search(rf"{actual_profiles}\s*套(?:内置|嘉立创|官方)?工艺预设", doc_txt) is not None
        check(f"{doc_name} 写明 {actual_profiles} 套工艺预设", ok)
    stale_profiles = re.findall(
        r"(?:[456]\s*套(?:内置|嘉立创|官方)?工艺(?:预设|档位)|[四五六]套工艺(?:预设|档位))",
        doc_txt,
    )
    check(f"{doc_name} 无旧工艺预设/档位套数残留", len(stale_profiles) == 0, f"发现: {stale_profiles[:5]}")

print("\n=== N. 版本号全仓一致核验 ===")
_ver_match = re.search(
    r'^version\s*=\s*"([^"]+)"',
    (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
    re.M,
)
ver = _ver_match.group(1) if _ver_match else ""
check(f"pyproject.toml 版本可解析（{ver or '空'}）", bool(ver))
for doc_name, doc_txt in demo_pages.items():
    versions = set(re.findall(r"\bv(0\.\d+\.\d+)\b", doc_txt))
    check(f"{doc_name} 无旧版本号", not versions - {ver}, f"发现 {sorted(versions)}")
import dfm_agent

check(f"dfm_agent.__version__ == {ver}", dfm_agent.__version__ == ver, f"实际 {dfm_agent.__version__}")
for doc_name in ("README.md", "docs/SUBMIT.md", "docs/CLI_REFERENCE.md", "docs/VIDEO-SCRIPT.md"):
    doc_txt = (ROOT / doc_name).read_text(encoding="utf-8")
    check(f"{doc_name} 含当前版本 {ver}", ver in doc_txt)
_ext_dir = ROOT / "extensions" / "lceda-dfm-guard"
_manifest = json.loads((_ext_dir / "extension.json").read_text(encoding="utf-8"))
_pkg = json.loads((_ext_dir / "package.json").read_text(encoding="utf-8"))
check(f"extension.json version == {ver}", _manifest.get("version") == ver, f"实际 {_manifest.get('version')}")
check(f"package.json version == {ver}", _pkg.get("version") == ver, f"实际 {_pkg.get('version')}")
check(
    f"extensions/lceda-dfm-guard/README.md 含当前版本 {ver}",
    ver in (_ext_dir / "README.md").read_text(encoding="utf-8"),
)
check(
    f"src/index.ts EXT_VERSION == {ver}",
    re.search(rf"EXT_VERSION\s*=\s*['\"]{re.escape(ver)}['\"]", (_ext_dir / "src" / "index.ts").read_text(encoding="utf-8"))
    is not None,
)

print("\n=== O. README 早期离线提交作者说明 ===")
check(
    "README 含早期离线提交作者说明（离线环境 + 真实身份 + 不重写历史）",
    "提交历史说明" in readme and "离线" in readme and "真实" in readme and "不重写" in readme,
)

print("\n" + "=" * 50)
if FAILS:
    print(f"发现 {len(FAILS)} 项不一致:")
    for f in FAILS:
        print(f"  - {f}")
    sys.exit(1)
print("文档与代码完全一致")
