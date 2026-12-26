"""多板混拼实体工程合并器测试（含 3 块真实开源 .eprj3 官方 format validate 验证）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dfm_agent.epcb2 import _parse_lines, parse_epcb2
from dfm_agent.multi_panel_project import (
    MultiPanelGenError,
    generate_multi_panel_project,
    load_source_board,
)
from dfm_agent.panelize import CutType
from dfm_agent.validate import compare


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
    def test_explicit_subboard_wins_over_larger_sibling(self, tmp_path):
        project = _make_mini_board(tmp_path, "dual", 1000, 1000)
        other = _make_mini_board(tmp_path, "other", 2000, 1000)
        pcb = project.parent / "pcb"
        selected = pcb / "PCB2.epcb2"
        selected.write_bytes((other.parent / "pcb/PCB1.epcb2").read_bytes())
        with (pcb / "PCB1.epcb2").open("ab") as f:
            f.write(b"\n" * 100)
        assert load_source_board(project).width_mm == pytest.approx(25.4)
        board = load_source_board(selected)
        assert board.width_mm == pytest.approx(50.8) and board.epcb2_path == selected
        assert board.project_path == project.parent
        with pytest.raises(MultiPanelGenError, match="重叠"):
            generate_multi_panel_project([board], project.parent / "out")
        with pytest.raises(MultiPanelGenError, match="名称重复"):
            generate_multi_panel_project([board, board], tmp_path / "out")
        with pytest.raises(MultiPanelGenError, match="4mm"):
            generate_multi_panel_project([board], tmp_path / "out", rail=3.5, cfg={"min_panel_rail_mm": 4})
        assert not (tmp_path / "out").exists()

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

    def test_edge_copper_conflict_mapped_to_multi_panel_svg(self, tmp_path):
        """子板边缘 <0.40mm 焊盘冲突必须联动标红/橙到混拼 SVG 与 edge_conflicts 中。"""
        from dfm_agent.multi_panel import render_multi_panel_html

        root = tmp_path / "EdgeBoard"
        (root / "pcb").mkdir(parents=True)
        eprj = root / "EdgeBoard.eprj3"
        eprj.write_text('{"name":"EdgeBoard","format":"folder"}', encoding="utf-8")
        # 板宽 1574.8mil (40mm), 高 1181.1mil (30mm)，左边缘放一颗距边 0.25mm 的独立焊盘
        # centerX = 29.5276mil (0.75mm), width = 39.3701mil (1.0mm) -> 左边距 0.25mm
        lines = [
            '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"u_edge"}',
            '{"type":"LAYER","ticket":2,"id":"L1"}||{"layerId":1,"layerType":"TOP"}',
            '{"type":"LAYER","ticket":3,"id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}',
            '{"type":"POLY","ticket":4,"id":"ol"}||{"layerId":11,"path":["R",0,0,1574.8,1181.1,0,0]}',
            '{"type":"PAD","ticket":5,"id":"P_EDGE"}||{"layerId":1,"netName":"GND","centerX":29.5276,"centerY":590.55,"defaultPad":{"width":39.3701,"height":39.3701}}',
            '{"type":"PANELIZE","ticket":6,"id":"PANELIZE"}||{"on":false,"row":1,"column":1}',
        ]
        (root / "pcb" / "PCB1.epcb2").write_text("|\n".join(lines), encoding="utf-8", newline="\n")

        b1 = load_source_board(eprj, name="EdgeBoard")
        b2 = load_source_board(_make_mini_board(tmp_path, "CleanB", 1181.1, 787.4), name="CleanB")
        res = generate_multi_panel_project(
            [b1, b2], tmp_path / "mix_edge",
            max_w=100.0, max_h=100.0, rail=5.0, spacing=0.0, cut=CutType.VCUT,
        )
        assert len(res.packing.edge_conflicts) >= 1
        assert res.packing.edge_conflicts[0]["object_id"] == "P_EDGE"
        assert res.packing.recommended_cut == "stamp"
        html_txt = render_multi_panel_html(res.packing)
        assert 'class="layer-dfm"' in html_txt
        assert "hide-dfm" in html_txt


def test_preserve_empty_records_and_remap_structured_net_ids(tmp_path):
    boards = []
    for name in ("DemoA", "DemoB"):
        project = _make_mini_board(tmp_path, name, 1200, 850)
        pcb = project.parent / "pcb/PCB1.epcb2"
        with pcb.open("a", encoding="utf-8", newline="\n") as f:
            for ticket, (kind, key, payload) in enumerate([
                ("RULE_SELECTOR", ["NET", ""], ""),
                ("PRIMITIVE", "EXPLICIT", "{}"),
                ("NET", "VCC", '{"retLine":true}'),
                ("NET", "", ""),
            ], 9):
                head = {"type": kind, "ticket": ticket, "id": json.dumps([kind, key])}
                f.write("|\n" + json.dumps(head) + "||" + payload)
            f.write("|")
        boards.append(load_source_board(project))
    merged = generate_multi_panel_project(boards, tmp_path / "mixed")
    records = []
    for line in merged.epcb2_path.read_text(encoding="utf-8").splitlines():
        head, raw = line.removesuffix("|").split("||", 1)
        records.append((json.loads(head), raw))
    assert [r for h, r in records if h["type"] == "RULE_SELECTOR"] == [""]
    assert [r for h, r in records if h["type"] == "PRIMITIVE"] == ["{}"]
    nets = [(json.loads(h["id"]), r) for h, r in records if h["type"] == "NET"]
    assert len(nets) == 3 and (["NET", ""], "") in nets
    assert {k[1] for k, r in nets if r} == {"B1_VCC", "B2_VCC"}
    assert {json.loads(r)["padNet"] for h, r in records if h["type"] == "PAD_NET"} == {"B1_VCC", "B2_VCC"}


REAL_BOARDS = Path(__file__).resolve().parents[1] / ".cowork-temp" / "real_boards"


@pytest.mark.skipif(
    not all((REAL_BOARDS / name).exists() for name in ("industrial_dualldo", "blink_baseline")),
    reason="多块真实开源 .eprj3 样本未落盘",
)
def test_real_three_boards_merge_passes_official_format_validate(tmp_path, official_cli):
    """在 3 块不同作者的真实开源 .eprj3 工程上实测合并，并经官方 format validate 校验 0 error、0 新错误码。"""
    sources = [
        load_source_board(Path(__file__).resolve().parents[1] / "third_party/aidileide/_fixtures/breath555-clean", name="Breath555"),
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

    check = compare(sources[0].epcb2_path, res.epcb2_path)
    assert check.passed, check.summary()
