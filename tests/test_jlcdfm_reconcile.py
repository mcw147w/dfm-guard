"""All files below are synthetic schema fixtures, never real manufacturing evidence."""
import csv
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import jlcdfm_reconcile as rec


def hit(*objects, measured=0.1):
    return SimpleNamespace(objects=objects, severity=rec.Severity.MORTAL, measured=measured)


def test_five_disjoint_buckets_and_absent_rules():
    states = dict(trace_width="fail", clearance_track="fail", via_to_pad="pass",
                  clearance_pad_pad="pass", board_edge_margin="na", drill_to_copper="unknown")
    findings = {"trace_width": [hit()], "via_to_pad": [hit()], "silk_on_pad": [hit()]}
    result = rec.classify(states, findings)
    assert result["both_hit"] == ["trace_width"]
    assert result["jlcdfm_only"] == ["clearance_track"]
    assert result["dfm_guard_only"] == ["via_to_pad"]
    assert result["both_clean"] == ["clearance_pad_pad"]
    assert {"silk_on_pad", "board_edge_margin", "drill_to_copper"} <= set(result[rec.UNKNOWN])
    assert len(result[rec.UNKNOWN]) == 11
    assert sorted(sum(result.values(), [])) == list(rec.RULES)


def test_extension_restricts_objects_and_gaps():
    items = {"clearance_track": [hit(measured=0), hit(measured=0.01)],
             "via_annular_ring": [hit("via"), hit("npth"), hit("pth")], "silk_on_pad": [hit()]}
    projected = rec.extension_hits(items, {"ring_pad_ids": ["pth"]})
    assert projected["via_annular_ring"] == [hit("pth")]
    assert projected["clearance_track"] == [hit(measured=0.01)]
    assert "silk_on_pad" not in projected


def label(rid="trace_width", state="pass", **updates):
    return {**dict(board_id="fixture", jlcdfm_version="4.3.8", profile="jlc_default", rule_id=rid,
                   state=state, measured="0.0762 mm", limit="0.10 mm", locator="p.2 T1"), **updates}


@pytest.fixture
def args(tmp_path):
    def blob(name, data):
        f = tmp_path / name
        f.write_bytes(data)
        return f
    pcb = blob("board.epcb2", b'{"type":"DOCHEAD"}||{"docType":"PCB"}|\n'
               b'{"type":"LAYER","id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}|\n'
               b'{"type":"POLY","id":"outline"}||{"layerId":11,"path":["R",0,1200,1500,1200,0,0]}|\n'
               b'{"type":"LINE","id":"T1"}||{"layerId":1,"netName":"X","startX":100,"startY":100,'
               b'"endX":500,"endY":100,"width":3}|')
    gerber = tmp_path / "fixture.zip"
    with zipfile.ZipFile(gerber, "w") as z:
        z.writestr("test.GTL", "synthetic fixture")
    pdf = blob("test.pdf", b"%PDF-1.7 synthetic fixture only")
    rows = [label(state="fail"), label("trace_current", "pass"), label("silk_on_pad"),
            label("board_edge_margin", locator=""), label("unrelated")]
    transcript = blob("desktop.json", json.dumps(rows).encode())
    return dict(board_id="fixture", profile="jlc_default", pcb=pcb, pcb_sha256=rec.sha(pcb),
                gerber=gerber, gerber_sha256=rec.sha(gerber), pdf=pdf, pdf_sha256=rec.sha(pdf),
                transcript=transcript, out=tmp_path / "out")


