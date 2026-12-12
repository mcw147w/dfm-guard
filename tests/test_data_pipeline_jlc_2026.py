"""2026 嘉立创规范表与数据清洗流水线的回归测试。"""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

from dfm_agent.config import load_config
from dfm_agent.extractor import from_json_file
from dfm_agent.models import ScanResult, Severity, Violation
from dfm_agent.sarif import to_sarif
from dfm_agent.scanner import scan

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "jlc_data_pipeline", ROOT / "scripts" / "jlc_data_pipeline.py"
)
jdp = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(jdp)


def _raw(**overrides):
    data = {
        "board": {"width": 10.0, "height": 10.0, "layer_stack": ["L1", "L2"]},
        "pads": [{"id": "P1", "net": "GND", "x": 5.0, "y": 5.0,
                  "w": 1.0, "h": 1.0, "layer": "F.Cu"}],
        "vias": [],
        "tracks": [],
        "zones": [],
        "silks": [],
    }
    data.update(overrides)
    return data


def test_spec_2026_landed_with_expected_anchors():
    spec = json.loads((ROOT / "data" / "jlc_spec_2026.json").read_text(encoding="utf-8"))
    assert spec["schema_version"] == "2026.1"
    assert spec["pcb_fabrication"]["special_tier_box_mm"] == [100.0, 100.0]
    assert spec["pcb_fabrication"]["process_rules"]["2oz_min_trace_space_mm"] == [0.15, 0.20]
    assert spec["panelization_constraints"]["vcut"]["min_thickness_mm"] == 0.6
    assert spec["panelization_constraints"]["stamp_mouse_bite"]["hole_pitch_mm"] == 0.95
    assert spec["smt_pcba"]["standard_setup_single_usd"] == 33.77


def test_f_cu_b_cu_and_layers_are_canonicalized():
    raw = _raw(
        board={"width": 10.0, "height": 10.0, "layers": 4},
        pads=[{"id": "P1", "net": "GND", "x": 5.0, "y": 5.0,
               "w": 1.0, "h": 1.0, "layer": "F.Cu"},
              {"id": "P2", "net": "VCC", "x": 3.0, "y": 3.0,
               "w": 1.0, "h": 1.0, "layer": "B.Cu"}],
        tracks=[{"id": "T1", "net": "GND", "width": 0.2, "layer": "B.Cu",
                 "pts": [[0.0, 0.0], [1.0, 0.0]]}],
    )
    geo = jdp._normalize_geometry(copy.deepcopy(raw))
    assert {p["layer"] for p in geo["pads"]} == {"top", "bottom"}
    assert geo["tracks"][0]["layer"] == "bottom"
    assert geo["board"]["layer_stack"] == ["L1", "L2", "L3", "L4"]
    assert geo["board"]["layers"] == 4


def test_unit_conversion_covers_all_primitives():
    raw = {
        "unit": "mil",
        "board": {"width": 1000.0, "height": 1000.0},
        "pads": [{"id": "P1", "x": 100.0, "y": 200.0, "w": 40.0, "h": 20.0,
                  "layer": "F.Cu"}],
        "vias": [{"id": "V1", "x": 100.0, "y": 100.0, "drill": 10.0, "pad": 20.0}],
        "tracks": [{"id": "T1", "width": 4.0, "layer": "F.Cu",
                    "pts": [[0.0, 0.0], [100.0, 0.0]]}],
        "zones": [],
        "silks": [{"id": "S1", "x": 10.0, "y": 10.0, "w": 10.0, "h": 10.0,
                   "stroke": 8.0, "layer": "F.SilkS"}],
    }
    geo = jdp._normalize_geometry(copy.deepcopy(raw))
    assert geo["board"]["width"] == 25.4
    assert geo["pads"][0]["x"] == 2.54
    assert geo["pads"][0]["w"] == 1.016
    assert geo["vias"][0]["drill"] == 0.254
    assert geo["tracks"][0]["width"] == 0.1016
    assert geo["tracks"][0]["pts"][1] == [2.54, 0.0]
    assert geo["silks"][0]["stroke"] == 0.2032
    assert geo["silks"][0]["layer"] == "top_silk"


