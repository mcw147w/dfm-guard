"""拼板工程生成测试（copy-first + PANELIZE 写入）。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from dfm_agent.epcb2 import _parse_lines
from dfm_agent.panel_project import (
    PanelGenError,
    generate_panel_project,
    patch_panelize,
)
from dfm_agent.panelize import CutType, PanelSpec, solve_grid

_DOCHEAD = '{"type":"DOCHEAD"}||{"docType":"PCB"}|'
_PANELIZE_OFF = (
    '{"type":"PANELIZE","ticket":1,"id":"PANELIZE"}||'
    '{"on":false,"row":1,"column":1,"rowSpacing":0,"columnSpacing":0,'
    '"onlyOutline":true,'
    '"horizontalStamp":{"on":false,"center_percent":null},'
    '"verticalStamp":{"on":false,"center_percent":null},'
    '"horizontalSize":{"direction":0,"on":false,"sideHeight":236.2205},'
    '"verticalSize":{"direction":1,"on":false,"sideHeight":236.2205}}|'
)
MINI_EPCB2 = "\n".join([_DOCHEAD, _PANELIZE_OFF])


def _make_project(tmp_path: Path, name: str = "demo.eprj3", size=(96.52, 49.53)) -> Path:
    """造一个最小可测工程：.eprj3 + pcb/*.epcb2。"""
    root = tmp_path / "proj"
    (root / "pcb").mkdir(parents=True)
    (root / name).write_text('{"name":"demo","format":"folder"}',
                             encoding="utf-8")
    outline = {"layerId": 11, "path": ["R", 0, 0, size[0] / 0.0254, size[1] / 0.0254]}
    board = (MINI_EPCB2 + '\n{"type":"LAYER"}||{"layerId":11,"layerType":"OUTLINE"}|\n'
             + '{"type":"POLY","id":"frame"}||' + json.dumps(outline) + "|")
    (root / "pcb" / "PCB1.epcb2").write_text(board, encoding="utf-8")
    return root / name


@pytest.mark.parametrize("fault", ["duplicate", "malformed", "encoding", "incomplete", "missing"])
def test_invalid_panel_record_preserves_prior_output(tmp_path, fault):
    src = _make_project(tmp_path)
    pcb = src.parent / "pcb" / "PCB1.epcb2"
    contents = pcb.read_bytes()
    if fault == "missing":
        contents = contents.replace(b'"PANELIZE"', b'"OTHER"')
    else:
        contents += b"\n" + {
            "duplicate": _PANELIZE_OFF.encode(),
            "malformed": b'{"type":"PANELIZE"}||{|',
            "encoding": b"\xff",
            "incomplete": b'{"type":"PANELIZE"}||null|',
        }[fault]
    pcb.write_bytes(contents)
    old = tmp_path / "prior"
    old.mkdir()
    sentinel = old / "keep"
    sentinel.write_text("previous", encoding="utf-8")
    spec = PanelSpec(allow_rotate=False)
    with pytest.raises(PanelGenError):
        generate_panel_project(src, old, solve_grid(96.52, 49.53, spec), spec, overwrite=True)
    assert sentinel.read_text(encoding="utf-8") == "previous" and pcb.read_bytes() == contents


@pytest.mark.parametrize("fault", ["wrong_cell", "wrong_panel", "wrong_total", "missing_frame",
                                    "undersize", "thin", "oversize", "nonfinite", "stamp_spacing",
                                    "vcut_spacing", "ambiguous_route", "edge_copper"])
def test_actual_grid_checked_before_copy(tmp_path, fault):
    src = _make_project(tmp_path, size=(40, 30))
    pcb = src.parent / "pcb" / "PCB1.epcb2"
    out = tmp_path / "out"
    spec = PanelSpec(allow_rotate=False, max_w=100, max_h=100)
    thickness = 1.6
    if fault == "undersize":
        spec.max_h = 50
    if fault == "thin":
        thickness = 0.5
    if fault == "oversize":
        spec.max_w, thickness = 200, 0.6
    if fault == "nonfinite":
        thickness = float("nan")
    if fault == "stamp_spacing":
        spec.cut, spec.spacing = CutType.STAMP, 0.1
    if fault == "vcut_spacing":
        spec.spacing = 1.6
    if fault == "ambiguous_route":
        spec.cut = CutType.NONE
    if fault == "missing_frame":
        pcb.write_text(MINI_EPCB2, encoding="utf-8")
    if fault == "edge_copper":
        with pcb.open("ab") as f:
            f.write(b'\n{"type":"LINE","id":"near"}||{"layerId":1,"netName":"GND",'
                    b'"width":5,"startX":8,"startY":500,"endX":500,"endY":500}|')
    grid = solve_grid(40, 30, spec)
    assert grid.ok
    if fault == "wrong_cell":
        grid.rows[-1].board_w += 1
    if fault == "wrong_panel":
        grid.panel_w += 1
    if fault == "wrong_total":
        grid.total -= 1
    before = pcb.read_bytes()
    with pytest.raises(PanelGenError):
        generate_panel_project(src, out, grid, spec, thickness_mm=thickness)
    assert not out.exists() and pcb.read_bytes() == before


def test_only_main_board_panelize_is_written(tmp_path):
    path = tmp_path / "mixed.epcb2"
    footprint = _DOCHEAD.replace('"PCB"', '"FOOTPRINT"') + "\n" + _PANELIZE_OFF
    src = "\n".join([footprint, MINI_EPCB2, footprint])
    path.write_bytes(src.encode())
    record = {"on": True, "row": 2, "column": 3}
    assert patch_panelize(path, record) == 1
    assert path.read_bytes().count(footprint.encode()) == 2
    assert [p["on"] for p in _panelize_records(path)] == [False, True, False]
    for bad in (footprint, src + "\n" + _DOCHEAD, _DOCHEAD.replace('"PCB"', 'null') + "\n" + _PANELIZE_OFF):
        path.write_bytes(bad.encode())
        with pytest.raises(PanelGenError):
            patch_panelize(path, record)
        assert path.read_bytes() == bad.encode()


def _panelize_records(epcb2: Path) -> list[dict]:
    recs = _parse_lines(epcb2.read_text(encoding="utf-8", errors="replace"))
    return [b for h, b in recs if h.get("type") == "PANELIZE"]


class TestPatchPanelize:
    def test_patches_on_and_grid(self, tmp_path):
        p = tmp_path / "PCB1.epcb2"
        p.write_text(MINI_EPCB2, encoding="utf-8")
        record = {"on": True, "row": 2, "column": 4,
                  "rowSpacing": 0, "columnSpacing": 0}
        n = patch_panelize(p, record)
        assert n == 1
        recs = _panelize_records(p)
        assert recs[0]["on"] is True
        assert recs[0]["row"] == 2
        assert recs[0]["column"] == 4

    def test_preserves_extra_fields(self, tmp_path):
        """原有 center_percent 等附加字段必须保留。"""
        p = tmp_path / "PCB1.epcb2"
        p.write_text(MINI_EPCB2, encoding="utf-8")
        patch_panelize(p, {"on": True, "row": 2, "column": 2,
                           "horizontalStamp": {"on": True}})
        recs = _panelize_records(p)
        hs = recs[0]["horizontalStamp"]
        assert hs.get("on") is True
        # center_percent 来自原记录，应保留
        assert "center_percent" in hs

    def test_no_panelize_raises(self, tmp_path):
        p = tmp_path / "Empty.epcb2"
        p.write_text('{"type":"DOCHEAD"}||{}|', encoding="utf-8")
        with pytest.raises(PanelGenError, match="PANELIZE"):
            patch_panelize(p, {"on": True, "row": 2, "column": 2})

    def test_file_remains_parseable(self, tmp_path):
        """改写后文件必须整体仍可解析（不能破坏其它记录）。"""
        p = tmp_path / "PCB1.epcb2"
        p.write_text(MINI_EPCB2, encoding="utf-8")
        patch_panelize(p, {"on": True, "row": 3, "column": 3})
        recs = _parse_lines(p.read_text(encoding="utf-8"))
        types = {h.get("type") for h, _ in recs}
        assert "DOCHEAD" in types
        assert "PANELIZE" in types


class TestGenerateProject:
    def test_rejects_unrepresentable_grids_before_copy_or_overwrite(self, tmp_path):
        src = _make_project(tmp_path, size=(40, 30))
        out = tmp_path / "panel_out"
        spec = PanelSpec(spacing=1.6, cut=CutType.STAMP)
        mixed = solve_grid(40, 30, spec)
        assert len({row.rotated for row in mixed.rows}) == 2
        with pytest.raises(PanelGenError, match="allow_rotate"):
            generate_panel_project(src, out, mixed, spec)
        assert not out.exists()
        spec.allow_rotate = False
        grid = solve_grid(40, 30, spec)
        with pytest.raises(PanelGenError, match="重叠"):
            generate_panel_project(src, src.parent / "out", grid, spec)
        pcb = src.parent / "pcb" / "PCB1.epcb2"
        pcb.write_text(pcb.read_text(encoding="utf-8").replace('"type":"PANELIZE"', '"type": "PANELIZE"'), encoding="utf-8")
        generate_panel_project(src, out, grid, spec)
        result = _panelize_records(out / "pcb/PCB1.epcb2")[0]
        assert result["row"] * result["column"] == grid.total

    def test_generates_copy_not_original(self, tmp_path, monkeypatch):
        from dfm_agent import server, validate

        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False, max_w=250, max_h=250, rail=5, spacing=0,
                         cut=CutType.VCUT)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel_out"
        with pytest.raises(PanelGenError, match="6mm"):
            generate_panel_project(src, out, res, spec, cfg={"min_panel_rail_mm": 6})
        with monkeypatch.context() as mp:
            mp.setattr(server, "load_config", lambda profile: {"min_panel_rail_mm": 6 if profile == "strict" else 3})
            mp.setattr(validate, "compare", lambda *a: pytest.fail("无效工艺边不得触发格式校验"))
            status, _, raw = server.handle_api_request("POST", "/api/panel-project", {
                "project_path": str(src), "out_dir": str(out), "rail": 5, "profile": "strict",
            })
            assert status == 400 and "6mm" in json.loads(raw)["error"]
        assert not out.exists()
        newproj = generate_panel_project(src, out, res, spec)
        assert newproj.exists()
        # 原工程必须未被改动
        orig = _panelize_records(src.parent / "pcb" / "PCB1.epcb2")
        assert orig[0]["on"] is False

    def test_copy_has_panelize_on(self, tmp_path):
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False, max_w=250, max_h=250, rail=5, spacing=0,
                         cut=CutType.VCUT)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel_out"
        generate_panel_project(src, out, res, spec)
        recs = _panelize_records(out / "pcb" / "PCB1.epcb2")
        assert recs[0]["on"] is True
        assert recs[0]["row"] == len(res.rows)
        assert recs[0]["column"] == res.max_cols

    def test_existing_dir_requires_overwrite(self, tmp_path):
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel_out"
        out.mkdir()
        with pytest.raises(PanelGenError, match="已存在"):
            generate_panel_project(src, out, res, spec)

    def test_overwrite_works(self, tmp_path):
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel_out"
        out.mkdir()
        newproj = generate_panel_project(src, out, res, spec, overwrite=True)
        assert newproj.exists()

    def test_missing_source_raises(self, tmp_path):
        spec = PanelSpec(allow_rotate=False)
        res = solve_grid(96.52, 49.53, spec)
        with pytest.raises(PanelGenError, match="不存在"):
            generate_panel_project(tmp_path / "nope.eprj3",
                                   tmp_path / "out", res, spec)

    def test_infeasible_result_raises(self, tmp_path):
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False, max_w=250, max_h=250)
        res = solve_grid(500, 500, spec)   # 放不下
        assert not res.ok
        with pytest.raises(PanelGenError, match="不可行"):
            generate_panel_project(src, tmp_path / "out", res, spec)

    def test_stamp_mode_writes_stamp_on(self, tmp_path):
        src = _make_project(tmp_path, size=(40, 30))
        spec = PanelSpec(allow_rotate=False, spacing=1.6, cut=CutType.STAMP)
        res = solve_grid(40, 30, spec)
        out = tmp_path / "panel_out"
        generate_panel_project(src, out, res, spec)
        recs = _panelize_records(out / "pcb" / "PCB1.epcb2")
        assert recs[0]["horizontalStamp"]["on"] is True
        assert recs[0]["rowSpacing"] == pytest.approx(1.6 * 39.3701, abs=0.01)
