"""CLI 端到端测试。"""

from __future__ import annotations

import json
from pathlib import Path

from dfm_agent.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"
CASE1 = CASES / "case1_clearance" / "extracted.json"
CASE3 = CASES / "case3_baseline" / "extracted.json"


def test_version(capsys):
    assert main(["version"]) == 0
    assert "dfm-guard" in capsys.readouterr().out


def test_rules(capsys):
    assert main(["rules"]) == 0
    out = capsys.readouterr().out
    assert "clearance_pad_pad" in out


def test_explain(capsys):
    assert main(["explain", "clearance_pad_pad"]) == 0
    out = capsys.readouterr().out
    assert "焊盘间距" in out
    assert "0.15" in out


def test_scan_case1(tmp_path, capsys):
    rc = main(["scan", "--geometry", str(CASE1), "--out", str(tmp_path), "--quiet"])
    assert rc == 1
    assert (tmp_path / "violations.json").exists()
    assert (tmp_path / "report.html").exists()
    data = json.loads((tmp_path / "violations.json").read_text(encoding="utf-8"))
    assert data["summary"]["total"] == 4
    assert data["summary"]["fatal"] == 3


def test_scan_apply_case1(tmp_path, capsys):
    rc = main(["scan", "--geometry", str(CASE1), "--apply", "--out", str(tmp_path), "--quiet"])
    assert rc == 0
    assert (tmp_path / "after.json").exists()
    assert (tmp_path / "fix_plan.json").exists()
    after = json.loads((tmp_path / "after.json").read_text(encoding="utf-8"))
    assert after["summary"]["total"] == 0


def test_run_case3(tmp_path):
    rc = main(["run", "case3_baseline", "--out", str(tmp_path), "--quiet"])
    assert rc == 0
    data = json.loads((tmp_path / "violations.json").read_text(encoding="utf-8"))
    assert data["summary"]["total"] == 0


def test_ci_fatal(tmp_path, capsys):
    rc = main(["ci", "--geometry", str(CASE1), "--out", str(tmp_path)])
    assert rc == 1
    out = capsys.readouterr().out
    assert "fatal=3" in out
