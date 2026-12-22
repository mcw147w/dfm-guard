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


def _make_project(tmp_path: Path, name: str = "demo.eprj3") -> Path:
    """造一个最小可测工程：.eprj3 + pcb/*.epcb2。"""
    root = tmp_path / "proj"
    (root / "pcb").mkdir(parents=True)
    (root / name).write_text('{"name":"demo","format":"folder"}',
                             encoding="utf-8")
    (root / "pcb" / "PCB1.epcb2").write_text(MINI_EPCB2, encoding="utf-8")
    return root / name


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
        src = _make_project(tmp_path)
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
        pcb.write_text(MINI_EPCB2.replace('"type":"PANELIZE"', '"type": "PANELIZE"'), encoding="utf-8")
        generate_panel_project(src, out, grid, spec)
        result = _panelize_records(out / "pcb/PCB1.epcb2")[0]
        assert result["row"] * result["column"] == grid.total

    def test_generates_copy_not_original(self, tmp_path):
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False, max_w=250, max_h=250, rail=5, spacing=0,
                         cut=CutType.VCUT)
        res = solve_grid(96.52, 49.53, spec)
        out = tmp_path / "panel_out"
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
        src = _make_project(tmp_path)
        spec = PanelSpec(allow_rotate=False, spacing=1.6, cut=CutType.STAMP)
        res = solve_grid(40, 30, spec)
        out = tmp_path / "panel_out"
        generate_panel_project(src, out, res, spec)
        recs = _panelize_records(out / "pcb" / "PCB1.epcb2")
        assert recs[0]["horizontalStamp"]["on"] is True
        assert recs[0]["rowSpacing"] == pytest.approx(1.6 * 39.3701, abs=0.01)