def test_origin_repair_moves_top_origin_board_back_to_positive():
    raw = _raw(
        board={"width": 10.0, "height": 10.0},
        pads=[{"id": "P1", "x": 5.0, "y": -5.0, "w": 1.0, "h": 1.0,
               "layer": "top"}],
    )
    geo = jdp._normalize_geometry(copy.deepcopy(raw))
    assert geo["board"]["_origin_shift_mm"] == [0.0, 10.0]
    assert geo["pads"][0]["y"] == 5.0


def test_layer_count_counts_distinct_inners_not_physical_ids():
    raw = _raw(
        board={"width": 48.0, "height": 30.0},
        pads=[{"id": "P1", "x": 5.0, "y": 5.0, "w": 1.0, "h": 1.0, "layer": "top"},
              {"id": "P2", "x": 6.0, "y": 5.0, "w": 1.0, "h": 1.0, "layer": "bottom"}],
        zones=[
            {"id": "Z1", "net": "GND", "layer": "inner_15", "pts": [[0, 0], [1, 0], [1, 1]]},
            {"id": "Z2", "net": "VCC", "layer": "inner_16", "pts": [[0, 0], [1, 0], [1, 1]]},
        ],
    )
    geo = jdp._normalize_geometry(copy.deepcopy(raw))
    assert geo["board"]["layers"] == 4
    assert geo["board"]["layer_stack"] == ["L1", "L2", "L3", "L4"]


def test_topology_fingerprint_includes_tracks():
    base = _raw(
        pads=[{"id": "P1", "x": 5.0, "y": 5.0, "w": 1.0, "h": 1.0, "layer": "top"}],
        tracks=[{"id": "T1", "width": 0.2, "layer": "top",
                 "pts": [[0.0, 0.0], [5.0, 0.0]]}],
    )
    other = copy.deepcopy(base)
    other["tracks"][0]["pts"] = [[0.0, 0.0], [6.0, 0.0]]
    a = jdp._topology_fingerprint(jdp._normalize_geometry(copy.deepcopy(base)))
    b = jdp._topology_fingerprint(jdp._normalize_geometry(copy.deepcopy(other)))
    assert a != b


def test_topology_fingerprint_distinguishes_silks_and_poured_zones():
    base = _raw(
        pads=[{"id": "P1", "x": 5.0, "y": 5.0, "w": 1.0, "h": 1.0, "layer": "top"}],
        silks=[{"id": "S1", "x": 1.0, "y": 1.0, "w": 1.0, "h": 1.0,
                "layer": "top_silk", "is_text": True}],
        zones=[{"id": "Z1", "net": "GND", "layer": "top",
                "pts": [[0, 0], [5, 0], [5, 5], [0, 5]]}],
    )
    silk_moved = copy.deepcopy(base)
    silk_moved["silks"][0]["x"] = 2.0
    zone_shrunk = copy.deepcopy(base)
    zone_shrunk["zones"][0]["pts"] = [[0, 0], [4, 0], [4, 4], [0, 4]]
    fp = lambda raw: jdp._topology_fingerprint(jdp._normalize_geometry(copy.deepcopy(raw)))
    assert len({fp(base), fp(silk_moved), fp(zone_shrunk)}) == 3


def test_pad_solder_expansion_distinguishes_defect_variants():
    base = _raw(
        pads=[{"id": "P1", "x": 5.0, "y": 5.0, "w": 1.0, "h": 1.0,
               "layer": "top", "solder_expansion_mm": 0.0}],
    )
    expanded = copy.deepcopy(base)
    expanded["pads"][0]["solder_expansion_mm"] = 0.0508
    fp = lambda raw: jdp._topology_fingerprint(jdp._normalize_geometry(copy.deepcopy(raw)))
    assert fp(base) != fp(expanded)


