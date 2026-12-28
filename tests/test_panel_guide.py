"""Regression cases for actual through-cuts, side transforms and all 18 guide entries."""
import json
import math
from pathlib import Path
from zipfile import ZipFile

import pytest

from dfm_agent.__main__ import main
from dfm_agent.mcp_server import handle_request
from dfm_agent.panel_guide import validate_facts
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, solve_grid
from dfm_agent.yinyang import solve_yin_yang


def facts():
    return dict(vcut_eligible=True, bevel=False, copper_to_cut_mm=0.4, has_holes_or_slots=False,
                frame_closed=True, usb_overhang=False, tooling_count=4, holes_unplated=True,
                tooling_diameter_mm=2, top_marks=3, bottom_marks=3, mark_diameter_mm=1,
                mark_opening_mm=2, mark_edge_mm=3.85, irregular=False, component_edge_mm=6,
                wave_solder=False, special_connector=False, interference=False, large_opening=False)


def statuses(declared, spec=None, w=40, h=30, thickness=1.6):
    spec = spec or PanelSpec(max_w=100, max_h=100, allow_rotate=False)
    result = solve_grid(w, h, spec)
    check = check_panel_dfm(w, h, spec, result, thickness_mm=thickness, panel_facts=declared)
    assert sum(check.guide["counts"].values()) == 18
    assert [i["id"] for i in check.guide["items"]] == [f"P{i:02}" for i in range(1, 19)]
    return {i["id"]: i["status"] for i in check.guide["items"]}


def test_guide_no_unobserved_passes():
    s = statuses({})
    assert s["P01"] == "na" and s["P03"] == "pass" and s["P05"] == "pass"
    assert all(s[k] == "review" for k in ("P04", "P06", "P07", "P10", "P11", "P12", "P18"))
    assert set(statuses(facts()).values()) == {"pass", "na"}


@pytest.mark.parametrize("rule,change,status", [
    ("P02", dict(vcut_eligible=False), "fail"),
    ("P04", dict(bevel=True, bevel_length_mm=49, bevel_outward=True, bevel_clear_of_rails=True), "fail"),
    ("P04", dict(bevel=True, bevel_length_mm=330, bevel_outward=True, bevel_clear_of_rails=True), "pass"),
    ("P04", dict(bevel=True, bevel_length_mm=331, bevel_outward=True, bevel_clear_of_rails=True), "review"),
    ("P06", dict(copper_to_cut_mm=0.399), "fail"),
    ("P07", dict(has_holes_or_slots=True, hole_to_cut_mm=0.99), "advice"),
    ("P10", dict(frame_closed=False), "fail"),
    ("P11", dict(usb_overhang=True, usb_clear=False), "fail"),
    ("P12", dict(bottom_marks=0), "advice"),
    ("P12", dict(mark_edge_mm=3.84), "advice"),
    ("P13", dict(irregular=True), "pass"),
    ("P14", dict(component_edge_mm=3), "na"),
    ("P15", dict(wave_solder=True, component_edge_mm=5), "fail"),
    ("P15", dict(wave_solder=True, component_edge_mm=5.01), "pass"),
    ("P16", dict(special_connector=True, connector_rail_ok=False), "advice"),
    ("P17", dict(interference=True, support_rail_ok=False), "fail"),
    ("P18", dict(large_opening=True, opening_bridged=False), "fail"),
])
def test_guide_physical_boundaries(rule, change, status):
    assert statuses({**facts(), **change})[rule] == status


def test_guide_layout_and_cut():
    s = statuses(dict(irregular=True, component_edge_mm=2.9),
                 PanelSpec(max_w=160, max_h=220, rail=0), w=25, h=20)
    assert s["P01"] == "pass" and s["P09"] == "advice"
    assert s["P12"] == s["P13"] == s["P14"] == "fail"
    assert statuses({}, PanelSpec(max_w=120, max_h=100, spacing=1.6))["P05"] == "fail"
    assert statuses({}, thickness=0.59)["P03"] == "fail"
    stamp = PanelSpec(max_w=95, max_h=95, spacing=1.6, cut=CutType.STAMP)
    for distance, status in [(0.199, "fail"), (0.2, "pass")]:
        s = statuses(dict(copper_to_cut_mm=distance), stamp)
        assert s["P06"] == status and s["P05"] == "pass" and s["P03"] == "na"
    mixed = statuses({}, PanelSpec(max_w=100, max_h=100), w=50, h=20)
    assert mixed["P03"] == "fail" and mixed["P08"] == "advice"


def test_bad_facts_are_not_silently_ignored():
    for data in (None, [], {"typo": True}, {"top_marks": True}, {"wave_solder": 1},
                 {"copper_to_cut_mm": -1}, {"mark_edge_mm": math.nan},
                 {"has_holes_or_slots": False, "hole_to_cut_mm": 0.9}):
        with pytest.raises(ValueError):
            validate_facts(data)


