"""确定性输出与规则覆盖度披露的回归测试。

这两项都是「对外承诺」级别的东西，必须有测试守住：
  1. --deterministic 能产出逐字节相同的 JSON（否则 CI 回归 diff 失效）
  2. coverage 能如实披露哪些规则因缺字段没查（否则会被当成"检查过且通过"）
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.__main__ import cmd_coverage, main
from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.reporter import write_json
from dfm_agent.scanner import available_rules, scan

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases"


@pytest.fixture(scope="module")
def cfg():
    return load_config()


# ---------------------------------------------------------------- 确定性输出
class TestDeterministic:
    def test_two_runs_byte_identical(self, cfg, tmp_path):
        """同一输入两次扫描，确定性模式下文件应逐字节相同。"""
        geo = from_json_file(CASES / "case1_clearance" / "extracted.json")

        p1 = tmp_path / "a.json"
        p2 = tmp_path / "b.json"
        write_json(scan(geo, cfg=cfg), p1, deterministic=True)
        write_json(scan(geo, cfg=cfg), p2, deterministic=True)

        assert p1.read_bytes() == p2.read_bytes()

    def test_elapsed_omitted(self, cfg):
        geo = from_json_file(CASES / "case1_clearance" / "extracted.json")
        d = scan(geo, cfg=cfg).to_dict(deterministic=True)
        assert "elapsed_ms" not in d["summary"]

    def test_elapsed_present_by_default(self, cfg):
        geo = from_json_file(CASES / "case1_clearance" / "extracted.json")
        d = scan(geo, cfg=cfg).to_dict()
        assert "elapsed_ms" in d["summary"]

    def test_judgements_preserved(self, cfg):
        """确定性模式只是去掉运行态字段，判据不能丢。"""
        geo = from_json_file(CASES / "case2_mask" / "extracted.json")
        full = scan(geo, cfg=cfg).to_dict()
        det = scan(geo, cfg=cfg).to_dict(deterministic=True)

        assert full["violations"] == det["violations"]
        assert full["summary"]["by_rule"] == det["summary"]["by_rule"]
        assert full["geometry"] == det["geometry"]

    def test_cli_flag_wired(self, tmp_path):
        """--deterministic 必须真的接到 CLI 上并写出无 elapsed_ms 的 JSON。"""
        out = tmp_path / "cli"
        rc = main([
            "scan",
            "--geometry", str(CASES / "case1_clearance" / "extracted.json"),
            "--out", str(out), "--quiet", "--deterministic",
        ])
        assert rc == 1  # case1 有 fatal
        data = json.loads((out / "violations.json").read_text(encoding="utf-8"))
        assert "elapsed_ms" not in data["summary"]


# ------------------------------------------------------------ 规则覆盖度披露
class TestCoverage:
    def test_all_rules_registered(self):
        # 12 条 = 原 11 条 + clearance_track（补 WIDEN_TRACE 安全缺口）
        assert len(available_rules()) == 12

    def test_clearance_track_registered(self):
        """走线间距规则必须存在，否则加宽走线的修复无法被复扫验收。"""
        ids = {r["id"] for r in available_rules()}
        assert "clearance_track" in ids

    def test_rich_input_covers_more(self, capsys):
        """case2 带 paste_ratio，应比 case3 多覆盖 paste_aperture。"""
        cmd_coverage(_ns(CASES / "case2_mask" / "extracted.json"))
        rich = capsys.readouterr().out

        cmd_coverage(_ns(CASES / "case3_baseline" / "extracted.json"))
        lean = capsys.readouterr().out

        assert "paste_aperture" in rich
        # case3 没有 paste_ratio，应被列为缺依赖
        assert "paste_aperture" in lean
        assert "缺依赖数据" in lean

    def test_missing_fields_reported_not_silent(self, capsys):
        """缺字段的规则必须显式列出，不能被静默跳过。"""
        cmd_coverage(_ns(CASES / "case3_baseline" / "extracted.json"))
        out = capsys.readouterr().out

        # case3 无 is_panel / vcut_enabled / paste_ratio → 3 条规则应被标为未查
        assert "panel_spacing" in out
        assert "vcut_margin" in out
        assert "不是通过，是没查" in out

def _ns(snapshot: Path):
    """构造一个够用的 Namespace。"""
    from types import SimpleNamespace

    return SimpleNamespace(geometry=str(snapshot), project=None, exe=None)