def test_curated_variant_is_kept_even_if_topology_matches_baseline(tmp_path: Path):
    src = tmp_path / "raw"
    src.mkdir()
    payload = _raw()
    variant = copy.deepcopy(payload)
    variant["_source_rel"] = "variants/m02_4l_missing_gbs/pcb/x.epcb2"
    baseline = copy.deepcopy(payload)
    baseline["_source_rel"] = "holdout_4l_usb_hs/pcb/x.epcb2"
    (src / "a.json").write_text(json.dumps(variant), encoding="utf-8")
    (src / "b.json").write_text(json.dumps(baseline), encoding="utf-8")
    audit = jdp.clean_dataset(src, tmp_path / "out")
    assert audit["accepted_count"] == 2
    assert audit["curated_variants_kept"] == 1


def test_2oz_profile_matches_2026_spec_thresholds():
    spec = json.loads((ROOT / "data" / "jlc_spec_2026.json").read_text(encoding="utf-8"))
    width_mm, space_mm = spec["pcb_fabrication"]["process_rules"]["2oz_min_trace_space_mm"]
    cfg = load_config(str(ROOT / "config" / "jlc_2oz.yaml"))
    assert cfg["min_trace_width_mm"] == width_mm
    assert cfg["min_track_to_track_mm"] == space_mm
    assert cfg["min_track_to_pad_mm"] == space_mm


def test_dedup_rejects_identical_topology(tmp_path: Path):
    src = tmp_path / "raw"
    src.mkdir()
    payload = _raw()
    for name in ("a.json", "b.json"):
        (src / name).write_text(json.dumps(payload), encoding="utf-8")
    audit = jdp.clean_dataset(src, tmp_path / "out")
    assert audit["accepted_count"] == 1
    assert audit["rejected_count"] == 1
    assert audit["rejection_reason_distribution"]["duplicate_topology"] == 1


def test_generated_adversarial_cases_are_scan_ready(tmp_path: Path):
    files = jdp.generate_adversarial_cases(tmp_path)
    assert len(files) == 5
    expected_layers = {
        "adv_01_edge_copper_039mm": 2,
        "adv_02_box_100_1mm_over_special": 2,
        "adv_03_thin_04mm_no_vcut": 2,
        "adv_04_tiny_14mm_vcut_surcharge": 2,
        "adv_05_qfn_040mm_fine_pitch_yinyang": 4,
    }
    for path_s in files:
        path = Path(path_s)
        raw = json.loads(path.read_text(encoding="utf-8"))
        tag = raw["expected_tag"]
        geo = jdp._normalize_geometry(copy.deepcopy(raw))
        assert tag in jdp._tag_boundaries(geo), path.parent.name
        assert geo["board"]["layers"] == expected_layers[path.parent.name]
        parsed = from_json_file(path)
        assert parsed.pads, path.parent.name
        assert scan(parsed, load_config()).fatal_count == 0, path.parent.name
    adv5 = from_json_file(tmp_path / "adv_05_qfn_040mm_fine_pitch_yinyang" / "extracted.json")
    assert {p.layer for p in adv5.pads} == {"top", "bottom"}
    assert len(adv5.board.layer_stack) == 4


def test_sarif_handles_violation_without_numeric_metrics():
    res = ScanResult(
        geometry_stats={},
        violations=[
            Violation(
                rule_id="silk_on_pad",
                severity=Severity.COST,
                message="丝印 e100 与焊盘 H1.2 相交（层 top_silk）",
                objects=["e100", "H1.2"],
                measured=None,
                limit=None,
            )
        ],
    )
    sarif = to_sarif(res, artifact_uri="board.epcb2")
    text = sarif["runs"][0]["results"][0]["message"]["text"]
    assert "None" not in text
    assert "silk_on_pad" in text
