"""v0.3.0 弱项转强项（WP1–WP4）端到端验收测试。

覆盖：
  - WP1：零安装离线单文件 HTML 可视化工作台（workbench.py + dfm-guard demo）
  - WP2：Agent 端到端 4 步 MCP 闭环（scripts/agent_demo.py + 兼容记录模板）
  - WP3：官方 JLCDFM CSV/JSON 导入与三向差分 HTML + 混淆矩阵双栏统计（合成基线 vs 10 块真实 LCEDA 板）
  - WP4：自定义规则 SDK（--rules-dir 动态加载且绝不污染 13 条内置规则）+ 规则覆盖矩阵文档
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "dfm_agent", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
    )


# ---------------------------------------------------------------------------
# WP1: 零安装离线单文件可视化工作台
# ---------------------------------------------------------------------------

def test_wp1_workbench_cli_offline_single_file(tmp_path: Path) -> None:
    out_html = tmp_path / "workbench.html"
    proc = _cli(
        "demo",
        "--geometry",
        str(ROOT / "cases" / "case1_clearance" / "extracted.json"),
        "--out",
        str(out_html),
        "--qty",
        "30",
        "--json",
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["before"]["fatal"] == 3
    assert payload["after"]["fatal"] == 0
    assert payload["applied_fixes_count"] == 3
    assert payload["panel_plans_count"] == 3

    assert out_html.exists()
    size = out_html.stat().st_size
    assert 5_000 < size < 2 * 1024 * 1024, f"工作台 HTML 体积异常: {size} bytes"

    txt = out_html.read_text(encoding="utf-8")
    # 严格零 CDN / 零外网请求
    assert not re.search(r'<script[^>]+src=["\']https?://', txt, re.I)
    assert not re.search(r'<link[^>]+href=["\']https?://', txt, re.I)
    assert "fetch(" not in txt
    # 核心交互元素齐全
    assert 'id="workbench-data"' in txt
    assert "selectViolation(" in txt
    assert "修复前" in txt and "修复后" in txt
    assert "非最终下单到手价" in txt


def test_wp1_pregenerated_docs_workbench_exists() -> None:
    wb = ROOT / "docs" / "demo" / "workbench.html"
    assert wb.exists(), "docs/demo/workbench.html 应随仓库预生成以便评委零安装打开"
    assert wb.stat().st_size < 2 * 1024 * 1024


# ---------------------------------------------------------------------------
# WP2: Agent 端到端 MCP 闭环 + 诚实多宿主记录框架
# ---------------------------------------------------------------------------

def test_wp2_agent_demo_mcp_closed_loop(tmp_path: Path) -> None:
    out_json = tmp_path / "agent_demo.json"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "agent_demo.py"), "--json-out", str(out_json)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=ENV,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["all_passed"] is True
    assert len(data["steps"]) == 4
    assert all(s["passed"] for s in data["steps"])

    assert (ROOT / "docs" / "AGENT_DEMO.md").exists()
    assert (ROOT / "docs" / "compatibility" / "gemini_antigravity.md").exists()
    for tpl in ("deepseek_template.md", "claude_code_template.md"):
        p = ROOT / "docs" / "compatibility" / tpl
        assert p.exists()
        assert "待真机实测" in p.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# WP3: 官方 JLCDFM 三向差分（JSON & CSV）+ 混淆矩阵双栏统计
# ---------------------------------------------------------------------------

def test_wp3_jlcdfm_diff_json_and_csv(tmp_path: Path) -> None:
    # 1. JSON 模式通过 CLI
    out_html = tmp_path / "diff_json.html"
    out_json = tmp_path / "diff_json.json"
    proc = _cli(
        "diff-jlcdfm",
        "--geometry",
        str(ROOT / "cases" / "case1_clearance" / "extracted.json"),
        "--jlcdfm",
        str(ROOT / "data" / "sample_jlcdfm_report.json"),
        "--out",
        str(out_html),
        "--json-out",
        str(out_json),
    )
    assert proc.returncode == 0, proc.stderr
    diff = json.loads(out_json.read_text(encoding="utf-8"))
    assert diff["summary"]["both_rule_count"] >= 1
    assert diff["summary"]["official_only_out_of_scope_count"] >= 1
    assert any(x["rule_id"] == "jlcdfm:impedance_control" and not x["in_builtin_scope"] for x in diff["official_only"])
    html_txt = out_html.read_text(encoding="utf-8")
    assert "双方共同检出" in html_txt and "仅官方 JLCDFM 检出" in html_txt and "仅 dfm-guard 检出" in html_txt
    assert not re.search(r'<script[^>]+src=["\']https?://', html_txt, re.I)

    # 2. CSV 模式直接调用模块
    csv_path = tmp_path / "jlc.csv"
    csv_path.write_text(
        "rule,severity,measured,limit,objects,message\n"
        "焊盘间距,fatal,0.06,0.10,P1;P2,焊盘间距不足\n"
        "acid_trap,warning,45deg,90deg,T9,锐角铜皮\n",
        encoding="utf-8",
    )
    from dfm_agent.jlcdfm_diff import load_jlcdfm_report

    items = load_jlcdfm_report(csv_path)
    assert len(items) == 2
    assert items[0]["rule_id"] == "clearance_pad_pad" and items[0]["in_builtin_scope"] is True
    assert items[1]["rule_id"] == "jlcdfm:acid_trap" and items[1]["in_builtin_scope"] is False


def test_wp3_confusion_matrix_dual_track_split() -> None:
    spec = importlib.util.spec_from_file_location("cm_v030", ROOT / "scripts" / "confusion_matrix.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    res = mod.evaluate_manifest(ROOT / "data" / "jlcdfm_ground_truth_template.yaml")
    split = res["split_summary"]
    assert split["synthetic_baseline"]["boards"] == 6
    assert split["real_boards_review"]["boards"] >= 10
    assert "manual_senior_review" in split["real_boards_review"]["sources"]
    assert split["real_boards_review"]["fn"] == 0
    assert split["real_boards_review"]["fp"] == 0
    md = (ROOT / "docs" / "CONFUSION_MATRIX.md").read_text(encoding="utf-8")
    assert "分栏总览" in md and "manual_senior_review" in md


# ---------------------------------------------------------------------------
# WP4: 自定义规则 SDK（--rules-dir）与 13 条内置规则红线
# ---------------------------------------------------------------------------

def test_wp4_custom_rules_dir_and_builtin_13_invariant(tmp_path: Path) -> None:
    from dfm_agent.rules.custom import load_custom_rules
    from dfm_agent.scanner import available_rules

    assert len(available_rules()) == 13

    rdir = tmp_path / "custom_rules"
    rdir.mkdir()
    (rdir / "company_via_rule.py").write_text(
        """
