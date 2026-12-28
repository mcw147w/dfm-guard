"""Read-only evidence adapters for benchmark_dfm. No cache discovery or model calls."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import sys
import zipfile
from collections import Counter
from copy import deepcopy
from dataclasses import is_dataclass
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = {"benchmark_dfm", "dfm_evidence", "confusion_matrix", "official_open_source_dfm"}


def check_origins():
    """Moving sys.path alone cannot displace already imported modules."""
    for name, module in list(sys.modules.items()):
        if name in ADAPTERS:
            expected = ROOT / "scripts" / (name + ".py")
        elif name.partition(".")[0] == "dfm_agent":
            base = ROOT / "src" / Path(*name.split("."))
            expected = base / "__init__.py" if base.is_dir() else base.with_suffix(".py")
        else:
            continue
        if (Path(getattr(module, "__file__", "") or "").resolve() != expected
                or not expected.is_file()):
            raise ValueError(f"foreign module: {name}, start a fresh Python process")


sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
check_origins()
import confusion_matrix as legacy
from official_open_source_dfm import COVERED_FATAL_RULES, NPTH_RING_FATAL_MIN_MM, map_official_errors
from dfm_agent import config
from dfm_agent.epcb2 import _parse_lines
from dfm_agent.geometry_engine import pad_shape, shape_intersects, track_shapes, via_pad_shape
from dfm_agent.models import copper_layer_key, is_copper_layer, is_through_pad, net_relation
from dfm_agent.rules.base import registry
from dfm_agent.rules.physics import is_internal_copper_layer

check_origins()
RULES = tuple(sorted(registry.ids()))
HISTORY = "data/jlcdfm_ground_truth_template.yaml"
MAPPED = set(COVERED_FATAL_RULES)
PHYSICS = {"trace_current", "creepage_clearance"}
CURRENT = {"current_temp_rise_c", "current_copper_oz", "current_inner_copper_oz"}
VOLTAGE = {"voltage_clearance_standard", "voltage_surface_class",
           "voltage_clearance_tiers", "voltage_clearance_pairs"}
ELECTRICAL = {"net_currents", "net_voltages"} | CURRENT | VOLTAGE


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def lf(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def git_blob(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def unique(pairs):
    result = {}
    for key, val in pairs:
        require(key not in result, f"duplicate key: {key}")
        result[key] = val
    return result


def read_json(path):
    def finite_float(s):
        value = float(s)
        require(math.isfinite(value), f"invalid number: {s}")
        return value

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_float=finite_float,
                      parse_constant=lambda x: require(False, f"invalid number: {x}"))


def checked(root, name, sha):
    require(isinstance(name, str) and name and "\\" not in name and ":" not in name
            and not set(name.split("/")) & {"", ".", ".."}, f"invalid path: {name}")
    path = (root / name).resolve()
    require(path.is_relative_to(root.resolve()) and path.is_file(), f"missing file: {name}")
    require(digest(path.read_bytes()) == sha, f"SHA-256 mismatch: {name}")
    return path


def fingerprint():
    """Bind the scorer, engine and profiles, without the output directory or wall clock."""
    check_origins()
    require(config.CONFIG_DIR.resolve() == ROOT / "config"
            and config.DEFAULT_CONFIG.resolve() == ROOT / "config/jlc_default.yaml"
            and config.JLC_SPEC_2026_PATH.resolve() == ROOT / "data/jlc_spec_2026.json",
            "foreign config or specification")
    paths = [*sorted((ROOT / "src/dfm_agent").rglob("*.py")), *sorted((ROOT / "config").glob("*.yaml")),
             ROOT / "data/jlc_spec_2026.json", ROOT / "data/p1/inventory.csv", ROOT / "data/p1/sources.json"]
    paths += [ROOT / "scripts" / (name + ".py") for name in ADAPTERS]
    require(all(p.resolve() == p for p in paths), "redirected source or configuration")
    return digest(json.dumps({f.relative_to(ROOT).as_posix(): digest(lf(f)) for f in paths},
                             sort_keys=True).encode())


def inventory():
    """Frozen *exposure* ledger. A historical label cannot authorize a fresh prediction."""
    pins = read_json(ROOT / "data/p1/sources.json")
    for path, sha in pins["pins_lf"].items():
        require(digest(lf(ROOT / path)) == sha, f"baseline drift: {path}")
    with (ROOT / "data/p1/inventory.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    truth = yaml.safe_load((ROOT / HISTORY).read_text(encoding="utf-8"))
    labels = unique((b["id"], b) for b in truth["boards"])
    old = [row for row in rows if row["collection"] == "legacy"]
    corpus = [row for row in rows if row["collection"] == "corpus"]
    paths = {f.relative_to(ROOT).as_posix() for f in (ROOT / "third_party").rglob("*.epcb2")}
    require(len(labels) == len(old) == 47 and len(corpus) == 45
            and {r["path"] for r in corpus} == paths, "historical inventory changed")
    for row in rows:
        name = row["id"]
        if row["sha256_lf"]:
            data = lf(ROOT / row["path"])
            require(digest(data) == row["sha256_lf"] and git_blob(data) == row["git_blob"],
                    f"historical input drift: {name}")
        if row["reference"]:
            require(digest(lf(ROOT / row["reference"])) == row["reference_sha256_lf"],
                    f"historical reference drift: {name}")
        row["status"] = "unbound_cache" if not row["sha256_lf"] else (
            "empty" if row["empty"] == "1" else "seen_only")
        row.update(legacy_source="", legacy_positive="", legacy_scope="", requested_profile="",
                   report_material="", report_thickness_mm="", report_layers="")
        if row["collection"] == "legacy":
            rec = labels[name]
            require(rec["path"] == row["path"], f"historical path mismatch: {name}")
            row.update(legacy_source=rec["ground_truth_source"], requested_profile=rec["profile"],
                       legacy_positive="|".join(rec["expected_fatal_rules"]),
                       legacy_scope="|".join(rec.get("covered_fatal_rules", [])) or "unspecified")
            if rec.get("official_dfm_evidence"):
                result = read_json(ROOT / row["reference"])
                payload = result["official"]
                row.update(report_material=payload["material"], report_thickness_mm=payload["thickness"],
                           report_layers=payload["result"]["results"][1]["actualValue"])
                require(payload["ok"] is True and len(payload["result"]["results"]) == 18
                        and result["id"] == Path(row["reference"]).stem
                        and rec["path"].lower().endswith(result["pcb"].lower())
                        and map_official_errors(payload)[0] == sorted(rec["expected_fatal_rules"]),
                        f"legacy evidence mismatch: {name}")
    groups = Counter(r["sha256_lf"] for r in corpus)
    return {
        "mode": "audit", "scored": 0, "legacy": len(old),
        "legacy_sources": dict(Counter(r["legacy_source"] for r in old)),
        "legacy_kind": dict(Counter(r["kind"] for r in old)),
        "legacy_positive_labels": dict(Counter(k for b in labels.values() for k in b["expected_fatal_rules"])),
        "legacy_exclusions": truth["excluded_samples"], "candidate_rights": dict(Counter(
            r["rights"] for r in old if r["status"] == "unbound_cache")),
        "corpus_paths": len(corpus), "unique_content": len(groups),
        "corpus_kind": dict(Counter(r["kind"] for r in corpus)),
        "empty_paths": sum(r["empty"] == "1" for r in corpus),
        "corpus_families": dict(Counter(r["family"] for r in corpus)),
        "duplicate_paths": [[r["path"] for r in corpus if r["sha256_lf"] == h]
                            for h, n in groups.items() if n > 1],
        "intersection_paths": len(paths & {r["path"] for r in old}),
        "new_blind": 0, "rows": rows,
    }


def layers(geo):
    stack = geo.board.layer_stack
    return len(stack) if isinstance(stack, (tuple, list)) else int(stack)


def check_finite(value):
    """Inspect decoded coordinates too, including strings converted to nan/inf by float()."""
    if isinstance(value, float):
        require(math.isfinite(value), "non-finite geometry or measurement")
    elif isinstance(value, (tuple, list)):
        for item in value:
            check_finite(item)
    elif isinstance(value, dict) or is_dataclass(value):
        for item in (value if isinstance(value, dict) else vars(value)).values():
            check_finite(item)


def context(geo):
    check_finite(geo)
    for line in getattr(geo.board, "vcut_lines", None) or []:
        check_finite(float(line[1]))
    for width in getattr(geo.board, "vcut_tab_widths", None) or []:
        check_finite(float(width))
    if getattr(geo.board, "unit_spacing", None) is not None:
        check_finite(float(geo.board.unit_spacing))
    area = geo.board.width * geo.board.height
    require(math.isfinite(area) and area > 0 and min(geo.board.width, geo.board.height) > 0
            and (geo.pads or geo.tracks or geo.vias), "empty geometry")
    return dict(layers=layers(geo), pads=len(geo.pads), tracks=len(geo.tracks),
                pads_per_cm2=round(100 * len(geo.pads) / area, 3))


def extension_overlaps(geo):
    """Scope check for small, pinned extension inputs. No rule, profile or prediction."""
    copper = [(t, copper_layer_key(t.layer), track_shapes(t))
              for t in geo.tracks if is_copper_layer(t.layer)]
    ntracks = len(copper)
    copper.extend((p, None if is_through_pad(p) else copper_layer_key(p.layer), [pad_shape(p)])
                  for p in geo.pads if is_copper_layer(p.layer))
    copper.extend((v, None, [via_pad_shape(v)]) for v in geo.vias)
    pairs = []
    for i, (track, layer, shapes) in enumerate(copper[:ntracks]):
        for other, other_layer, targets in copper[i + 1:]:
            if other_layer not in (layer, None) or net_relation(track.net, other.net) != "diff":
                continue
            if any(shape_intersects(a, b) for a in shapes for b in targets):
                pairs.append([track.id, other.id])
    return sorted(pairs)


def extension_scope(row):
    """Freeze applicability before any predictions. Receipts are never a label source."""
    geo = row["_geo"]
    states = dict(row["states"])
    row["declared_states"] = row["states"]
    for rid, state in states.items():
        if state in ("pass", "fail") and not row["references"].get(rid):
            states[rid] = "unknown"
    row["overlap_pairs"] = extension_overlaps(geo)
    row["overlap_count"] = len(row["overlap_pairs"])
    if row["overlap_pairs"] and states.get("clearance_track") == "pass":
        states["clearance_track"] = "unknown"
    # #15 and #16 are component pads. Reject ambiguous IDs and slot/unknown plating
    # rather than assigning a via drill, pad diameter or slot width to an annulus.
    items = row.get("ring_items", [15, 16])
    counts = Counter(p.id for p in [*geo.pads, *geo.vias])
    rings = []
    for p in geo.pads:
        if not p.hole_diameter or p.hole_diameter <= 0 or not items:
            continue
        if not p.plating_unknown and (15 if p.plated else 16) not in items:
            continue
        if p.plating_unknown or counts[p.id] != 1 or (p.hole_length or 0) > p.hole_diameter + 1e-6:
            if states.get("via_annular_ring") in ("fail", "pass"):
                states["via_annular_ring"] = "unknown"
            continue
        if not p.plated and (min(p.w, p.h) - p.hole_diameter) / 2 <= NPTH_RING_FATAL_MIN_MM:
            continue
        rings.append(p.id)
    if not rings and states.get("via_annular_ring") in ("fail", "pass"):
        states["via_annular_ring"] = "unknown"
    row["ring_pad_ids"] = sorted(rings)
    row["states"] = states
    row["severities"] = {k: "fatal" for k, s in states.items() if s == "fail"}


def retest(root, batch, audit):
    """Read Dot's immutable receipts. Extract labels from raw extension reports only."""
    pins = read_json(ROOT / "data/p1/sources.json")
    receipts = pins["receipts"][batch]
    for name, sha in receipts.items():
        checked(root, name, sha)
    inputs = read_json(root / "project_inputs.json")
    summary = read_json(root / "DOT_RETEST_COMPARISON.json")
    projects = yaml.safe_load((root / "manifest.yaml").read_text(encoding="utf-8-sig"))["boards"]
    commit = inputs["commit"]
    require(inputs["historical_truth_bound"] is False and commit == summary["source_commit"]
            and pins["base"] == summary["dfm_guard_commit"], "wrong retest provenance")
    files = unique((f["file"], f) for f in inputs["files"])
    actual = {p.relative_to(root).as_posix() for p in root.glob("candidate*/**/*") if p.is_file()}
    require(set(files) == actual and len(files) == summary["original_files_verified_unchanged"],
            "unexpected retest file set")
    for name, f in files.items():
        path = checked(root, name, f["sha256"])
        require(git_blob(path.read_bytes()) == f["git_blob"], f"wrong upstream blob: {name}")

    candidates = {r["id"].replace("official_", "candidate_", 1): r for r in audit["rows"]
                  if r["candidate_revision"] == commit}
    references = unique((r["id"], r) for r in summary["rows"])
    require(set(candidates) == set(references) == {b["id"] for b in projects}, "candidate set mismatch")
    rows = []
    for project in projects:
        name = project["id"]
        ref, candidate = references[name], candidates[name]
        rel = name + "/" + project["pcb"]
        record = files[rel]
        require(record["git_blob"] == candidate["candidate_blob"]
                and candidate["project"] == inputs["repo"]
                and candidate["root_license_sha256"] == receipts["LICENSE"]
                and candidate["path"].endswith(record["source"])
                and ref["pcb_sha256"] == record["sha256"], f"candidate identity mismatch: {name}")
        report = checked(root, f"results/{name}.json", ref["official_result_sha256"])
        raw = read_json(report)
        pcb = root / rel
        geo = legacy._load_board(pcb)
        payload = raw["official"]
        result = payload["result"]
        items = unique((i["number"], i) for i in result["results"])
        require(raw["id"] == name and raw["project"].replace("\\", "/").endswith("/" + project["project"])
                and all(raw[k] == project[k] for k in ("board_name", "pcb", "source", "source_type"))
                and raw["pads"] == len(geo.pads) > 0 and payload["ok"] is True
                and project["material"] == payload["material"] and project["thickness"] == payload["thickness"]
                and result["timestamp"] == ref["official_report_timestamp"]
                and result["errorCount"] == ref["official_errors"] and set(items) == set(range(1, 19))
                and layers(geo) == ref["layers"] and legacy._resolve_profile(geo, "auto") == ref["profile"],
                f"stale or incomplete extension report: {name}")
        mapped, _, details = map_official_errors(payload)
        positives = set(mapped)
        require(positives == set(ref["official_fatal"]), f"reference mapping mismatch: {name}")
        # Success without relevant primitives is not an observed negative.
        states = {rid: ("fail" if rid in positives else "pass") for rid in sorted(MAPPED)}
        if not geo.tracks:
            states.update(trace_width="na", clearance_track="na")
        # A #16 hit cannot satisfy a #15 failure (or vice versa). An excluded
        # mechanical-hole error is not affirmative evidence for other NPTH rings.
        ring_errors = {d["item"] for d in details if "via_annular_ring" in d["fatal_rules"]}
        ring_items = [n for n in (15, 16) if not items[n]["actualValue"].startswith("无")
                      and (items[n]["item"] in ring_errors if ring_errors else items[n]["result"] != "error")]
        if not ring_items:
            states["via_annular_ring"] = "na"
        require(not any(states[rid] == "na" for rid in positives), "inconsistent primitive counts")
        rows.append(dict(id=name, family=candidate["family"], project=inputs["repo"], revision=commit,
                         profile=ref["profile"], material=payload["material"], thickness_mm=payload["thickness"],
                         sha256=record["sha256"], evidence_sha256=ref["official_result_sha256"],
                         rights=candidate["rights"], source="extension_18", states=states, ring_items=ring_items,
                         references={k: v for k, v in (("trace_width", "12"), ("clearance_track", "13,14"),
                                                       ("via_annular_ring", "15,16"))},
                         extension_errors=[i["item"] for i in items.values() if i["result"] == "error"],
                         _geo=geo, _receipt=ref, **context(geo)))
        extension_scope(rows[-1])
    return dict(mode="retest", split="history", kind="real" if batch == "agenteda" else "synthetic",
                source="extension_18", cohort=batch, eda_version=summary["official_eda_version"],
                receipt_hashes=receipts, files_verified=len(files), previous_engine=pins["base"],
                rows=rows)