def test_unknown_and_unsigned_schema_roundtrip(args, tmp_path):
    result = rec.reconcile(**args)
    assert "trace_width" in result["D_vs_G"]["both_hit"]
    assert len(result["D_vs_G"][rec.UNKNOWN]) == 14
    assert len(result["E_vs_G"][rec.UNKNOWN]) == 15
    assert result["unmapped_rows"][0]["rule_id"] == "unrelated"
    out = args["out"]
    review = rec.ev.read_json(out / "review.draft.json")
    manifest = rec.ev.read_json(out / "manifest.draft.json")
    for name, data in (("review", review), ("manifest", manifest)):
        example = rec.ev.read_json(rec.ev.ROOT / "data/p1" / (name + ".example.json"))
        assert data["schema"] == example["schema"] and data.keys() == example.keys()
        assert str(tmp_path) not in str(data)
    assert review["independent"] is review["authorized"] is review["unseen"] is False
    assert review["input_sha256"] == args["pcb_sha256"]
    assert review["report"]["sha256"] == args["pdf_sha256"]
    assert review["gerber"]["sha256"] == args["gerber_sha256"]
    assert all(review["rules"][k]["state"] == "unknown" for k in rec.RULES if k != "trace_width")
    assert rec.ev.proof(out, manifest["samples"][0]["review"]) == out / "review.draft.json"
    with pytest.raises(ValueError):
        rec.ev.reviewed(out / "manifest.draft.json", out, {"rows": []}, None)
    # Test the reader's actual contract in an isolated synthetic self-test only.
    (out / "input").mkdir()
    (out / "proof").mkdir()
    (out / "input/board.epcb2").write_bytes(args["pcb"].read_bytes())
    (out / "proof/desktop.pdf").write_bytes(args["pdf"].read_bytes())
    (out / "proof/gerber.zip").write_bytes(args["gerber"].read_bytes())
    permission = out / "proof/permission.txt"
    permission.write_bytes(b"synthetic selftest fixture")
    sample = manifest["samples"][0]
    sample["permission"]["sha256"] = rec.sha(permission)
    meta = dict(kind="synthetic", split="selftest")
    review.update(**meta, authorized=True, independent=True, project="fixture", revision="1",
                  family="fixture", reviewer="synthetic", reviewed_at="2024-01-01T00:00:00Z",
                  license="fixture", permission_sha256=rec.sha(permission))
    rec.write(out / "synthetic.json", review)
    sample["review"] = dict(path="synthetic.json", sha256=rec.sha(out / "synthetic.json"))
    manifest.update(**meta, cohort="fixture", frozen_at="2024-01-02T00:00:00Z")
    rec.write(out / "manifest.json", manifest)
    readback = rec.ev.reviewed(out / "manifest.json", out, {"rows": []}, rec.sha(out / "manifest.json"))
    assert readback["rows"][0]["states"]["trace_width"] == "fail"


@pytest.mark.parametrize("field", ["pcb", "pdf", "gerber"])
def test_tamper_fails_before_prediction(args, field, monkeypatch):
    monkeypatch.setattr(rec.bench, "scan", lambda *a, **kw: pytest.fail("premature scan"))
    args[field].write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        rec.reconcile(**args)
    assert not args["out"].exists()


@pytest.mark.parametrize("change", [{"profile": "jlc_4layer"}, {"board_id": "B"},
                                    {"jlcdfm_version": "other"}, {"state": "clean"}])
def test_bad_transcription(args, change):
    args["transcript"].write_text(json.dumps([label(**change)]), encoding="utf-8")
    with pytest.raises(ValueError):
        rec.reconcile(**args)


def test_csv_duplicate_and_missing_rows(args, tmp_path):
    path = tmp_path / "manual.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rec.FIELDS.split())
        writer.writeheader()
        writer.writerows([label(), label()])
    args["transcript"] = path
    with pytest.raises(ValueError, match="duplicate"):
        rec.reconcile(**args)
    path.write_text(",".join(rec.FIELDS.split()) + "\n", encoding="utf-8")
    assert len(rec.reconcile(**args)["D_vs_G"][rec.UNKNOWN]) == 15


def test_optional_extension_bound_and_separate(args, tmp_path):
    items = [dict(number=i, item=rec.EXT_NAMES.get(i, "test"), result="success",
                  actualValue="2层" if i == 2 else "0.12mm") for i in range(1, 19)]
    extension = dict(ok=True, material="FR4", thickness=1.6,
                     result=dict(results=items, errorCount=0, warningCount=0, passed=True))
    path = tmp_path / "report.json"
    def with_ext(**kw):
        path.write_text(json.dumps(extension), encoding="utf-8")
        return rec.reconcile(**args, extension_file=path, extension_sha256=rec.sha(path), **kw)
    with pytest.raises(ValueError, match="unbound"):
        with_ext()
    extension["input_sha256"] = args["pcb_sha256"]
    items[-1]["number"] = 1
    with pytest.raises(ValueError, match="duplicate"):
        with_ext()
    items[-1]["number"] = 18
    result = with_ext()
    assert result["D_vs_G"]["both_hit"] == ["trace_width"]
    assert result["E_vs_G"]["dfm_guard_only"] == ["trace_width"]
    assert "via_annular_ring" in result["E_vs_G"][rec.UNKNOWN]
    args["out"] = tmp_path / "different_stack"
    items[1]["actualValue"] = "1层"
    result = with_ext()
    assert result["extension_scope"]["layer_mismatch"]
    assert len(result["E_vs_G"][rec.UNKNOWN]) == 15
