"""P1 contract tests. All review records below are test doubles, never benchmark evidence."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import benchmark_dfm as bench
import dfm_evidence as ev
from dfm_agent.models import Board, Geometry, Pad, Point, Track, Via, Violation


def save(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")
    return ref(path)


def ref(path):
    return {"path": path.name, "sha256": ev.digest(path.read_bytes())}


@pytest.fixture(scope="module")
def ledger():
    return ev.inventory()


@pytest.fixture
def sample(tmp_path):
    case = "case1_clearance"
    pcb = tmp_path / "case.json"
    pcb.write_bytes((ev.ROOT / "cases" / case / "extracted.json").read_bytes())
    license_file = tmp_path / "license"
    license_file.write_bytes((ev.ROOT / "LICENSE").read_bytes())
    raw = tmp_path / "raw.txt"
    raw.write_text("unit-test fixture: 0.08 mm < 0.10 mm", encoding="utf-8")
    label = dict(schema="dfm-review/1", id="sample", split="selftest", kind="synthetic",
                 source="independent_review", project="fixture", revision="v1", family=case,
                 input_sha256=ref(pcb)["sha256"], permission_sha256=ref(license_file)["sha256"],
                 license="MITNC-1.0", authorized=True, reviewer="test", independent=True,
                 unseen=False, reviewed_at="2025-01-01T00:00:00Z", tool_version="manual-v1",
                 profile="jlc_default", layers=2, material="FR4", thickness_mm=1.6,
                 electrical=dict(net_voltages={}, net_currents={}), report=ref(raw), gerber=None,
                 rules={"trace_width": {"state": "fail", "locator": "TRK_1"},
                        "via_annular_ring": {"state": "unknown", "locator": "not assessed"}})
    spec = dict(schema="dfm-benchmark/1", cohort="unit-test", split="selftest", kind="synthetic",
                source="independent_review", frozen_at="2025-01-02T00:00:00Z",
                engine_sha256=ev.fingerprint(), prior=[],
                samples=[dict(id="sample", input=ref(pcb), permission=ref(license_file))])
    return spec, label, tmp_path / "manifest.json"


def freeze(sample):
    spec, label, path = sample
    spec["samples"][0]["review"] = save(path.parent / "label.json", label)
    return save(path, spec)["sha256"]


def load(sample, ledger):
    return ev.reviewed(sample[2], sample[2].parent, ledger, freeze(sample))


def test_inventory_counts_separate_exposure_from_eligibility(ledger):
    assert (ledger["legacy"], ledger["corpus_paths"], ledger["unique_content"]) == (47, 45, 38)
    assert ledger["legacy_kind"] == {"synthetic": 4, "real": 12, "unverified": 31}
    assert ledger["corpus_kind"] == {"real": 20, "synthetic": 25}
    assert ledger["empty_paths"] == 5 and ledger["intersection_paths"] == 10
    assert ledger["new_blind"] == ledger["scored"] == 0


def test_uncovered_and_unjudged_are_not_true_negatives(sample, ledger):
    report = bench.summarize(load(sample, ledger))
    assert report["fatal_micro"]["evaluated"] == 1
    assert report["rules"]["via_annular_ring"]["evaluated"] == 0
    assert report["rules"]["clearance_pad_pad"]["FP"] == 0
    assert report["boards"]["TN"] == 0 and report["unjudged_boards"] == ["sample"]


def test_metric_denominators():
    m = bench.metrics(["TN", "unknown"])
    assert m["evaluated"] == 1 and m["precision"] is m["recall"] is m["f1"] is None
    assert bench.metrics(["TP", "FP", "FN"])["f1"] == 0.5


def test_duplicate_renamed_board(sample, ledger):
    sample[0]["samples"].append(dict(sample[0]["samples"][0], id="copy"))
    freeze(sample)
    sample[0]["samples"][1]["review"] = sample[0]["samples"][0]["review"]
    with pytest.raises(ValueError, match="duplicate input"):
        load(sample, ledger)


def test_prior_family_never_crosses_splits(sample, ledger):
    sample[0]["prior"] = [dict(project="different", family="CASE1_CLEARANCE", sha256_lf="b" * 64)]
    with pytest.raises(ValueError, match="prior cohort leakage"):
        load(sample, ledger)


def test_rebranding_seen_board_as_blind(sample, ledger):
    spec, label, _ = sample
    spec.update(split="blind", kind="real")
    label.update(split="blind", kind="real", unseen=True, family="renamed")
    with pytest.raises(ValueError, match="exposed"):
        load(sample, ledger)


def test_mixed_kind_or_review_identity(sample, ledger):
    for k, v in [("kind", "real"), ("input_sha256", "0" * 64), ("source", "desktop_jlcdfm")]:
        old = sample[1][k]
        sample[1][k] = v
        with pytest.raises(ValueError, match="identity"):
            load(sample, ledger)
        sample[1][k] = old


def test_raw_reference_cannot_be_own_predictions(sample, ledger):
    raw = sample[2].parent / "raw.txt"
    sample[1]["report"] = save(raw, {"violations": [], "summary": {"fatal": 0}})
    with pytest.raises(ValueError, match="independent measurement"):
        load(sample, ledger)


def test_post_freeze_edits_and_missing_evidence(sample, ledger):
    sha = freeze(sample)
    path = sample[2]
    save(path, dict(sample[0], cohort="changed"))
    with pytest.raises(ValueError, match="manifest changed"):
        ev.reviewed(path, path.parent, ledger, sha)
    (path.parent / "raw.txt").write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        load(sample, ledger)
    sample[1]["report"]["path"] = "missing.pdf"
    with pytest.raises(ValueError, match="missing file"):
        load(sample, ledger)


def test_review_and_rights_must_precede_freeze(sample, ledger):
    for k, v in [("authorized", False), ("independent", False), ("reviewed_at", "2025-01-03T00:00:00Z")]:
        old = sample[1][k]
        sample[1][k] = v
        with pytest.raises(ValueError, match="prior independent review"):
            load(sample, ledger)
        sample[1][k] = old


def test_declared_physics_inputs_only(sample, ledger):
    for k in ev.PHYSICS:
        sample[1]["rules"][k] = {"state": "pass", "locator": "worksheet"}
        with pytest.raises(ValueError, match="declaration"):
            load(sample, ledger)
    sample[1]["electrical"].update(net_currents={"VCC": 2}, net_voltages={"VCC": 48, "GND": 0})
    legacy = load(sample, ledger)["rows"][0]
    assert legacy["electrical"]["net_currents"] == {"VCC": 2}
    assert all(legacy["states"][k] == "unknown" for k in ev.PHYSICS)


def test_strict_exit_and_repeatable_outputs(sample, tmp_path):
    sample[1]["rules"] = {"trace_width": {"state": "pass", "locator": "false positive test"},
                           "via_to_pad": {"state": "fail", "locator": "false negative test"}}
    sha = freeze(sample)
    args = ["score", "--manifest", str(sample[2]), "--sha256", sha, "--strict", "--out"]
    first, second = tmp_path / "a", tmp_path / "b"
    assert bench.main(args + [str(first)]) == bench.main(args + [str(second)]) == 1
    result = ev.read_json(first / "report.json")
    assert result["fatal_micro"]["FP"] == result["fatal_micro"]["FN"] == 1
    assert len(result["failures"]) == 2
    assert {p.name for p in first.iterdir()} == {"report.json", "report.html", "metrics.csv", "rows.csv"}
    for path in first.iterdir():
        assert path.read_bytes() == (second / path.name).read_bytes()
    assert bench.main(args + [str(first)]) == 2


def test_unbound_or_stale_external_receipt(tmp_path, ledger):
    (tmp_path / "DOT_RETEST_COMPARISON.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        ev.retest(tmp_path, "agenteda", ledger)


def test_known_fixture_baseline(ledger):
    result = bench.summarize(ev.selftest(ledger))
    assert result["boards"]["TP"] == 2 and result["boards"]["TN"] == 1
    assert result["rules"]["paste_aperture"]["TP"] == 1
    assert not result["strict_issues"]


def test_prepare_never_runs_predictions(sample, monkeypatch, capsys):
    monkeypatch.setattr(bench, "scan", lambda *_a, **_k: pytest.fail("predicted before freeze"))
    expected = freeze(sample)
    assert bench.main(["prepare", "--manifest", str(sample[2])]) == 0
    assert capsys.readouterr().out.strip() == expected


def test_desktop_requires_gerber_and_pdf(sample, ledger):
    sample[0]["source"] = sample[1]["source"] = "desktop_jlcdfm"
    sample[1]["gerber"] = sample[0]["samples"][0]["input"]
    with pytest.raises(ValueError, match="Gerber"):
        load(sample, ledger)


def test_empty_blind_support_cannot_pass(sample, ledger):
    # Metric unit test only. No synthetic inputs are admitted by the blind reader.
    sample[1]["rules"] = {"via_to_pad": {"state": "pass", "locator": "test"}}
    report = load(sample, ledger)
    report["split"] = "blind"
    result = bench.summarize(report)
    assert result["fatal_micro"]["recall"] is None
    assert len(result["strict_issues"]) == 5


def extension(geo, ring_items=(15, 16), **states):
    row = dict(_geo=geo, source="extension_18", profile="jlc_default", states=states, ring_items=ring_items,
               references={k: "test double" for k in states},
               _receipt={"board_verdict": "TN", "dfm_fatal_comparable": [],
                         "dfm_fatal_outside_official_scope": [], "overlap_unjudged": []})
    ev.extension_scope(row)
    return row


def tracks(y):
    return Geometry(Board(20, 20), tracks=[
        Track("A", "N1", .2, [Point(3, 5), Point(10, 5)]),
        Track("B", "N2", .2, [Point(3, y), Point(10, y)])])


def test_overlap_only_is_unjudged(monkeypatch):
    # The test input itself must overlap. A mocked finding cannot establish applicability.
    for hide in (False, True):
        row = extension(tracks(5.1), clearance_track="pass", trace_width="pass", via_annular_ring="na")
        assert row["overlap_pairs"] == [["A", "B"]]
        row["_receipt"]["overlap_unjudged"] = ["clearance_track"]
        before = row["states"].copy()
        if hide:
            monkeypatch.setattr(bench.registry.get("clearance_track"), "check", lambda *_: [])
        bench.evaluate_board(row)
        assert row["legacy_verdict"] == "TN" and row["receipt_matches"] == (not hide)
        assert row["states"] == before and row["declared_states"]["clearance_track"] == "pass"
        assert row["board"] == row["outcomes"]["clearance_track"] == "unknown"


def test_positive_gap_is_not_a_short():
    for y, state, expected in [(5.24, "pass", "FP"), (6, "pass", "TN"),
                               (5.1, "fail", "FN"), (5.24, "fail", "TP")]:
        row = extension(tracks(y), clearance_track=state)
        bench.evaluate_board(row)
        assert row["states"]["clearance_track"] == state
        assert row["outcomes"]["clearance_track"] == expected


def test_extension_ring_requires_component_pad():
    for width, expected in [(1, "TN"), (.4, "FP")]:
        geo = Geometry(Board(20, 20), pads=[Pad("P1", "GND", 3, 3, width, width,
                                              is_smd=False, hole_diameter=.3)],
                       vias=[Via("V1", "VCC", 10, 10, .3, .35)])
        row = extension(geo, via_annular_ring="pass")
        bench.evaluate_board(row)
        assert row["excluded_ring_objects"] == ["V1"]
        assert row["outcomes"]["via_annular_ring"] == row["board"] == expected
    geo.pads.append(Pad("NP1", "N", 15, 14, .6, .6, is_smd=False, hole_diameter=.3, plated=False))
    geo.pads[0].w = geo.pads[0].h = 1
    for item, expected in [(15, "FN"), (16, "TP")]:
        row = extension(geo, ring_items=[item], via_annular_ring="fail")
        bench.evaluate_board(row)
        assert row["outcomes"]["via_annular_ring"] == expected
    geo.pads[0].plating_unknown = True
    row = extension(geo, via_annular_ring="pass")
    bench.evaluate_board(row)
    assert row["board"] == row["outcomes"]["via_annular_ring"] == "unknown"


def set_geometry(sample, data):
    spec, label, path = sample
    board = save(path.parent / "case.json", data)
    spec["samples"][0]["input"] = board
    label["input_sha256"] = board["sha256"]


def score_args(sample, output):
    return ["score", "--manifest", str(sample[2]), "--sha256", freeze(sample), "--strict",
            "--out", str(sample[2].parent / output)]


def test_nonfinite_geometry_rejected_before_prediction(sample, monkeypatch, capsys):
    data = ev.read_json(sample[2].parent / "case.json")
    monkeypatch.setattr(bench, "scan", lambda *_a, **_k: pytest.fail("scanned invalid geometry"))
    for bad in ("NaN", "-Infinity", "1e400", float("nan")):
        data["pads"][0]["x"] = bad
        set_geometry(sample, data)
        args = score_args(sample, "invalid")
        assert bench.main(["prepare", "--manifest", str(sample[2])]) == 2
        assert bench.main(args) == 2
        assert not Path(args[-1]).exists()
        assert "[INVALID]" in capsys.readouterr().err
    data["pads"][0]["x"] = 5
    data["board"]["vcut_lines"] = [["v", "NaN"]]
    set_geometry(sample, data)
    assert bench.main(score_args(sample, "vcut")) == 2
    assert "non-finite" in capsys.readouterr().err
    native = sample[2].parent / "case.epcb2"
    native.write_text('{"type":"TEST_DOUBLE"}||{"x":1e400}|', encoding="utf-8")
    sample[0]["samples"][0]["input"] = ref(native)
    sample[1]["input_sha256"] = ref(native)["sha256"]
    assert bench.main(score_args(sample, "native")) == 2
    assert "non-finite" in capsys.readouterr().err


@pytest.mark.parametrize("rid", ["via_to_pad", "paste_aperture"])
def test_rule_exception_cannot_be_scored(sample, monkeypatch, capsys, rid):
    sample[1]["rules"] = {rid: {"state": "pass", "locator": "synthetic negative"}}
    assert bench.main(score_args(sample, "ok")) == 0

    def broken(*args):
        raise RuntimeError("test exception")

    monkeypatch.setattr(bench.registry.get(rid), "check", broken)
    args = score_args(sample, "error")
    assert bench.main(args) == 2 and not Path(args[-1]).exists()
    assert rid + ":" in capsys.readouterr().err


def test_nonfinite_finding_and_manual_delay(sample, ledger, monkeypatch):
    rid = "via_to_pad"
    sample[1]["rules"] = {rid: {"state": "pass", "locator": "test double"}}
    hit = Violation(rid, bench.Severity.DELAY, "requires review", ["V1"])
    monkeypatch.setattr(bench.registry.get(rid), "check", lambda *_: [hit])
    report = bench.summarize(load(sample, ledger))
    assert report["rules"][rid]["evaluated"] == report["fatal_micro"]["evaluated"] == 0
    assert report["unjudged_boards"] and report["strict_issues"]
    hit.severity, hit.measured = bench.Severity.MORTAL, float("inf")
    with pytest.raises(ValueError, match="non-finite"):
        bench.summarize(load(sample, ledger))


def test_runtime_uses_checkout_and_rejects_foreign_preimports(tmp_path):
    # Real CLI, with a synthetic alternate package before an already-present local src.
    package = tmp_path / "dfm_agent"
    package.mkdir()
    (package / "__init__.py").write_text("# test double", encoding="utf-8")
    script = ev.ROOT / "scripts/benchmark_dfm.py"
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(tmp_path), str(ev.ROOT / "src"))), PYTHONUTF8="1")

    def run(*args):
        return subprocess.run([sys.executable, "-B", *args], cwd=tmp_path, env=env,
                              text=True, encoding="utf-8", capture_output=True, timeout=30)

    result = run(str(script), "selftest", "--strict", "--out", "actual")
    assert result.returncode == 0, result.stderr
    report = ev.read_json(tmp_path / "actual/report.json")
    assert report["engine_sha256"] == ev.fingerprint() and report["boards"]["TP"] == 2
    result = run("-c", "import dfm_agent, runpy, sys; runpy.run_path(sys.argv[1], run_name='__main__')",
                 str(script), "fingerprint")
    assert result.returncode == 2 and "foreign module: dfm_agent" in result.stderr
    assert not result.stdout


def test_fingerprint_rechecks_loaded_modules_and_config(monkeypatch, tmp_path):
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules["dfm_agent.scanner"], "__file__", str(tmp_path / "scanner.py"))
        with pytest.raises(ValueError, match="foreign module"):
            ev.fingerprint()
    monkeypatch.setattr(ev.config, "CONFIG_DIR", tmp_path)
    with pytest.raises(ValueError, match="foreign config"):
        ev.fingerprint()


def physics_fixture(sample, rid):
    spec, label, _ = sample
    spec["schema"], label["schema"] = "dfm-benchmark/2", "dfm-review/2"
    label["rules"] = {rid: dict(state="fail", severity="fatal", locator="test worksheet")}
    current = rid == "trace_current"
    case = "case4_physics_current" if current else "case5_physics_creepage"
    data = ev.read_json(ev.ROOT / "cases" / case / "extracted.json")
    electric = label["electrical"]
    if current:
        data["tracks"] = [t for t in data["tracks"] if t["id"] == "T_VBAT_WARN"]
        electric.update(net_currents={"VBAT": 2}, current_temp_rise_c=20,
                        current_copper_oz=1, current_inner_copper_oz=1)
    else:
        electric.update(net_voltages={"HV_48V": 48, "GND": 0}, voltage_clearance_standard="ipc2221b",
                        voltage_surface_class="B2", voltage_clearance_tiers=[], voltage_clearance_pairs={})
    set_geometry(sample, data)
    return electric, label["rules"][rid]


def test_voltage_frozen_at_prepare_and_applied_in_score(sample, capsys):
    rid = "creepage_clearance"
    electric, rule = physics_fixture(sample, rid)
    args = score_args(sample, "B2")
    assert bench.main(["prepare", "--manifest", str(sample[2])]) == 0
    assert capsys.readouterr().out.strip() == args[4]
    assert bench.main(args) == 0
    row = ev.read_json(Path(args[-1]) / "report.json")["rows"][0]
    assert row["effective_electrical"]["voltage_surface_class"] == "B2"
    assert row["board"] == row["outcomes"][rid] == "TP"
    electric["voltage_surface_class"] = "B4"
    save(sample[2].parent / "label.json", sample[1])
    assert bench.main(args[:-1] + [str(sample[2].parent / "tampered")]) == 2
    assert "SHA-256 mismatch" in capsys.readouterr().err
    # A separate synthetic B4 control must not inherit the B2 verdict.
    rule.clear()
    rule.update(state="pass", locator="B4 control")
    args = score_args(sample, "B4")
    assert bench.main(args) == 0
    assert ev.read_json(Path(args[-1]) / "report.json")["boards"]["TN"] == 1


def test_custom_clearance_must_cover_declared_pair(sample, ledger):
    rid = "creepage_clearance"
    electric, _ = physics_fixture(sample, rid)
    electric.update(voltage_clearance_standard="user",
                    voltage_clearance_tiers=[dict(min_delta_v=50, min_clearance_mm=.30)])
    result = bench.summarize(load(sample, ledger))
    assert result["strict_issues"] and result["rules"][rid]["evaluated"] == 0
    electric["voltage_clearance_tiers"][0]["min_delta_v"] = 40
    assert bench.summarize(load(sample, ledger))["rules"][rid]["TP"] == 1
    electric["voltage_clearance_pairs"] = {"HV_48V|GND": .10}
    assert bench.summarize(load(sample, ledger))["rules"][rid]["FN"] == 1
    for key in ("GND|DUMMY", "GND|HV_48V"):
        electric["voltage_clearance_pairs"][key] = .6
        with pytest.raises(ValueError, match="voltage pair"):
            load(sample, ledger)
        del electric["voltage_clearance_pairs"][key]
    electric["net_voltages"] = {"HV_48V": 1e308, "GND": -1e308}
    with pytest.raises(ValueError, match="non-finite voltage"):
        load(sample, ledger)


@pytest.mark.parametrize("rid,field,bad", [("trace_current", "current_inner_copper_oz", 0),
                                           ("creepage_clearance", "voltage_surface_class", "B3")])
def test_missing_physics_is_unknown_invalid_is_rejected(sample, ledger, rid, field, bad):
    electric, _ = physics_fixture(sample, rid)
    del electric[field]
    if rid == "trace_current":
        # Only declared inner copper needs this field. The reference is frozen before scan.
        outer = bench.summarize(load(sample, ledger))["rows"][0]
        assert outer["outcomes"][rid] == "TP" and rid not in outer["physics_unknown"]
        assert field not in outer["effective_electrical"]
        _, label, path = sample
        data = ev.read_json(path.parent / "case.json")
        label.update(layers=4, profile="jlc_4layer")
        data["board"]["layer_stack"] = ["top", "inner1", "inner2", "bottom"]
        inner = dict(data["tracks"][0], id="I", net="OTHER", layer="In1.Cu", width=0.6)
        data["tracks"].append(inner)
        set_geometry(sample, data)
        assert bench.summarize(load(sample, ledger))["rows"][0]["outcomes"][rid] == "TP"
        inner["net"] = "vbat"
        set_geometry(sample, data)
        for invalid in (0, -1, float("nan")):
            with pytest.raises(ValueError, match=field):
                ev.conditions(Geometry(Board(20, 20)), {}, {**electric, field: invalid})
    result = bench.summarize(load(sample, ledger))
    row = result["rows"][0]
    assert row["declared_states"][rid] == "fail" and field in row["physics_unknown"][rid]
    assert row["board"] == row["outcomes"][rid] == row["raw_outcomes"][rid] == "unknown"
    assert result["strict_issues"] and result["fatal_micro"]["evaluated"] == 0
    assert result["rules"][rid]["evaluated"] == 0
    electric[field] = bad
    with pytest.raises(ValueError, match=field):
        load(sample, ledger)


def test_effective_settings_are_checked_against_freeze(sample, ledger, monkeypatch):
    physics_fixture(sample, "creepage_clearance")
    real_scan = bench.scan

    for override in ({"voltage_surface_class": "B4"}, {"current_inner_copper_oz": 1}):
        report = load(sample, ledger)

        def changed(geo, cfg, **kwargs):
            return real_scan(geo, {**cfg, **override}, **kwargs)

        monkeypatch.setattr(bench, "scan", changed)
        with pytest.raises(ValueError, match="effective electrical"):
            bench.summarize(report)


def test_current_detection_and_fatal_grade_are_separate(sample, ledger):
    rid = "trace_current"
    electric, rule = physics_fixture(sample, rid)
    for grade in ("cost", "unknown", "fatal"):
        rule["severity"] = grade
        report = bench.summarize(load(sample, ledger))
        row = report["rows"][0]
        assert row["predicted_severities"][rid] == "cost" and report["rules"][rid]["TP"] == 1
        assert report["fatal_micro"]["evaluated"] == report["fatal_micro"]["FN"] == int(grade == "fatal")
        assert bool(row["severity_mismatches"]) == bool(report["strict_issues"]) == (grade == "fatal")
    electric["current_copper_oz"] = 2
    assert bench.summarize(load(sample, ledger))["rules"][rid]["FN"] == 1
    electric["current_copper_oz"] = .25
    report = bench.summarize(load(sample, ledger))
    assert report["fatal_micro"]["TP"] == 1 and not report["strict_issues"]


def test_review_grade_must_be_supported_and_belong_to_a_failure(sample, ledger):
    _, rule = physics_fixture(sample, "trace_current")
    for state, severity in [("pass", "fatal"), ("fail", "fake")]:
        rule.update(state=state, severity=severity)
        with pytest.raises(ValueError, match="severity"):
            load(sample, ledger)


@pytest.mark.parametrize("rid,visible", [("soldermask_bridge", "clearance_pad_pad"),
                                         ("vcut_margin", "board_edge_margin")])
def test_visible_and_individual_rule_metrics(sample, ledger, rid, visible):
    if rid == "vcut_margin":
        set_geometry(sample, dict(board=dict(width=20, height=20, vcut_enabled=True, vcut_lines=[["v", 0]]),
                                  pads=[dict(id="P", net="VCC", x=.8, y=10, w=1, h=1)]))
    sample[1]["rules"] = {k: dict(state="fail", locator="same object") for k in (rid, visible)}
    report = bench.summarize(load(sample, ledger))
    assert report["rules"][rid]["FN"] == report["raw_rules"][rid]["TP"] == 1
    assert report["rules"][visible]["TP"] == report["raw_rules"][visible]["TP"] == 1
    assert report["failures"][0]["raw_verdict"] == "TP" and report["strict_issues"]