def selftest(audit):
    """Only explicit must_include and must_exclude assertions count."""
    rows = []
    for item in audit["rows"]:
        if item["collection"] != "legacy" or not item["reference"].endswith("expect.json"):
            continue
        fixture = read_json(ROOT / item["reference"])
        require(fixture["case"] == item["id"], "wrong case evidence")
        states = unique([(k, "fail") for k in fixture["expected_must_include"]]
                        + [(k, "pass") for k in fixture["expected_must_exclude"]])
        require(states.keys() <= set(RULES), "unknown expectation")
        geo = legacy._load_board(ROOT / item["path"])
        rows.append(dict(id=item["id"], family=item["family"], project=item["project"],
                         revision=item["revision"], profile=item["profile"], source="case_expect",
                         sha256=digest((ROOT / item["path"]).read_bytes()), rights=item["rights"],
                         evidence_sha256=item["reference_sha256_lf"], states=states,
                         severities={r["rule"]: r["expect_severity"] for r in fixture["injected"]
                                     if states.get(r["rule"]) == "fail"},
                         references={k: item["reference"] for k in states}, _geo=geo, **context(geo)))
    return dict(mode="selftest", split="selftest", kind="synthetic", source="case_expect",
                cohort="builtin", rows=rows)


def keys(obj, fields):
    require(type(obj) is dict and set(obj) == set(fields.split()), f"expected fields: {fields}")


