"""v10 生产门禁 MVP + 官方口径边界锁死回归测试。

覆盖：
  1. JUnit XML 导出器（13 条规则、failure/skipped/pass、--deterministic 逐字节稳定、CLI scan/ci --junit）
  2. pre-commit 多文件门禁入口与 .pre-commit-hooks.yaml 结构校验
  3. 社区误报/漏报与捐板换署名 Issue 模板 + 12 周路线图文档校验
  4. 嘉立创官方关键工艺口径边界回归（直径差 0.10mm、2025-06 LDI 1:1 0.00mm 扩张、
     1oz 0.10mm 阻焊桥、孔边到孔边 0.20mm、V-CUT 铜距 0.40mm / 连接筋 2.00mm、邮票孔间距 1.60mm）
  5. 性能预算门禁（基准板单次扫描 < 2.0 s）
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import pytest
import yaml

from dfm_agent.config import load_config
from dfm_agent.extractor import load_geometry
from dfm_agent.junit import to_junit_xml, write_junit
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via
from dfm_agent.precommit import main as precommit_main
from dfm_agent.scanner import available_rules, scan

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    return subprocess.run(
        [sys.executable, "-m", "dfm_agent", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


# ---------------------------------------------------------------------------
# 1. JUnit XML 导出与 CLI 集成
# ---------------------------------------------------------------------------

def test_junit_xml_covers_all_13_rules_and_is_deterministic(tmp_path: Path):
    geo = load_geometry(snapshot=str(ROOT / "cases" / "case1_clearance" / "extracted.json"))
    res = scan(geo, cfg=load_config())

    xml1 = to_junit_xml(res, artifact_uri="case1.epcb2", deterministic=True)
    xml2 = to_junit_xml(res, artifact_uri="case1.epcb2", deterministic=True)
    assert xml1 == xml2, "deterministic=True 时两次 JUnit XML 输出必须逐字节一致"

    out_xml = write_junit(res, tmp_path / "dfm-junit.xml", artifact_uri="case1.epcb2", deterministic=True)
    assert out_xml.exists()
    root = ET.fromstring(out_xml.read_text(encoding="utf-8"))
    assert root.tag == "testsuites"
    suites = root.findall("testsuite")
    assert len(suites) == 1
    suite = suites[0]
    tcs = suite.findall("testcase")
    assert len(tcs) == len(available_rules()) == 15
    assert int(suite.attrib["failures"]) >= 1
    assert suite.attrib["time"] == "0.000"

    # 基线抑制后对应规则应转为 <skipped>
    sup_keys = {(v.rule_id, tuple(sorted(v.objects))) for v in res.violations}
    xml_sup = to_junit_xml(res, artifact_uri="case1.epcb2", suppressed_keys=sup_keys, deterministic=True)
    root_sup = ET.fromstring(xml_sup)
    suite_sup = root_sup.find("testsuite")
    assert suite_sup is not None
    assert int(suite_sup.attrib["failures"]) == 0
    assert int(suite_sup.attrib["skipped"]) >= 1


def test_cli_scan_and_ci_write_junit_xml(tmp_path: Path):
    junit_scan = tmp_path / "scan.xml"
    p1 = _run_cli(
        "scan",
        "--geometry", str(ROOT / "cases" / "case3_baseline" / "extracted.json"),
        "--out", str(tmp_path / "out_scan"),
        "--junit", str(junit_scan),
        "--deterministic",
        "--json",
    )
    assert p1.returncode == 0, p1.stderr
    assert junit_scan.exists()
    payload = json.loads(p1.stdout)
    assert payload["junit_report"] == str(junit_scan)
    root = ET.fromstring(junit_scan.read_text(encoding="utf-8"))
    assert int(root.attrib["failures"]) == 0
    assert int(root.attrib["tests"]) == 15

    junit_ci = tmp_path / "ci.xml"
    p2 = _run_cli(
        "ci",
        "--geometry", str(ROOT / "cases" / "case1_clearance" / "extracted.json"),
        "--out", str(tmp_path / "out_ci"),
        "--junit", str(junit_ci),
        "--deterministic",
    )
    assert p2.returncode == 1
    assert junit_ci.exists()
    root_ci = ET.fromstring(junit_ci.read_text(encoding="utf-8"))
    assert int(root_ci.attrib["failures"]) >= 1


# ---------------------------------------------------------------------------
# 2. pre-commit 入口与配置校验
# ---------------------------------------------------------------------------

def test_precommit_hooks_yaml_and_entrypoint():
    hook_file = ROOT / ".pre-commit-hooks.yaml"
    assert hook_file.exists()
    hooks = yaml.safe_load(hook_file.read_text(encoding="utf-8"))
    assert isinstance(hooks, list) and len(hooks) >= 1
    h = hooks[0]
    assert h["id"] == "dfm-guard-scan"
    assert h["entry"] == "dfm-guard-precommit"
    assert h["language"] == "python"
    assert h["pass_filenames"] is True

    # 空文件列表返回 0
    assert precommit_main([]) == 0
    # 干净基准板通过
    rc_pass = precommit_main([str(ROOT / "cases" / "case3_baseline" / "extracted.json")])
    assert rc_pass == 0
    # 含致命违例板阻断返回 1
    rc_fail = precommit_main([
        str(ROOT / "cases" / "case3_baseline" / "extracted.json"),
        str(ROOT / "cases" / "case1_clearance" / "extracted.json"),
    ])
    assert rc_fail == 1


# ---------------------------------------------------------------------------
# 3. 社区贡献模板与路线图资产校验
# ---------------------------------------------------------------------------

def test_community_issue_template_and_roadmap_assets():
    tpl_path = ROOT / ".github" / "ISSUE_TEMPLATE" / "false_positive_or_board_donation.yml"
    assert tpl_path.exists()
    tpl = yaml.safe_load(tpl_path.read_text(encoding="utf-8"))
    assert tpl["name"]
    assert isinstance(tpl["body"], list) and len(tpl["body"]) >= 5
    ids = {item.get("id") for item in tpl["body"] if isinstance(item, dict) and item.get("id")}
    assert {"report_type", "profile", "ground_truth", "repro", "consent"}.issubset(ids)

    roadmap = ROOT / "docs" / "ROADMAP_ONE_CORE_TWO_FRONTS.md"
    assert roadmap.exists()
    txt = roadmap.read_text(encoding="utf-8")
    assert "一个内核、两条战线" in txt
    assert "不替代" in txt
    assert "confusion_matrix.py --strict" in txt


# ---------------------------------------------------------------------------
# 4. 嘉立创官方关键工艺口径边界回归（锁死易判错规则）
# ---------------------------------------------------------------------------

def test_jlc_official_via_diameter_diff_010_and_ldi_zero_expansion():
    cfg = load_config()
    # 2025-06 LDI 1:1 阻焊开窗扩张补偿必须为 0.0
    assert float(cfg["soldermask_expansion_mm"]) == pytest.approx(0.0)
    # 外径-内径 0.10mm = 单边环宽 0.05mm（0.15/0.25 合规；0.15/0.23 违例）
    assert float(cfg["min_annular_ring_mm"]) == pytest.approx(0.05)

    board = Board(width=50.0, height=50.0)
    geo_ok = Geometry(board=board, vias=[Via(id="V_OK", net="N1", x=20.0, y=20.0, drill=0.15, pad=0.25)])
    res_ok = scan(geo_ok, cfg=cfg, only=["via_annular_ring"])
    assert len(res_ok.violations) == 0

    geo_bad = Geometry(board=board, vias=[Via(id="V_BAD", net="N1", x=20.0, y=20.0, drill=0.15, pad=0.23)])
    res_bad = scan(geo_bad, cfg=cfg, only=["via_annular_ring"])
    assert len(res_bad.violations) == 1
    assert res_bad.violations[0].rule_id == "via_annular_ring"


def test_jlc_official_soldermask_bridge_and_hole_to_hole_boundaries():
    cfg = load_config()
    board = Board(width=50.0, height=50.0)

    # 1oz 绿油阻焊桥：焊盘间距 0.10mm 合规，0.08mm 违例
    p_a = Pad(id="P1", net="N1", x=10.0, y=10.0, w=1.0, h=1.0)
    p_ok = Pad(id="P2", net="N2", x=11.10, y=10.0, w=1.0, h=1.0)  # edge gap = 0.10mm
    p_bad = Pad(id="P3", net="N2", x=11.08, y=10.0, w=1.0, h=1.0)  # edge gap = 0.08mm
    assert len(scan(Geometry(board=board, pads=[p_a, p_ok]), cfg=cfg, only=["soldermask_bridge"]).violations) == 0
    assert len(scan(Geometry(board=board, pads=[p_a, p_bad]), cfg=cfg, only=["soldermask_bridge"]).violations) == 1

    # 过孔孔边到孔边：0.20mm 合规，0.18mm 违例（同/异网孔边间距）
    v1 = Via(id="V1", net="N1", x=20.0, y=20.0, drill=0.30, pad=0.40)
    v_ok = Via(id="V2", net="N2", x=20.50, y=20.0, drill=0.30, pad=0.40)   # hole gap = 0.20mm, pad gap = 0.10mm
    v_bad = Via(id="V3", net="N2", x=20.48, y=20.0, drill=0.30, pad=0.38)  # hole gap = 0.18mm (<0.20)
    assert len(scan(Geometry(board=board, vias=[v1, v_ok]), cfg=cfg, only=["clearance_via_via"]).violations) == 0
    assert len(scan(Geometry(board=board, vias=[v1, v_bad]), cfg=cfg, only=["clearance_via_via"]).violations) >= 1


def test_jlc_official_vcut_and_stamp_spacing_boundaries():
    cfg = load_config()

    # V-CUT 焊盘到切割线 0.40mm & 连接筋 2.00mm
    b_ok = Board(width=100.0, height=100.0, is_panel=True, vcut_enabled=True)
    setattr(b_ok, "vcut_lines", [("v", 50.0)])
    pad_ok = Pad(id="VP_OK", net="N1", x=50.90, y=20.0, w=1.0, h=1.0)   # edge dist = 0.40 >= 0.40
    assert len(scan(Geometry(board=b_ok, pads=[pad_ok]), cfg=cfg, only=["vcut_margin"]).violations) == 0

    pad_bad = Pad(id="VP_BAD", net="N1", x=50.80, y=20.0, w=1.0, h=1.0)  # edge dist = 0.30 < 0.40
    assert len(scan(Geometry(board=b_ok, pads=[pad_bad]), cfg=cfg, only=["vcut_margin"]).violations) == 1

    b_tab_ok = Board(width=100.0, height=100.0, is_panel=True, vcut_enabled=True)
    setattr(b_tab_ok, "vcut_tab_widths", [2.00])
    assert len(scan(Geometry(board=b_tab_ok), cfg=cfg, only=["vcut_margin"]).violations) == 0

    b_tab_bad = Board(width=100.0, height=100.0, is_panel=True, vcut_enabled=True)
    setattr(b_tab_bad, "vcut_tab_widths", [1.50])  # tab = 1.50 < 2.00
    assert len(scan(Geometry(board=b_tab_bad), cfg=cfg, only=["vcut_margin"]).violations) == 1

    # 邮票孔单元间距 1.60mm
    b_sp_ok = Board(width=100.0, height=100.0, is_panel=True)
    setattr(b_sp_ok, "unit_spacing", 1.60)
    assert len(scan(Geometry(board=b_sp_ok), cfg=cfg, only=["panel_spacing"]).violations) == 0

    b_sp_bad = Board(width=100.0, height=100.0, is_panel=True)
    setattr(b_sp_bad, "unit_spacing", 1.20)
    assert len(scan(Geometry(board=b_sp_bad), cfg=cfg, only=["panel_spacing"]).violations) == 1


# ---------------------------------------------------------------------------
# 5. 性能预算门禁
# ---------------------------------------------------------------------------

def test_scan_performance_budget_under_2s():
    cfg = load_config()
    for case in ("case1_clearance", "case3_baseline"):
        geo = load_geometry(snapshot=str(ROOT / "cases" / case / "extracted.json"))
        t0 = time.perf_counter()
        scan(geo, cfg=cfg)
        elapsed = time.perf_counter() - t0
        assert elapsed < 2.0, f"{case} 扫描耗时 {elapsed:.3f}s 超过 2.0s 性能预算"
