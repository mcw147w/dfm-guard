"""Offline JLCDFM desktop transcription and optional extension vs visible DFM Guard findings."""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import re
import zipfile

import benchmark_dfm as bench
import dfm_evidence as ev
from dfm_agent.models import Severity
from dfm_evidence import RULES, digest, require

FIELDS = "board_id jlcdfm_version profile rule_id state measured limit locator"
UNKNOWN = "unmapped_or_unknown"
CATEGORIES = ("both_hit", "jlcdfm_only", "dfm_guard_only", "both_clean", UNKNOWN)
EXT_NAMES = {12: "最小线宽", 13: "最小线距", 14: "焊盘/过孔到线间距",
             15: "有铜插件焊盘焊环", 16: "无铜插件焊盘焊环"}


def sha(path):
    return digest(path.read_bytes())


def read_rows(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            rows = csv.DictReader(f, strict=True)
            require(sorted(rows.fieldnames or []) == sorted(FIELDS.split()), "invalid CSV columns")
            return list(rows)
    require(path.suffix.lower() == ".json", "CSV or JSON required")
    rows = ev.read_json(path)
    require(isinstance(rows, list), "expected JSON array")
    return rows


def applicable(geo):
    """Necessary object classes only. A missing feature cannot prove a negative."""
    pads, tracks, vias = len(geo.pads), len(geo.tracks), len(geo.vias)
    holes = bool(vias or any(p.hole_diameter for p in geo.pads))
    return {
        "trace_width": tracks > 0, "clearance_track": tracks > 0 and tracks + pads + vias > 1,
        "clearance_pad_pad": pads >= 2, "via_to_pad": bool(vias and pads),
        "clearance_via_via": vias >= 2, "via_annular_ring": holes, "drill_to_copper": holes,
        "soldermask_bridge": pads >= 2, "paste_aperture": any(p.paste_ratio is not None for p in geo.pads),
        "silk_on_pad": bool(pads and geo.silks), "board_edge_margin": True,
        "panel_spacing": bool(geo.board.is_panel and geo.board.unit_spacing is not None),
        "vcut_margin": bool(geo.board.vcut_enabled and (geo.board.vcut_lines or geo.board.vcut_tab_widths)),
        "trace_current": False, "creepage_clearance": False,
    }


def _provided(value):
    if type(value) in (float, int):
        return math.isfinite(value)
    return (isinstance(value, str) and value.strip().lower() not in
            {"", "na", "n/a", "null", "unknown", "nan", "inf", "infinity", "-", "未知", "未测", "未覆盖"})


def desktop(rows, identity, scope):
    states = {k: "unknown" for k in RULES}
    notes, unmapped = {}, []
    for row in rows:
        ev.keys(row, FIELDS)
        require(all(row[k] == v for k, v in identity.items()), "mixed board, version or profile")
        rid, state = row["rule_id"], row["state"]
        require(isinstance(rid, str) and rid.strip() and state in ("pass", "fail", "na", "unknown"),
                "invalid rule or state")
        for field in ("measured", "limit", "locator"):
            value = row[field]
            require(value is None or type(value) in (str, float, int), "invalid measurement")
            require(not re.search(r"(?i)(?:[a-z]:[\\/]|\\\\|/(?:home|users|tmp)/)", str(value)),
                    "use report locators, not local paths")
        if rid not in states:
            unmapped.append(dict(rule_id=rid, bucket=UNKNOWN))
            continue
        require(rid not in notes, "duplicate rule, consolidate findings before transcription")
        notes[rid] = {k: row[k] for k in ("measured", "limit", "locator", "state")}
        if state in ("pass", "fail"):
            if (not scope[rid] or not isinstance(row["locator"], str)
                    or not all(_provided(row[k]) for k in ("measured", "limit", "locator"))):
                state = "unknown"
        states[rid] = state
    return states, notes, unmapped


def extension(doc, identity, geo, input_sha, binding, material, thickness):
    """Bind a separately reviewed raw 18-item report. No desktop inference."""
    require(doc.get("id", identity["board_id"]) == identity["board_id"]
            and doc.get("profile", identity["profile"]) == identity["profile"]
            and doc.get("pads", len(geo.pads)) == len(geo.pads), "extension identity mismatch")
    sources = [v for v in (doc.get("input_sha256"), doc.get("pcb_sha256"), binding) if v is not None]
    require(sources and all(v == input_sha for v in sources), "unbound extension input")
    payload = doc.get("official", doc)
    result = payload["result"]
    items = ev.unique((i["number"], i) for i in result["results"])
    require(payload["ok"] is True and set(items) == set(range(1, 19))
            and all(type(n) is int and i["result"] in ("error", "success", "warning")
                    and isinstance(i.get("actualValue"), str) for n, i in items.items())
            and all(items[n]["item"] == text for n, text in EXT_NAMES.items())
            and re.fullmatch(r"[1-9]\d*层", items[2]["actualValue"])
            and payload["material"] == material and float(payload["thickness"]) == thickness,
            "incomplete or inconsistent extension scope")
    for key, value in (("errorCount", "error"), ("warningCount", "warning")):
        require(type(result[key]) is int and result[key] == sum(i["result"] == value for i in items.values()),
                "extension count mismatch")
    require(result["passed"] is (result["errorCount"] == 0), "contradictory extension result")
    mapped, _, details = ev.map_official_errors(payload)
    states, refs, rings = {}, {}, []
    scope = applicable(geo)
    for rid, nums in (("trace_width", [12]), ("clearance_track", [13, 14]), ("via_annular_ring", [15, 16])):
        candidates = [n for n in nums if _provided(items[n]["actualValue"])
                      and not items[n]["actualValue"].startswith("无")]
        if rid == "via_annular_ring":
            names = {d["item"] for d in details if rid in d["fatal_rules"]}
            candidates = [n for n in candidates if (items[n]["item"] in names if names
                                                     else items[n]["result"] != "error")]
            rings = candidates
        refs[rid] = ",".join(map(str, candidates))
        # An empty or indeterminate sub-test cannot serve as negative evidence.
        complete = all(_provided(items[n]["actualValue"]) for n in nums)
        if not candidates or not scope[rid] or not complete:
            states[rid] = "unknown"
        elif rid in mapped:
            states[rid] = "fail" if any(items[n]["result"] == "error" for n in candidates) else "unknown"
        else:
            states[rid] = "pass" if all(items[n]["result"] == "success" for n in candidates) else "unknown"
    row = dict(_geo=geo, states=states, references=refs, ring_items=rings)
    ev.extension_scope(row)
    # Some one-sided designs are imported with a nominal two-layer stack.
    # Keep the discrepancy visible until independently resolved.
    row["reported_layers"] = int(items[2]["actualValue"][:-1])
    row["geometry_layers"] = ev.layers(geo)
    row["layer_mismatch"] = row["reported_layers"] != row["geometry_layers"]
    if row["layer_mismatch"]:
        row["states"] = {k: "unknown" for k in row["states"]}
    return row


def classify(states, hits):
    result = {k: [] for k in CATEGORIES}
    for rid in RULES:
        ref = states.get(rid)
        findings = hits.get(rid, [])
        positive = any(v.severity in (Severity.MORTAL, Severity.COST) for v in findings)
        if ref not in ("pass", "fail") or (findings and not positive):
            key = UNKNOWN
        elif ref == "fail":
            key = "both_hit" if positive else "jlcdfm_only"
        else:
            key = "dfm_guard_only" if positive else "both_clean"
        result[key].append(rid)
    return result


def extension_hits(hits, report):
    # #13/14 exclude overlaps. #15/16 cannot be satisfied by a via or the other plating type.
    out = {k: hits.get(k, []) for k in ev.MAPPED}
    require(all(v.measured is not None for v in out["clearance_track"]), "missing gap measurement")
    out["clearance_track"] = [v for v in out["clearance_track"] if v.measured > 0]
    out["via_annular_ring"] = [v for v in out["via_annular_ring"]
                               if len(v.objects) == 1 and v.objects[0] in report["ring_pad_ids"]]
    return out


def write(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def draft(identity, geo, hashes, states, notes, material, thickness):
    rules = {}
    for k in RULES:
        note = notes.get(k)
        loc = "uncovered"
        if note:
            loc = f"{note['locator'] or 'unconfirmed'} | measured {note['measured']} | limit {note['limit']}"
        rules[k] = dict(state=states[k], locator=loc)
    return dict(schema="dfm-review/2", id=identity["board_id"], split="development", kind="real",
                source="desktop_jlcdfm", project=None, revision=None, family=None,
                input_sha256=hashes["pcb"], permission_sha256=None, license=None, authorized=False,
                reviewer=None, independent=False, unseen=False, reviewed_at=None,
                tool_version="JLCDFM-" + identity["jlcdfm_version"], profile=identity["profile"],
                layers=ev.layers(geo), material=material, thickness_mm=thickness,
                electrical=dict(net_currents={}, net_voltages={}),
                report=dict(path="proof/desktop.pdf", sha256=hashes["pdf"]),
                gerber=dict(path="proof/gerber.zip", sha256=hashes["gerber"]), rules=rules)


def reconcile(*, board_id, profile, pcb, gerber, gerber_sha256, pdf, pdf_sha256, transcript, out,
              jlcdfm_version="4.3.8", material="FR4", thickness_mm=1.6, pcb_sha256=None,
              extension_file=None, extension_sha256=None, extension_input_sha256=None):
    require(not out.exists() and not out.resolve().is_relative_to(ev.ROOT), "new external output required")
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", board_id) and jlcdfm_version == "4.3.8"
            and re.fullmatch("jlc_[a-z0-9_]+", profile) and (ev.ROOT / "config" / (profile + ".yaml")).is_file()
            and 0 < thickness_mm < 100, "invalid board, profile, thickness or desktop version")
    ev.token(board_id)
    ev.token(material)
    paths = dict(pcb=pcb, gerber=gerber, pdf=pdf, transcript=transcript)
    if extension_file:
        paths["extension"] = extension_file
    else:
        require(extension_sha256 is extension_input_sha256 is None, "missing extension file")
    hashes = {k: sha(v) for k, v in paths.items()}
    require(len(set(hashes.values())) == len(paths) and (pcb_sha256 is None or hashes["pcb"] == pcb_sha256)
            and hashes["gerber"] == gerber_sha256 and hashes["pdf"] == pdf_sha256
            and (not extension_file or hashes["extension"] == extension_sha256), "SHA-256 mismatch")
    require(pcb.suffix.lower() == ".epcb2" and gerber.suffix.lower() == ".zip"
            and pdf.suffix.lower() == ".pdf" and pdf.read_bytes().startswith(b"%PDF-"),
            "expected native PCB, Gerber ZIP and desktop PDF")
    with zipfile.ZipFile(gerber) as archive:
        require(any(not f.is_dir() and f.file_size and re.search(r"\.(?:gbr|gtl|gbl|gko|g[0-9]+|pho)$",
                    f.filename, re.I) for f in archive.infolist()), "empty or unrecognized Gerber package")
    if re.search(rb'NaN|Infinity|[0-9][eE]\+?[0-9]{3,}\s*[,}\]]', pcb.read_bytes()):
        ev.check_finite(ev._parse_lines(pcb.read_text(encoding="utf-8-sig")))
    geo = ev.legacy._load_board(pcb)
    ev.context(geo)
    identity = dict(board_id=board_id, profile=profile, jlcdfm_version=jlcdfm_version)
    states, notes, unmapped = desktop(read_rows(transcript), identity, applicable(geo))
    ext = (extension(ev.read_json(extension_file), identity, geo, hashes["pcb"], extension_input_sha256,
                     material, thickness_mm) if extension_file else None)
    # Freeze both reference projections before any prediction. Never derive a grade from G.
    review = draft(identity, geo, hashes, states, notes, material, thickness_mm)
    engine = ev.fingerprint()
    hits = bench.checked_hits(bench.scan(geo, ev.scoring_config(profile), with_fixes=False).violations)
    D = classify(states, hits)
    E = classify(ext["states"], extension_hits(hits, ext)) if ext else classify({}, {})
    require(hashes == {k: sha(v) for k, v in paths.items()}, "input changed while reconciling")
    data = dict(**identity, kind="pending_human_review", sha256=hashes, engine_sha256=engine,
                desktop=notes, unmapped_rows=unmapped, D_vs_G=D, E_vs_G=E, extension_present=bool(ext),
                extension_scope=({k: ext[k] for k in ("states", "references", "overlap_count", "ring_items",
                                               "layer_mismatch", "reported_layers", "geometry_layers")}
                                 if ext else None),
                visible={k: sorted({v.severity.value for v in vs}) for k, vs in hits.items()})
    out.mkdir(parents=True, exist_ok=False)
    review_path = out / "review.draft.json"
    write(review_path, review)
    data["review_sha256"] = sha(review_path)
    sample = dict(id=board_id, input=dict(path="input/board.epcb2", sha256=hashes["pcb"]),
                  permission=dict(path="proof/permission.txt", sha256=None),
                  review=dict(path=review_path.name, sha256=data["review_sha256"]))
    write(out / "manifest.draft.json", dict(schema="dfm-benchmark/2", cohort=None, split=review["split"],
          kind=review["kind"], source=review["source"], frozen_at=None, engine_sha256=engine,
          prior=[], samples=[sample]))
    write(out / "reconciliation.json", data)
    return data


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("pcb", "gerber", "pdf", "transcript", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    for name in ("board-id", "profile", "gerber-sha256", "pdf-sha256"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--pcb-sha256")
    p.add_argument("--jlcdfm-version", default="4.3.8")
    p.add_argument("--material", default="FR4")
    p.add_argument("--thickness-mm", default=1.6, type=float)
    p.add_argument("--extension", dest="extension_file", type=Path)
    p.add_argument("--extension-sha256")
    p.add_argument("--extension-input-sha256")
    try:
        result = reconcile(**vars(p.parse_args()))
    except (OSError, TypeError, KeyError, ValueError, AttributeError, csv.Error, zipfile.BadZipFile) as exc:
        p.error("invalid or inconsistent evidence: " + type(exc).__name__)
    print(json.dumps({name: {key: len(v) for key, v in result[name].items()}
                      for name in ("D_vs_G", "E_vs_G")}))


if __name__ == "__main__":
    main()