def token(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", value)
            and value.lower() not in {"unknown", "none", "tbd", "null", "todo", "main", "latest"},
            f"invalid identifier: {value}")
    return value.casefold()


def timestamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    require(t.tzinfo is not None and t <= datetime.now(timezone.utc), "timestamp missing zone or in future")
    return t


def proof(root, ref):
    keys(ref, "path sha256")
    f = checked(root, ref["path"], ref["sha256"])
    require(f.stat().st_size > 0, f"empty evidence: {f.name}")
    return f


def conditions(geo, states, electrical):
    """Validate declarations independently. Never silently substitute profile defaults."""
    require(type(electrical) is dict and {"net_currents", "net_voltages"} <= electrical.keys() <= ELECTRICAL
            and None not in electrical.values(), "invalid electrical declaration")
    normalized = config.apply_physics_overrides({}, electrical)
    blocked = {}
    for field, rule in (("net_currents", "trace_current"), ("net_voltages", "creepage_clearance")):
        values = electrical[field]
        require(isinstance(values, dict), f"invalid {field}")
        if not values and states.get(rule) not in ("pass", "fail") and not (
                rule == "creepage_clearance" and electrical.get("voltage_clearance_pairs")):
            continue
        objects = [t for t in geo.tracks if is_copper_layer(t.layer) and t.pts]
        if field == "net_voltages":
            objects += [p for p in geo.pads if is_copper_layer(p.layer)] + geo.vias
            objects += [z for z in geo.zones if is_copper_layer(z.layer) and len(z.pts) >= 3]
        nets = {str(o.net).strip().upper() for o in objects if o.net}
        require(values and all(k == k.strip() for k in values) and {k.upper() for k in values} <= nets
                and len({k.upper() for k in values}) == len(values)
                and all(type(v) in (int, float) and math.isfinite(v) for v in values.values()),
                f"missing or invalid declaration: {field}")
        missing = (CURRENT if field == "net_currents" else VOLTAGE) - electrical.keys()
        if "current_inner_copper_oz" in missing:
            declared = {k.upper() for k in values}
            if not any(is_copper_layer(t.layer) and is_internal_copper_layer(t.layer)
                       and str(t.net or "").strip().upper() in declared for t in geo.tracks):
                missing.remove("current_inner_copper_oz")
        if missing:
            blocked[rule] = "missing " + ", ".join(sorted(missing))
        if field == "net_currents":
            require(min(values.values()) > 0, "current must be positive")
        else:
            volts = {k.upper(): v for k, v in normalized[field].items()}
            require(len(set(volts.values())) >= 2, "two different declared potentials required")
            require(math.isfinite(max(volts.values()) - min(volts.values())), "non-finite voltage difference")
            pairs = set()
            for key in electrical.get("voltage_clearance_pairs", {}):
                pair = frozenset(k.upper() for k in config.split_voltage_pair(key))
                require(pair <= volts.keys() and pair not in pairs, "undeclared or duplicate voltage pair")
                pairs.add(pair)
            tiers = electrical.get("voltage_clearance_tiers", [])
            for tier in tiers:
                keys(tier, "min_delta_v min_clearance_mm")
            # With any user tiers the rule does not fall back to IPC for smaller deltas.
            if tiers or normalized.get("voltage_clearance_standard") == "user":
                for a, b in combinations(volts, 2):
                    delta = abs(volts[a] - volts[b])
                    if (delta and frozenset((a, b)) not in pairs
                            and not any(delta >= float(t["min_delta_v"]) for t in tiers)):
                        blocked[rule] = "no applicable clearance threshold"
                        break
    return blocked


