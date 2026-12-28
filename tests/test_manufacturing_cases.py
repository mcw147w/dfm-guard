"""自制夹具的 copy-first 闭环，无官方工具、网络或外部板。"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import manufacturing_cases as cases
from dfm_agent import Point, load_config, scan
from dfm_agent.epcb2 import StaticResult, to_geometry_dict
from dfm_agent.extractor import ExtractError, from_dict


def test_copy_refuse_and_panel_roundtrip(tmp_path):
    out = tmp_path / "cases"
    report = cases.run_cases(out)
    assert report["official_validation"] == "not_run"
    a, b, c = report["cases"].values()
    for name, item in report["cases"].items():
        assert item["input_sha256"] == item["final_input_sha256"]
        actual = json.loads((out / name / "after.json").read_bytes())
        assert actual["summary"]["total"] == item["after"]["total"]
    assert a["before"]["fatal"] == 1 and a["after"]["total"] == 0
    assert set(a["changed_fields"]) == {"width"}
    assert b["after"]["fatal"] == 1 and b["applied"] == [] and not (out / "B/copy").exists()
    assert b["hotspot"]["location"] == {"x": 12.675, "y": 12.4}
    assert "禁止自动" in b["manual"] and "V3_3" in b["manual"] and "连通性" in b["manual"]
    assert c["after"]["total"] == 0 and c["panel_mm"] == [90, 100] and c["per_panel"] == 6
    with pytest.raises(FileExistsError):
        cases.run_cases(out)


def test_no_unsafe_vcut_write(tmp_path):
    project = cases._fixture(tmp_path / "source", "C")
    geo, _ = cases._read(project.parent / cases.PCB)
    with pytest.raises(ValueError, match="拒绝写回"):
        cases._grid(geo, load_config(), thickness=0.4)
    geo.tracks[0].pts[0] = Point(0.1, 10)
    with pytest.raises(ValueError, match="拒绝写回"):
        cases._grid(geo, load_config())


def test_unexpected_second_change_blocks_evidence(tmp_path, monkeypatch):
    real_write = cases.write_fixes_to_project

    def faulty_writer(*args, **kwargs):
        written = real_write(*args, **kwargs)
        path = written.target_epcb2
        path.write_bytes(path.read_bytes().replace(b'"on": false', b'"on": true'))
        return written

    monkeypatch.setattr(cases, "write_fixes_to_project", faulty_writer)
    dest = tmp_path / "bad"
    with pytest.raises(ValueError, match="只改写一条"):
        cases.run_cases(dest)
    assert not (dest / "summary.json").exists()


@pytest.mark.parametrize("cols,rows,rail_x,rail_y,expected,limit", [
    (2, 2, 0, 0, (80, 60), 70), (2, 2, 0, 5, (80, 70), None),
    (2, 2, 5, 0, (90, 60), 70), (11, 3, 17.5, 0, (475, 90), None),
    (12, 3, 0, 0, (480, 90), 475),
])
def test_array_size_preserves_local_cut_lines(cols, rows, rail_x, rail_y, expected, limit):
    panel = {"on": True, "row": rows, "column": cols,
             "horizontalSize": {"on": bool(rail_y), "sideHeight": rail_y / 0.0254 if rail_y else 500},
             "verticalSize": {"on": bool(rail_x), "sideHeight": rail_x / 0.0254 if rail_x else 500}}
    geo = from_dict(to_geometry_dict(StaticResult(True, 40, 30, panelize=panel)))
    assert geo.board.vcut_panel_mm == expected
    assert (geo.board.width, geo.board.height) == (40, 30)
    assert geo.board.vcut_lines == [["v", 0], ["v", 40], ["h", 0], ["h", 30]]
    result = scan(geo, only=["vcut_margin"])
    assert [v.limit for v in result.violations] == ([] if limit is None else [limit])
    assert result.fatal_count == int(limit is not None)


@pytest.mark.parametrize("bad", [[40], [40, True], [0, 30], [40, float("nan")], [39, 60]])
def test_invalid_array_size_cannot_bypass_gate(bad):
    with pytest.raises(ExtractError):
        from_dict({"board": {"width": 40, "height": 30, "vcut_panel_mm": bad}})


def test_mixed_gap_is_not_a_zero_spacing_array():
    panel = {"on": True, "row": 3, "column": 2, "rowSpacing": 60, "columnSpacing": 0}
    geo = from_dict(to_geometry_dict(StaticResult(True, 40, 30, panelize=panel)))
    assert not geo.board.vcut_enabled and geo.board.unit_spacing == 0
    assert scan(geo).by_rule() == {"panel_spacing": 1}


@pytest.mark.parametrize("rail", [None, -1, float("inf"), "wrong"])
def test_invalid_rail_rejected(rail):
    panel = {"on": True, "row": 3, "column": 2, "verticalSize": {"on": True, "sideHeight": rail}}
    with pytest.raises(ValueError, match="工艺边"):
        to_geometry_dict(StaticResult(True, 40, 30, panelize=panel))
