"""用官方 format validate 校验生成文件（回归门禁）。

这是本项目唯一能拿到的**官方权威校验**：
  lceda-pro format validate --file <x.epcb2>

兼容模式下要求生成文件格式通过且相对原始文件无新增问题。

已捕获的真实缺陷：
  用 Path.write_text 在 Windows 上会把 \n 转成 \r\n，
  官方校验器报 CRLF_DETECTED —— 改为 newline="\n" 写回后消失。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dfm_agent.panel_project import generate_panel_project
from dfm_agent.panelize import CutType, PanelSpec, solve_grid

from dfm_agent.validate import compare


# 使用仓库内的四层参考板，在干净克隆上也能校验。
REFERENCE = (Path(__file__).resolve().parents[1]
             / "third_party/aidileide/case4-4layer-294part-audit/board")


class TestOfficialValidation:
    def test_generated_panel_adds_no_problems(self, tmp_path, official_cli):
        """核心断言：生成的拼板工程在官方校验下不新增任何问题。"""
        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec(allow_rotate=False, max_w=250, max_h=250, rail=5, spacing=0,
                         cut=CutType.VCUT)
        res = solve_grid(96.52, 49.53, spec)
        assert res.ok

        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        orig_epcb2 = next((REFERENCE).rglob("*.epcb2"))
        gen_epcb2 = next(out.rglob("*.epcb2"))

        check = compare(orig_epcb2, gen_epcb2)
        assert check.passed, check.summary()

    def test_no_crlf_introduced(self, tmp_path):
        """写入不得把 LF 改成 CRLF（官方会报 CRLF_DETECTED）。"""
        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec(allow_rotate=False)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        gen = next(out.rglob("*.epcb2"))
        raw = gen.read_bytes()
        assert b"\r\n" not in raw, "生成文件引入了 CRLF，官方校验会报 CRLF_DETECTED"

    def test_panelize_written_and_parseable(self, tmp_path):
        """PANELIZE 必须写成 on=true 且文件仍可静态解析。"""
        from dfm_agent.epcb2 import _main_pcb_records, _parse_lines

        src = REFERENCE / "prompt-badge-4layer.eprj3"
        spec = PanelSpec(allow_rotate=False, spacing=1.6, cut=CutType.STAMP)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel"
        generate_panel_project(src, out, res, spec)

        gen = next(out.rglob("*.epcb2"))
        recs = _parse_lines(gen.read_text(encoding="utf-8", errors="replace"))
        pane = [b for h, b in _main_pcb_records(recs) if h.get("type") == "PANELIZE"]
        assert len(pane) == 1, "主板应只有一条 PANELIZE 记录"
        assert all(p.get("on") is True for p in pane)
        assert all(p.get("row") == len(res.rows) for p in pane)