def test_paired_coordinates_across_both_axes_and_rotations():
    axes, rotations = set(), set()
    for width in (17, 23, 30, 40, 50, 63.7):
        for height in (20, 30, 40, 43.9):
            for cut, spacing in [(CutType.VCUT, 0), (CutType.STAMP, 1.6)]:
                for outer in ((100, 100), (77, 154), (150, 150)):
                    spec = PanelSpec(max_w=outer[0], max_h=outer[1], cut=cut, spacing=spacing)
                    yy = solve_yin_yang(width, height, spec, qty=31)
                    assert yy.ok
                    assert yy.total_units == 2 * yy.pairs and yy.total_units == len(yy.slots)
                    assert yy.quantity["delivered"] >= 31 and 0 <= yy.quantity["surplus"] < yy.total_units
                    assert yy.panel_w <= spec.max_w and yy.panel_h <= spec.max_h
                    assert len({(s.x, s.y) for s in yy.slots}) == yy.total_units
                    axes.add(yy.symmetry_axis)
                    def point(slot, x, y):
                        a, b, tx, c, d, ty = slot.transform
                        assert a * d - b * c == (1 if slot.side == "TOP" else -1)
                        return a*x+b*y+tx, c*x+d*y+ty
                    for s in yy.slots:
                        rotations.add(s.rotated)
                        m = yy.slots[s.mate - 1]
                        assert m.mate == s.index and s.side != m.side and s.rotated == m.rotated
                        for x, y in [(0, 0), (width, height), (width*.2, height*.35)]:
                            px, py = point(s, x, y)
                            assert s.x - 1e-8 <= px <= s.x+s.w + 1e-8
                            assert s.y - 1e-8 <= py <= s.y+s.h + 1e-8
                            mirror = (yy.panel_w-px, py) if yy.symmetry_axis == "vertical" else (px, yy.panel_h-py)
                            assert point(m, x, y) == pytest.approx(mirror, abs=1e-7)
    assert axes == {"vertical", "horizontal"} and rotations == {True, False}


def test_three_columns_two_rows_preserved_by_horizontal_flip():
    spec = PanelSpec(max_w=100, max_h=90, rail=5, allow_rotate=False)
    yy = solve_yin_yang(30, 40, spec)
    assert yy.total_units == 6 and yy.symmetry_axis == "horizontal"
    assert not solve_yin_yang(80, 78, spec).ok
    assert not solve_yin_yang(40, 40, spec, qty=-1).ok


def call(name, args):
    return handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": name, "arguments": args}})["result"]


@pytest.mark.parametrize("yin", [False, True])
def test_cli_mcp_reports_and_pre_export_strict_gate(tmp_path, capsys, yin):
    sample = "cases/case1_clearance/extracted.json"
    cmd = ["panelize", "--geometry", sample, "--panel-w", "100", "--panel-h", "100",
           "--qty", "30", "--json"] + (["--yin-yang"] if yin else [])
    tool = "panelize_yin_yang" if yin else "panelize_solve"
    args = dict(geometry_path=sample, panel_w=100, panel_h=100, qty=30)
    fname = tmp_path / "facts.json"
    html = tmp_path / "preview.html"
    archive = tmp_path / "plan.zip"
    assert main(cmd + ["--strict-panel", "--pack-zip", str(archive)]) == 1
    assert call(tool, {**args, "strict_panel": True, "pack_zip_out": str(archive)})["isError"]
    assert not archive.exists()
    assert call(tool, {**args, "panel_facts": {"tooling_count": False}})["isError"]
    fname.write_text('{"frame_closed":"yes"}', encoding="utf8")
    assert main(cmd + ["--panel-facts", str(fname)]) == 2
    capsys.readouterr()
    declared = facts()
    fname.write_text(json.dumps(declared), encoding="utf8")
    assert main(cmd + ["--panel-facts", str(fname), "--html", str(html), "--strict-panel",
                       "--pack-zip", str(archive)]) == 0
    data = json.loads(capsys.readouterr().out)
    result = call(tool, {**args, "strict_panel": True, "panel_facts": declared})
    assert not result["isError"]
    remote = json.loads(result["content"][0]["text"])
    assert data["dfm_check"]["guide"] == remote["dfm_check"]["guide"]
    assert not remote["dfm_check"]["guide"]["needs_review"]
    assert all(f"P{i:02d}" in html.read_text(encoding="utf8") for i in range(1, 19))
    if yin:
        assert data["quantity"]["panels"] == 5 and data["pairs"] == 3
        with ZipFile(archive) as z:
            assert json.loads(z.read("manifest.json"))["result"]["slots"] == data["slots"]
