"""Synthetic folder projects, with no external downloads or CLI calls."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import p2_real_boards_e2e as e2e


def sample(root, name):
    folder = root / name
    (folder / "pcb").mkdir(parents=True)
    p = folder / "board.eprj3"
    p.write_bytes(b'{"format":"folder","name":"test"}')
    lines = [
        '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"fixture"}',
        '{"type":"LAYER","ticket":2,"id":"L11"}||{"layerId":11,"layerType":"OUTLINE"}',
        '{"type":"POLY","ticket":3,"id":"outline"}||{"layerId":11,"path":["R",0,1120,1460,1120,0,0]}',
        '{"type":"LINE","ticket":4,"id":"T1"}||{"layerId":1,"netName":"X","startX":100,"startY":100,'
        '"endX":500,"endY":100,"width":10}',
        '{"type":"PANELIZE","ticket":5,"id":"PANELIZE"}||{"on":false,"row":1,"column":1}',
    ]
    (folder / e2e.PCB).write_bytes("|\n".join(lines).encode())
    return p


def test_panel_and_merge_only_write_external_copies(tmp_path, monkeypatch):
    def forbidden(*args):
        pytest.fail("unexpected official invocation")
    monkeypatch.setattr(e2e.validate, "validate_file", forbidden)
    monkeypatch.setattr(e2e.validate, "compare", forbidden)
    root = tmp_path / "inputs"
    projects = {k: sample(root, k) for k in ("DualLDO", "MOSFET", "DomesticLDO")}
    pins = e2e.tree(root)
    c = e2e.case_c(projects["DualLDO"], tmp_path / "panel", e2e.load_config(profile="jlc_default"), True)
    assert c["pieces"] == 6 and [x["type"] for x in c["changes"]] == ["PANELIZE"]
    d = e2e.case_d(projects, tmp_path / "merged", True)
    assert d["boards"] == d["tracks"] == 3
    assert c["official"]["status"] == d["official"]["status"] == "not_checked"
    assert "inputs" not in json.dumps([c, d]) and str(root) not in str((c, d))
    assert pins == e2e.tree(root)


def test_hash_and_license_pins(tmp_path, monkeypatch):
    roots = tmp_path / "one", tmp_path / "two"
    for r in roots:
        r.mkdir()
        (r / "LICENSE").write_bytes(b"Permission is hereby granted (fixture)")
    p = sample(roots[0], "demo")
    pcb = p.parent / e2e.PCB
    monkeypatch.setattr(e2e, "LICENSES", tuple(e2e.hashed(r / "LICENSE") for r in roots))
    monkeypatch.setattr(e2e, "BOARDS", {"A": (0, "demo", "unused", "board", e2e.hashed(pcb))})
    assert e2e.sources(roots)[0]["A"] == p
    pcb.write_bytes(pcb.read_bytes() + b"\n")
    with pytest.raises(e2e.CheckFailed, match="PCB identity"):
        e2e.sources(roots)
    (roots[1] / "LICENSE").write_bytes(b"anything")
    with pytest.raises(e2e.CheckFailed, match="MIT"):
        e2e.sources(roots)


def test_reject_input_overlap_and_crlf(tmp_path):
    p = sample(tmp_path, "origin")
    with pytest.raises(e2e.CheckFailed, match="external"):
        e2e.run(p.parent, tmp_path, p.parent / "output", True)
    pcb = p.parent / e2e.PCB
    bad = tmp_path / "bad"
    bad.write_bytes(pcb.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(e2e.CheckFailed, match="LF"):
        e2e.changed(pcb, bad)


def test_no_validator_diagnostics_or_paths_in_summary(tmp_path, monkeypatch):
    pcb = sample(tmp_path, "dummy").parent / e2e.PCB
    failure = e2e.validate.ValidateResult(available=True, reason=str(pcb))
    monkeypatch.setattr(e2e.validate, "validate_file", lambda *a: failure)
    assert e2e.official(pcb, False) == {"status": "execution_failed"}
    pair = e2e.validate.CompareResult(available=True, before=failure, after=failure)
    monkeypatch.setattr(e2e.validate, "compare", lambda *a: pair)
    result = e2e.official(pcb, False, pcb)
    assert result["status"] == "execution_failed" and result["clean"] is False
    assert str(pcb) not in str(result)