def scoring_config(profile, electrical=None, blocked=None):
    cfg = config.load_config(profile=profile)
    if electrical is not None:
        # The shared validator merges net maps. Reviewed declarations must replace them.
        cfg.update(config.apply_physics_overrides({}, electrical))
        if "trace_current" in (blocked or {}):
            cfg["net_currents"] = {}
        if "creepage_clearance" in (blocked or {}):
            cfg.update(net_voltages={}, voltage_clearance_pairs={})
    return cfg


def effective_electrical(cfg):
    """Bind optional inner copper by presence as well as value, including after a scan."""
    return {k: cfg[k] for k in sorted(ELECTRICAL) if k != "current_inner_copper_oz" or k in cfg}


def reviewed(manifest, root, audit, freeze_sha):
    """Validate the ENTIRE cohort and detached receipt before invoking the scanner."""
    sha = digest(manifest.read_bytes())
    if freeze_sha is not None:
        require(sha == freeze_sha, "manifest changed since freeze")
    spec = read_json(manifest)
    keys(spec, "schema cohort split kind source frozen_at engine_sha256 prior samples")
    require(spec["schema"] in ("dfm-benchmark/1", "dfm-benchmark/2") and spec["engine_sha256"] == fingerprint(),
            "wrong schema or scorer changed since freeze")
    version = spec["schema"].split("/")[-1]
    token(spec["cohort"])
    split, kind, source = spec["split"], spec["kind"], spec["source"]
    require(split in {"development", "selftest", "history", "blind"} and
            kind in {"synthetic", "real"} and source in {"desktop_jlcdfm", "independent_review"},
            "unknown split, kind or independent source")
    require(split != "blind" or kind == "real", "blind cohort requires real inputs")
    require(split != "selftest" or kind == "synthetic", "selftest requires synthetic data")
    locked = timestamp(spec["frozen_at"])
    require(type(spec["prior"]) is list and type(spec["samples"]) is list and spec["samples"],
            "missing prior ledger or empty cohort")
    seen_family, seen_project, seen_bytes = set(), set(), set()
    exposed = {r["git_blob"] or r["candidate_blob"]: r for r in audit["rows"] if r["git_blob"] or r["candidate_blob"]}
    prior_families, prior_projects, prior_inputs = set(), set(), set()
    for item in audit["rows"]:
        seen_family.add(token(item["family"]))
        seen_project.add(token(item["project"]))
        seen_bytes.add(item["sha256_lf"])
    for prior in spec["prior"]:
        keys(prior, "project family sha256_lf")
        require(re.fullmatch("[0-9a-f]{64}", prior["sha256_lf"]), "invalid prior digest")
        prior_families.add(token(prior["family"]))
        prior_projects.add(token(prior["project"]))
        prior_inputs.add(prior["sha256_lf"])

    used, names, reports, families = set(), set(), set(), {}
    rows = []
    for rec in spec["samples"]:
        keys(rec, "id input permission review")
        name = token(rec["id"])
        pcb, permission, review = (proof(root, rec[k]) for k in ("input", "permission", "review"))
        require(pcb.suffix.lower() in {".epcb2", ".json"}, "unsupported input")
        raw = lf(pcb)
        identity = digest(raw)
        if pcb.suffix.lower() == ".json":
            identity = digest(json.dumps(read_json(pcb), sort_keys=True, separators=(",", ":")).encode())
        elif re.search(rb'NaN|Infinity|[0-9][eE]\+?[0-9]{3,}\s*[,}\]]', raw):
            # Check native numeric tokens even when extraction would drop the record.
            check_finite(_parse_lines(raw.decode("utf-8-sig")))
        require(name not in names and identity not in used, f"duplicate input: {name}")
        names.add(name)
        used.add(identity)
        label = read_json(review)
        keys(label, "schema id split kind source project revision family input_sha256 permission_sha256 "
             "license authorized reviewer independent unseen reviewed_at tool_version profile layers "
             "material thickness_mm electrical report gerber rules")
        require(label["schema"] == "dfm-review/" + version and label["id"] == rec["id"]
                and label["input_sha256"] == rec["input"]["sha256"]
                and label["permission_sha256"] == rec["permission"]["sha256"]
                and all(label[k] == spec[k] for k in ("kind", "split", "source")),
                f"evidence identity or cohort mismatch: {name}")
        require(label["authorized"] is True and label["independent"] is True
                and timestamp(label["reviewed_at"]) <= locked, "permission or prior independent review missing")
        for field in ("reviewer", "license", "revision", "tool_version"):
            token(label[field])
        require(not re.search(r"dfm[-_]?(guard|agent)", label["tool_version"], re.I),
                "scanner output cannot adjudicate itself")
        project, family = token(label["project"]), token(label["family"])
        require(families.setdefault(project, family) == family, "inconsistent design family")
        require(project not in prior_projects and family not in prior_families and digest(raw) not in prior_inputs,
                f"prior cohort leakage: {name}")
        known = exposed.get(git_blob(raw)) or exposed.get(git_blob(pcb.read_bytes()))
        if known:
            require(split == known["split"] and kind == known["kind"] and family == known["family"],
                    f"previously exposed or unbound input: {name}")
        require(not any(family == r["family"] and split != r["split"] for r in audit["rows"]),
                f"family crosses split: {family}")
        if split == "blind":
            require(label["unseen"] is True and project not in seen_project and family not in seen_family
                    and digest(raw) not in seen_bytes and git_blob(raw) not in exposed
                    and git_blob(pcb.read_bytes()) not in exposed, f"previously exposed: {name}")
            require(pcb.suffix.lower() == ".epcb2", "blind inputs require native PCB")
        report = proof(root, label["report"])
        require(len({pcb, permission, review, report}) == 4
                and len({rec[k]["sha256"] for k in ("input", "permission", "review")}
                        | {label["report"]["sha256"]}) == 4 and label["report"]["sha256"] not in reports,
                "reused or aliased evidence")
        reports.add(label["report"]["sha256"])
        if source == "desktop_jlcdfm":
            gerber = proof(root, label["gerber"])
            require(gerber.suffix.lower() == ".zip" and zipfile.is_zipfile(gerber)
                    and report.read_bytes().startswith(b"%PDF-"), "need original Gerber ZIP and desktop PDF")
            with zipfile.ZipFile(gerber) as pack:
                require(any(not x.is_dir() and x.file_size > 0 for x in pack.infolist()), "empty Gerber package")
        else:
            require(label["gerber"] is None and report.suffix.lower() in {".pdf", ".txt", ".md", ".csv"}
                    and b"dfm-guard" not in report.read_bytes().lower()
                    and not report.read_bytes().lstrip().startswith((b"{", b"[")),
                    "need independent measurement record, not scanner output")
        geo = legacy._load_board(pcb)
        require(type(label["layers"]) is int and label["layers"] == layers(geo)
                and re.fullmatch(r"jlc_[a-z0-9_]+", label["profile"])
                and (ROOT / "config" / (label["profile"] + ".yaml")).is_file()
                and type(label["thickness_mm"]) in (float, int) and 0 < label["thickness_mm"] < 100,
                "invalid profile, layers or thickness")
        token(label["material"])
        states, references, severities = {}, {}, {}
        require(isinstance(label["rules"], dict), "rules must be a mapping")
        for rid, annotation in label["rules"].items():
            graded = version == "2" and "severity" in annotation
            keys(annotation, "state locator severity" if graded else "state locator")
            require(rid in RULES and annotation["state"] in ("fail", "pass", "unknown", "na")
                    and isinstance(annotation["locator"], str) and annotation["locator"].strip(),
                    f"invalid or unsupported rule evidence: {rid}")
            if graded:
                require(annotation["state"] == "fail" and annotation["severity"] in ("fatal", "cost", "unknown"),
                        f"invalid reference severity: {rid}")
            if annotation["state"] == "fail":
                severities[rid] = annotation.get("severity", "unknown")
            states[rid] = annotation["state"]
            references[rid] = annotation["locator"]
        require({"pass", "fail"} & set(states.values()), f"no known truth: {name}")
        require(geo.tracks or not any(states.get(k) in {"pass", "fail"}
                                      for k in ("trace_width", "clearance_track", "trace_current")),
                "trace evidence without tracks")
        require(source != "desktop_jlcdfm" or not any(
            states.get(k) in {"pass", "fail"} for k in PHYSICS), "desktop report cannot infer electrical inputs")
        if version == "1":
            keys(label["electrical"], "net_currents net_voltages")
        blocked = conditions(geo, states, label["electrical"])
        cfg = scoring_config(label["profile"], label["electrical"], blocked)
        if version == "1" and split == "selftest":
            # Preserve the original fixed-grade synthetic contract only. Never infer blind grades.
            for rid in severities.keys() - {"trace_current", "vcut_margin", "via_annular_ring"}:
                severities[rid] = config.severity_for(cfg, rid, registry.get(rid).default_severity).value
        declared = states.copy()
        for rid in blocked:
            if states.get(rid) in ("fail", "pass"):
                states[rid] = "unknown"
        rows.append(dict(id=rec["id"], source=source, project=project, family=family,
                         revision=label["revision"], profile=label["profile"], material=label["material"],
                         thickness_mm=label["thickness_mm"], rights=label["license"], reviewer=label["reviewer"],
                         sha256=rec["input"]["sha256"], sha256_lf=digest(raw),
                         evidence_sha256=rec["review"]["sha256"], report_sha256=label["report"]["sha256"],
                         permission_sha256=label["permission_sha256"], tool_version=label["tool_version"],
                         gerber_sha256=(label["gerber"] or {}).get("sha256"), reviewed_at=label["reviewed_at"],
                         review_schema=label["schema"], electrical=label["electrical"],
                         effective_electrical=deepcopy(effective_electrical(cfg)),
                         physics_unknown=blocked,
                         declared_states=declared, states=states, severities=severities,
                         references=references, _geo=geo,
                         **context(geo)))
    return dict(mode="score", cohort=spec["cohort"], split=split, kind=kind, source=source,
                frozen_at=spec["frozen_at"], manifest_sha256=sha, rows=rows)
