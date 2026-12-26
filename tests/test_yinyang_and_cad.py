"""测试双面 SMT 阴阳拼（Yin-Yang）与零依赖 CAD/CAM（DXF / Gerber .GKO）导出。"""

from __future__ import annotations

import json

from dfm_agent.__main__ import main
from dfm_agent.cad_export import export_multi_panel_dxf, export_multi_panel_gerber_gko
from dfm_agent.multi_panel import BoardItem, solve_multi_board
from dfm_agent.panelize import CutType, PanelSpec
from dfm_agent.yinyang import render_yin_yang_html, solve_yin_yang


class TestYinYangPanel:
    def test_solve_yin_yang_even_pairs_and_savings(self):
        """阴阳拼必须严格 1:1 TOP/BOTTOM 偶数成对并给出钢网/换线节省。"""
        spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
        yy = solve_yin_yang(42.0, 38.0, spec, thickness_mm=1.6)
        assert yy.ok is True
        assert yy.total_units % 2 == 0
        assert yy.pairs == yy.total_units // 2 >= 1
        tops = sum(1 for s in yy.slots if s.side == "TOP")
        bots = sum(1 for s in yy.slots if s.side == "BOTTOM")
        assert tops == bots == yy.pairs
        assert yy.smt_savings["stencils_saved"] == 1
        assert yy.smt_savings["saving_cny"] == 200.0

    def test_yin_yang_warns_thin_rail_and_renders_html(self):
        spec = PanelSpec(max_w=120.0, max_h=120.0, rail=3.0, spacing=0.0, cut=CutType.VCUT)
        yy = solve_yin_yang(40.0, 30.0, spec, thickness_mm=0.6)
        assert yy.ok is True
        assert [w for w in yy.warnings if "工艺边" in w] == spec.validate(for_smt=True)
        assert any("5mm" in w for w in yy.warnings)
        assert any("0.6mm" in w for w in yy.warnings)
        doc = render_yin_yang_html(yy)
        assert "<svg" in doc
        assert "TOP" in doc and "BOT" in doc

        spec.rail = 5.0
        cfg = {"min_panel_rail_smt_mm": 6}
        custom = solve_yin_yang(40, 30, spec, cfg=cfg)
        rails = [w for w in custom.warnings if "工艺边" in w]
        assert rails == spec.validate(cfg, for_smt=True) and "6mm" in rails[0]
        spec.rail = 4.0
        relaxed = solve_yin_yang(40, 30, spec, cfg={"min_panel_rail_smt_mm": 4})
        assert not any("工艺边" in w for w in relaxed.warnings)

    def test_cli_panelize_yin_yang_json_and_html(self, tmp_path, capsys):
        out_html = tmp_path / "yy.html"
        rc = main([
            "panelize",
            "--geometry", "cases/case1_clearance/extracted.json",
            "--panel-w", "150", "--panel-h", "150",
            "--yin-yang",
            "--html", str(out_html),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["pairs"] >= 1
        assert payload["total_units"] == payload["pairs"] * 2
        assert out_html.exists()


class TestCadCamExport:
    def test_export_r12_dxf_layers_and_entities(self):
        items = [
            BoardItem("MCU", 50.0, 40.0, qty=1),
            BoardItem("KeyPad", 35.0, 20.0, qty=2),
        ]
        res = solve_multi_board(items, max_w=100.0, max_h=100.0, rail=5.0)
        dxf = export_multi_panel_dxf(res)
        assert "AC1009" in dxf
        assert "OUTLINE" in dxf
        assert "SUB_BOARDS" in dxf
        assert "TOOLING" in dxf
        assert "FIDUCIAL" in dxf
        assert "CIRCLE" in dxf
        assert dxf.strip().endswith("EOF")

    def test_export_rs274x_gerber_gko(self):
        items = [
            BoardItem("MCU", 50.0, 40.0, qty=1),
            BoardItem("Sensor", 30.0, 20.0, qty=2),
        ]
        res = solve_multi_board(items, max_w=100.0, max_h=100.0, rail=5.0)
        gko = export_multi_panel_gerber_gko(res)
        assert "%MOMM*%" in gko
        assert "%FSLAX35Y35*%" in gko
        assert "%ADD10C,0.1500*%" in gko
        assert "D03*" not in gko
        assert "G04 Tooling Holes 2.0mm" in gko
        assert gko.strip().endswith("M02*")

    def test_cli_mix_panel_exports_dxf_and_gerber(self, tmp_path, capsys):
        dxf_p = tmp_path / "mix.dxf"
        gko_p = tmp_path / "mix.gko"
        rc = main([
            "mix-panel",
            "--board", "MCU:50x40:1",
            "--board", "KeyPad:35x20:2",
            "--panel-w", "100", "--panel-h", "100",
            "--dxf", str(dxf_p),
            "--gerber", str(gko_p),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["dxf_export"] == str(dxf_p)
        assert payload["gerber_export"] == str(gko_p)
        assert dxf_p.exists() and "EOF" in dxf_p.read_text(encoding="utf-8")
        assert gko_p.exists() and "M02*" in gko_p.read_text(encoding="utf-8")
