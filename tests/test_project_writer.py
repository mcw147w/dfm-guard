"""DFM 修复写回工程（copy-first 安全子集 + 官方 format validate）测试。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from dfm_agent.__main__ import main
from dfm_agent.epcb2 import _parse_lines
from dfm_agent.models import Fix, FixAction
from dfm_agent.project_writer import (
    ProjectWriteError,
    patch_epcb2_fixes,
    write_fixes_to_project,
)

MIL_PER_MM = 1.0 / 0.0254

SAMPLE_EPCB2 = "\n".join([
    '{"type":"DOCHEAD"}||{"docType":"PCB"}|',
    '{"type":"LINE","id":"TRK_1"}||{"layerId":1,"netName":"VCC","startX":0,"startY":0,"endX":200,"endY":0,"width":3.1496}|',
    '{"type":"VIA","id":"VIA_1"}||{"netName":"GND","centerX":400,"centerY":300,"holeDiameter":11.811,"viaDiameter":18.1102}|',
    '{"type":"PAD","id":"PAD_FREE_1"}||{"layerId":1,"netName":"SIG","centerX":100,"centerY":100,"defaultPad":{"width":40,"height":40}}|',
    '{"type":"PANELIZE","id":"PANELIZE"}||{"on":true,"row":2,"column":2,"rowSpacing":39.37,"columnSpacing":39.37}|',
])


def _make_sample_project(tmp_path: Path) -> Path:
    root = tmp_path / "src_proj"
    (root / "pcb").mkdir(parents=True)
    eprj = root / "demo.eprj3"
    eprj.write_text('{"name":"demo","format":"folder"}', encoding="utf-8")
    (root / "pcb" / "PCB1.epcb2").write_text(
        SAMPLE_EPCB2, encoding="utf-8", newline="\n"
    )
    return eprj


def _by_id(epcb2: Path) -> dict[str, dict]:
    recs = _parse_lines(epcb2.read_text(encoding="utf-8"))
    return {str(h.get("id")): b for h, b in recs if h.get("id")}


class TestProjectWriter:
    def test_copy_first_and_lf_preserved(self, tmp_path):
        src = _make_sample_project(tmp_path)
        out = tmp_path / "fixed_proj"
        fixes = [
            Fix("V1", FixAction.WIDEN_TRACE, "TRK_1", {"new_width": 0.12}, "widen"),
            Fix("V2", FixAction.RESIZE_VIA, "VIA_1", {"new_pad": 0.55}, "resize"),
            Fix("V3", FixAction.MOVE_COMPONENT, "VIA_1", {"dx": 0.20, "dy": -0.10}, "move via"),
            Fix("V4", FixAction.MOVE_PAD, "PAD_FREE_1", {"dx": 0.50, "dy": 0.25}, "move pad"),
            Fix("V5", FixAction.INCREASE_PANEL_SPACING, "BOARD", {"new_spacing": 1.60}, "spacing"),
            # 模拟封装库内部焊盘（不在顶层 PAD 记录中）-> 应诚实归入 deferred
            Fix("V6", FixAction.MOVE_PAD, "LIB_U1_PAD3", {"dx": 0.05, "dy": 0.0}, "footprint pad"),
        ]

        res = write_fixes_to_project(src, out, fixes)
        assert res.project_path.exists()
        assert len(res.written) == 5
        assert len(res.deferred) == 1
        assert res.deferred[0].fix.target == "LIB_U1_PAD3"
        assert "LIB_Footprint" in res.deferred[0].reason

        # 原工程字节未动
        orig_map = _by_id(src.parent / "pcb" / "PCB1.epcb2")
        assert orig_map["TRK_1"]["width"] == pytest.approx(3.1496, abs=1e-4)

        # 副本已精确更新（单位 mil）且保持纯 LF
        gen_epcb = out / "pcb" / "PCB1.epcb2"
        assert b"\r\n" not in gen_epcb.read_bytes()
        gen_map = _by_id(gen_epcb)
        assert gen_map["TRK_1"]["width"] == pytest.approx(0.12 * MIL_PER_MM, abs=1e-3)
        assert gen_map["VIA_1"]["viaDiameter"] == pytest.approx(0.55 * MIL_PER_MM, abs=1e-3)
        assert gen_map["VIA_1"]["centerX"] == pytest.approx(400 + 0.20 * MIL_PER_MM, abs=1e-3)
        assert gen_map["VIA_1"]["centerY"] == pytest.approx(300 - 0.10 * MIL_PER_MM, abs=1e-3)
        assert gen_map["PAD_FREE_1"]["centerX"] == pytest.approx(100 + 0.50 * MIL_PER_MM, abs=1e-3)
        assert gen_map["PANELIZE"]["rowSpacing"] == pytest.approx(1.60 * MIL_PER_MM, abs=1e-2)

    def test_existing_target_requires_overwrite(self, tmp_path):
        src = _make_sample_project(tmp_path)
        out = tmp_path / "fixed_proj"
        out.mkdir()
        with pytest.raises(ProjectWriteError, match="已存在"):
            write_fixes_to_project(src, out, [])
        res = write_fixes_to_project(src, out, [], overwrite=True)
        assert res.project_path.exists()

    def test_cli_scan_apply_write_project(self, tmp_path, capsys):
        src = _make_sample_project(tmp_path)
        snap = tmp_path / "snap.json"
        snap.write_text(
            json.dumps({
                "board": {"width": 20.0, "height": 20.0, "layer_stack": ["L1", "L2"]},
                "pads": [],
                "vias": [{"id": "VIA_1", "net": "GND", "x": 10.0, "y": 7.5, "drill": 0.30, "pad": 0.46}],
                "tracks": [{"id": "TRK_1", "net": "VCC", "width": 0.08, "pts": [[1.0, 5.0], [6.0, 5.0]], "layer": "top"}],
                "silks": [],
                "nets": {"GND": 1, "VCC": 1},
            }),
            encoding="utf-8",
        )
        out_rep = tmp_path / "rep"
        out_proj = tmp_path / "out_proj"
        rc = main([
            "scan",
            "--geometry", str(snap),
            "--apply",
            "--source-project", str(src),
            "--write-project", str(out_proj),
            "--out", str(out_rep),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["writeback"]["written_count"] == 2
        assert (out_proj / "pcb" / "PCB1.epcb2").exists()


REFERENCE = (
    Path(__file__).resolve().parents[1]
    / ".cowork-temp/reference/using-easyeda-cli-to-design-pcb-with-ai-main"
    / "board/rev3-4layer"
)


@pytest.mark.skipif(not REFERENCE.exists(), reason="官方参考板未落盘")
def test_writeback_passes_official_format_validate(tmp_path):
    """在真实官方 4 层参考板上写回过孔外径微调，验证官方 format validate 零新增错误。"""
    from dfm_agent.validate import compare

    src = REFERENCE / "prompt-badge-4layer.eprj3"
    out = tmp_path / "official_fixed"
    fixes = [
        Fix(
            "V_TEST",
            FixAction.RESIZE_VIA,
            "f089b4f6b702e8a4",
            {"new_pad": 0.55},
            "via annular ring test",
        )
    ]
    wb = write_fixes_to_project(src, out, fixes)
    assert len(wb.written) == 1
    assert b"\r\n" not in wb.epcb2_files[0].read_bytes()

    orig_epcb = next(REFERENCE.rglob("*.epcb2"))
    cmp_res = compare(orig_epcb, wb.epcb2_files[0])
    if cmp_res.available:
        assert cmp_res.clean, cmp_res.summary()