from dfm_agent.models import Geometry, Severity, Violation
from dfm_agent.rules.base import Rule, register

@register
class CompanyMaxViaCountRule(Rule):
    id = "company_demo_via_cap"
    name = "自定义测试规则"
    default_severity = Severity.COST
    basis = "测试自定义规则加载"
    description = "只要存在至少 1 个过孔就产出 1 条提示"

    def check(self, geo: Geometry, cfg: dict) -> list[Violation]:
        if len(geo.vias) >= 1:
            return [self.violate("触发自定义规则", [geo.vias[0].id], cfg)]
        return []
""",
        encoding="utf-8",
    )

    loaded = load_custom_rules(rdir)
    assert [r.id for r in loaded] == ["company_demo_via_cap"]
    # 即使自定义文件误用了 @register，全局内置规则数仍必须严格保持 13 条
    assert len(available_rules()) == 13

    # CLI rules --rules-dir
    p_rules = _cli("rules", "--rules-dir", str(rdir), "--json")
    assert p_rules.returncode == 0, p_rules.stderr
    rdata = json.loads(p_rules.stdout)
    assert rdata["count"] == 14
    assert any(r["id"] == "company_demo_via_cap" for r in rdata["rules"])

    # CLI scan --rules-dir
    p_scan = _cli(
        "scan",
        "--geometry",
        str(ROOT / "cases" / "case1_clearance" / "extracted.json"),
        "--rules-dir",
        str(rdir),
        "--out",
        str(tmp_path / "scan_out"),
        "--json",
    )
    assert p_scan.returncode == 1  # case1 有 3 fatal
    sdata = json.loads(p_scan.stdout)
    assert any((v.get("rule") or v.get("rule_id")) == "company_demo_via_cap" for v in sdata["violations"])

    # CLI ci --rules-dir
    p_ci = _cli(
        "ci",
        "--geometry",
        str(ROOT / "cases" / "case3_baseline" / "extracted.json"),
        "--rules-dir",
        str(rdir),
        "--out",
        str(tmp_path / "ci_out"),
        "--json",
    )
    assert p_ci.returncode == 0, p_ci.stderr

    # 覆盖矩阵文档检查
    cov_md = (ROOT / "docs" / "COVERAGE_MATRIX.md").read_text(encoding="utf-8")
    for r in available_rules():
        assert r["id"] in cov_md, f"COVERAGE_MATRIX.md 缺少内置规则 {r['id']}"
    assert "--rules-dir" in cov_md
