"""SKILL.md 与 Agent 调用契约自动化核验测试。

确保外部 AI Agent 按 SKILL.md 调用 dfm-guard 时：
  1. SKILL.md 速查表列出的 12 条规则与代码注册表 100% 对齐（不漏不重）
  2. SUBMIT.md §3.2 规定的三案例严格数字判定契约稳定成立
  3. 新增的 panelize（板边联动 + TOP-3 + SVG）与 scan --write-project 命令在 SKILL.md 中均有据可查且可执行
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from dfm_agent.__main__ import main
from dfm_agent.scanner import available_rules

ROOT = Path(__file__).resolve().parents[1]


class TestSkillContract:
    def test_skill_lists_all_12_registered_rules(self):
        skill_txt = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        registered = {r["id"] for r in available_rules()}
        assert len(registered) == 12
        # 限定在「12 条规则速查」小节内提取表格第一列规则 ID
        sec = skill_txt.split("### 12 条规则速查", 1)[1].split("### 三个内置案例", 1)[0]
        in_table = set(re.findall(r"^\|\s*`([a-z0-9_]+)`\s*\|", sec, flags=re.M))
        assert in_table == registered, f"SKILL.md 规则表差异: {registered ^ in_table}"

    def test_skill_documents_panelize_and_writeback(self):
        skill_txt = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        for keyword in (
            "dfm-guard panelize",
            "--auto-safe",
            "--html",
            "--write-project",
            "dfm_check",
            "top_plans",
        ):
            assert keyword in skill_txt, f"SKILL.md 缺少关键指令说明: {keyword}"

    def test_submit_strict_three_cases_agent_json_contract(self, tmp_path, capsys):
        """按 SUBMIT.md §3.2 的严格数字口径核验 Agent JSON 消费链路。"""
        expected = [
            ("case1_clearance", 4, 3, 1, 0, 1),
            ("case2_mask", 3, 1, 2, 0, 1),
            ("case3_baseline", 0, 0, 0, 0, 0),
        ]
        for case, total, fatal, cost, delay, exit_code in expected:
            out_dir = tmp_path / case
            rc = main([
                "scan",
                "--geometry", str(ROOT / "cases" / case / "extracted.json"),
                "--out", str(out_dir),
                "--deterministic",
                "--json",
            ])
            assert rc == exit_code
            payload = json.loads(capsys.readouterr().out)
            s = payload["summary"]
            assert (s["total"], s["fatal"], s["cost"], s["delay"]) == (
                total, fatal, cost, delay
            )
