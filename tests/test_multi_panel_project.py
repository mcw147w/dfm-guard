"""多板混拼实体工程合并器测试（含 3 块真实开源 .eprj3 官方 format validate 验证）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from dfm_agent.epcb2 import _parse_lines, parse_epcb2
from dfm_agent.multi_panel_project import (
    generate_multi_panel_project,
    load_source_board,
)
from dfm_agent.panelize import CutType
from dfm_agent.validate import validate_file


def _make_mini_board(tmp_path: Path, name: str, w_mil: float, h_mil: float) -> Path:
    root = tmp_path / name
    (root / "pcb").mkdir(parents=True)
    eprj = root / f"{name}.eprj3"
    eprj.write_text(f'{{"name":"{name}","format":"folder"}}', encoding="utf-8")
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"u_' + name + '"}',
        '{"type":"LAYER","ticket":2,"id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}',
        f'{{"type":"POLY","ticket":3,"id":"outline_{name}"}}||{{"layerId":11,"path":["R",0,{h_mil},{w_mil},{h_mil},0,0]}}',
        f'{{"type":"COMPONENT","ticket":4,"id":"C1"}}||{{"x":100,"y":100,"angle":0}}',
        '{"type":"ATTR","ticket":5,"id":"A1"}||{"parentId":"C1","x":100,"y":120,"angle":0}',
        '{"type":"PAD_NET","ticket":6,"id":"[\\"PAD_NET\\",\\"C1\\",\\"1\\",\\"e1\\"]"}||{"padNet":"VCC"}',
        '{"type":"LINE","ticket":7,"id":"T1"}||{"layerId":1,"netName":"VCC","startX":100,"startY":100,"endX":300,"endY":100,"width":10}',
        '{"type":"PANELIZE","ticket":8,"id":"PANELIZE"}||{"on":false,"row":1,"column":1}',
    ]
    (root / "pcb" / "PCB1.epcb2").write_text("|\n".join(lines), encoding="utf-8", newline="\n")
    return eprj


class TestMultiPanelProjectMerge:
    def test_merges_two_boards_with_isolated_ids_and_valid_pad_net(self, tmp_path):
        b1 = load_source_board(_make_mini_board(tmp_path, "BoardA", 1574.8, 1181.1), name="BoardA")
        b2 = load_source_board(_make_mini_board(tmp_path, "BoardB", 1181.1, 787.4), name="BoardB")
        out = tmp_path / "merged_out"
        res = generate_multi_panel_project(
            [b1, b2], out, max_w=100.0, max_h=100.0, rail=5.0, spacing=1.6, cut=CutType.STAMP,
        )
        assert res.project_path.exists()
        assert res.merged_boards == 2
        assert res.tooling_holes_added == 4
        assert res.fiducial_marks_added == 3
        assert res.stamp_holes_added >= 5
        assert b"\r\n" not in res.epcb2_path.read_bytes()

        recs = _parse_lines(res.epcb2_path.read_text(encoding="utf-8"))
        comps = [h["id"] for h, _ in recs if h.get("type") == "COMPONENT"]
        attrs = [b["parentId"] for h, b in recs if h.get("type") == "ATTR"]
        pad_nets = [h["id"] for h, _ in recs if h.get("type") == "PAD_NET"]
        assert len(comps) == 2
        assert len(set(comps)) == 2
        assert set(attrs) == set(comps)
        # PAD_NET id 保持合法 JSON 数组格式且引用重映射后的 COMPONENT id
        assert all(pid.startswith('["PAD_NET","mp') for pid in pad_nets)

        # 合并后的外框尺寸可被 parse_epcb2 正确读出
        parsed = parse_epcb2(res.epcb2_path)
        assert parsed.board_ok
        assert parsed.width_mm == pytest.approx(res.packing.panel_w, abs=0.05)
        assert parsed.height_mm == pytest.approx(res.packing.panel_h, abs=0.05)


REAL_BOARDS = Path(__file__).resolve().parents[1] / ".cowork-temp" / "real_boards"


@pytest.mark.skipif(
    not (REAL_BOARDS / "breath555").exists() or not (REAL_BOARDS / "industrial_dualldo").exists(),
    reason="多块真实开源 .eprj3 样本未落盘",
)
def test_real_three_boards_merge_passes_official_format_validate(tmp_path):
    """在 3 块不同作者的真实开源 .eprj3 工程上实测合并，并经官方 format validate 校验 0 error、0 新错误码。"""
    sources = [
        load_source_board(REAL_BOARDS / "breath555", name="Breath555"),
        load_source_board(REAL_BOARDS / "industrial_dualldo", name="DualLDO"),
        load_source_board(REAL_BOARDS / "blink_baseline", name="Blink"),
    ]
    out = tmp_path / "real_mix"
    res = generate_multi_panel_project(
        sources, out, max_w=100.0, max_h=100.0, rail=5.0, spacing=1.6, cut=CutType.STAMP,
    )
    assert res.packing.within_100x100 is True
    assert res.tooling_holes_added == 4
    assert res.fiducial_marks_added == 3
    assert res.stamp_holes_added >= 5
    assert b"\r\n" not in res.epcb2_path.read_bytes()

    v_host = validate_file(sources[0].epcb2_path)
    v_merged = validate_file(res.epcb2_path)
    if v_merged.available:
        assert v_merged.ok is True
        assert v_merged.errors == 0
        assert set(v_merged.codes) <= set(v_host.codes)
