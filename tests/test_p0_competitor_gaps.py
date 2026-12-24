"""P0 竞品短板补齐专项测试：
1. scan --baseline --fail-on new + SARIF v2.1.0 suppressions（存量首跑绿、新增精准红）
2. 真板多动作写回（WIDEN_TRACE + NARROW_TRACE + SHIFT_SILK + RESIZE_VIA >= 4 类动作真实落盘）
3. fix_report.html 可交互板面叠加定位报告生成校验
4. 工艺参考包 ZIP manifest.json 诚实边界标注与 SHA-256 完整性校验
"""

from __future__ import annotations

import hashlib
import json
import zipfile

from dfm_agent.__main__ import main
from dfm_agent.cad_export import export_single_fab_package_zip
from dfm_agent.panelize import CutType, PanelSpec, solve_grid


class TestBaselineGateAndSarifSuppression:
    """存量违例抑制：旧仓库首跑绿，改坏一处精准红一条，SARIF 正确输出 suppressions。"""

    def test_baseline_suppresses_legacy_and_fails_only_on_new(self, tmp_path, capsys):
        base_board = {
            "board": {"width": 30.0, "height": 30.0},
            "pads": [
                {"id": "P1", "net": "N1", "x": 10.0, "y": 10.0, "w": 0.6, "h": 0.6},
                {"id": "P2", "net": "N2", "x": 10.68, "y": 10.0, "w": 0.6, "h": 0.6},
            ],
            "tracks": [],
            "vias": [],
            "silks": [],
        }
        b_json = tmp_path / "legacy.json"
        b_json.write_text(json.dumps(base_board), encoding="utf-8")
        bl_file = tmp_path / ".dfm-baseline.json"

        # 1. 保存存量基线
        assert main(["baseline", "save", "--geometry", str(b_json), "--out", str(bl_file)]) == 0
        capsys.readouterr()

        # 2. 相同旧板带 --baseline --fail-on new -> 退出码 0（全绿）且 SARIF 带 suppressions
        sarif1 = tmp_path / "legacy.sarif"
        rc1 = main([
            "scan", "--geometry", str(b_json),
            "--baseline", str(bl_file),
            "--fail-on", "new",
            "--sarif", str(sarif1),
            "--out", str(tmp_path / "out1"),
            "--json",
        ])
        out1 = json.loads(capsys.readouterr().out)
        assert rc1 == 0
        assert out1["baseline_gate"]["suppressed"] >= 1
        assert out1["baseline_gate"]["new_total"] == 0
        s1 = json.loads(sarif1.read_text(encoding="utf-8"))
        assert len(s1["runs"][0]["results"]) >= 1
        assert all("suppressions" in r for r in s1["runs"][0]["results"])

        # 3. 注入 1 条新违例（窄走线）-> 退出码 1（精准红）且仅新违例无 suppression
        mutated = json.loads(b_json.read_text(encoding="utf-8"))
        mutated["tracks"].append({
            "id": "T_NEW_BAD", "net": "VCC", "width": 0.08,
            "pts": [[2.0, 20.0], [10.0, 20.0]], "layer": "top",
        })
        m_json = tmp_path / "mutated.json"
        m_json.write_text(json.dumps(mutated), encoding="utf-8")
        sarif2 = tmp_path / "mutated.sarif"
        rc2 = main([
            "scan", "--geometry", str(m_json),
            "--baseline", str(bl_file),
            "--fail-on", "new",
            "--sarif", str(sarif2),
            "--out", str(tmp_path / "out2"),
            "--json",
        ])
        out2 = json.loads(capsys.readouterr().out)
        assert rc2 == 1
        assert out2["baseline_gate"]["new_total"] == 1
        assert out2["baseline_gate"]["new_fatal"] == 1
        s2 = json.loads(sarif2.read_text(encoding="utf-8"))
        unsuppressed = [r for r in s2["runs"][0]["results"] if "suppressions" not in r]
        assert len(unsuppressed) == 1
        assert unsuppressed[0]["ruleId"] == "trace_width"


class TestMultiActionProjectWritebackAndFixReport:
    """真工程多类动作落盘写回（>=4 类）+ 可交互板面定位报告 fix_report.html。"""

    def test_four_distinct_writeback_actions_and_interactive_html(self, tmp_path, capsys, simulated_format_pass):
        proj = tmp_path / "multi_act_proj"
        (proj / "pcb").mkdir(parents=True)
        eprj = proj / "board.eprj3"
        eprj.write_text('{"name":"multi"}\n', encoding="utf-8")
        # 4 类独立违例（彼此间距充足互不干扰）：
        # 1) TRK_NARROW: 宽 3.1496 mil (0.08mm < 0.10mm) -> WIDEN_TRACE
        # 2) TRK_W1 / TRK_W2: 宽 10 mil (0.254mm)，中心距 12 mil (0.3048mm) -> 边距 0.0508mm < 0.10mm -> NARROW_TRACE
        # 3) VIA_SMALL: 孔 11.811 mil (0.30mm), 盘 14.1732 mil (0.36mm -> 环宽 0.03mm < 0.05mm) -> RESIZE_VIA
        # 4) SILK_R1 压在独立焊盘 PAD_1 上 -> SHIFT_SILK
        lines = [
            '{"type":"DOCHEAD","id":"H1"}||{"docType":"PCB"}|',
            '{"type":"LAYER","id":"[1,1]"}||{"layerId":1,"layerType":"TOP"}|',
            '{"type":"LAYER","id":"[1,2]"}||{"layerId":2,"layerType":"BOTTOM"}|',
            '{"type":"LAYER","id":"[1,3]"}||{"layerId":3,"layerType":"TOP_SILK"}|',
            '{"type":"LAYER","id":"[1,11]"}||{"layerId":11,"layerType":"OUTLINE"}|',
            '{"type":"POLY","id":"OUT1"}||{"layerId":11,"path":["R",0,0,2000,2000]}|',
            '{"type":"LINE","id":"TRK_NARROW"}||{"layerId":1,"netName":"N1","width":3.1496,"startX":200,"startY":200,"endX":600,"endY":200}|',
            '{"type":"LINE","id":"TRK_W1"}||{"layerId":1,"netName":"N2","width":10.0,"startX":200,"startY":600,"endX":600,"endY":600}|',
            '{"type":"LINE","id":"TRK_W2"}||{"layerId":1,"netName":"N3","width":10.0,"startX":200,"startY":612,"endX":600,"endY":612}|',
            '{"type":"VIA","id":"VIA_SMALL"}||{"netName":"GND","centerX":1000,"centerY":1000,"holeDiameter":11.811,"viaDiameter":14.1732}|',
            '{"type":"PAD","id":"PAD_1"}||{"layerId":1,"netName":"SIG","centerX":1500,"centerY":1500,"defaultPad":{"width":40,"height":40}}|',
            '{"type":"STRING","id":"SILK_R1"}||{"layerId":3,"x":1500,"y":1500,"text":"R1","fontSize":40}|',
        ]
        (proj / "pcb" / "PCB1.epcb2").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

        out_dir = tmp_path / "fixed_out"
        rc = main(["fix", "--project", str(eprj), "--out", str(out_dir), "--json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)

        written_actions = {w["action"] for w in payload["writeback"]["written"]}
        assert {"widen_trace", "narrow_trace", "resize_via", "shift_silk"}.issubset(written_actions)
        assert payload["disk_rescan_diff"]["verdict"] == "improved_clean"
        assert payload["disk_rescan_diff"]["summary"]["after"]["fatal"] == 0

        # 校验可交互板面定位报告 fix_report.html
        fr = out_dir / "fix_report.html"
        assert fr.exists()
        html_txt = fr.read_text(encoding="utf-8")
        assert 'id="board-svg"' in html_txt
        assert "selectRow(" in html_txt
        assert "applyFilter()" in html_txt


class TestCraftReferencePackManifest:
    """工艺参考包 ZIP 诚实标注 pack_type 且附完整 SHA-256 校验和。"""

    def test_zip_manifest_has_honest_pack_type_and_sha256(self, tmp_path):
        spec = PanelSpec(max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT)
        res = solve_grid(40.0, 30.0, spec)
        zp = export_single_fab_package_zip(res, spec, 40.0, 30.0, tmp_path / "craft_ref.zip")
        with zipfile.ZipFile(zp) as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            assert manifest["pack_type"] == "craft_reference_pack"
            assert manifest["contains_copper_gerber"] is False
            assert "sha256" in manifest
            for fname, digest in manifest["sha256"].items():
                assert hashlib.sha256(zf.read(fname)).hexdigest() == digest
