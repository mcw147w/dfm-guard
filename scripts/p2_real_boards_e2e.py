"""Reproduce the four pinned MIT cases in a new external directory, without an editor."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dfm_agent import __version__, load_config, scan, validate
from dfm_agent.epcb2 import parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.local_context import extract_scan_contexts
from dfm_agent.multi_panel_project import generate_multi_panel_project, load_source_board
from dfm_agent.panel_project import _split_record, generate_panel_project
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, solve_grid
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.project_writer import write_fixes_to_project

LICENSES = ("735b72b67b7b3d04c8936a98c564685827a6ce3331a00e14971e0ea9bcbc2201",
            "365f841bd36d1fa33b88b1a22287d1c2e347a1ace3937a8731231f831d8cda06")
# Root index, isolated mirror name, upstream path, project stem, exact PCB bytes.
BOARDS = {
    "A": (0, "candidate_agent_rev_a", "examples/case3-industrial-io-spice-handoff/rev_a",
          "open_io_module_rev_a", "d8e497429ced8c2f79a9655c9de76ebe4673a7a56023b3e52e13cce60c8d877a"),
    "B": (0, "candidate_agent_signoff_before", "examples/case4-4layer-industrial-signoff/before_signoff",
          "open_4layer_iot_signoff_before", "e01a2543cd4297180aaf4c1232daed453dbf601f528ee9e3d3abb876b2fb5526"),
    "DualLDO": (1, "candidate_specguard_dualldo", "cases/Case1_Industrial_DualLDO_Board",
                "Case1_Industrial_DualLDO_Board", "7e287a5a0f6f369947f80c184c79354510f2ae82f46316ca49a19828fdc5213e"),
    "MOSFET": (1, "candidate_specguard_mosfet", "cases/Case2_Dual_MOSFET_LoadSwitch_Board",
               "Case2_Dual_MOSFET_LoadSwitch_Board", "05613da71e389c2892948e80a52d12284ba9842b098a31726e3117d6b71f4662"),
    "DomesticLDO": (1, "candidate_specguard_heldout", "cases/Case3_HeldOut_Domestic_LDO_Board",
                    "Case3_HeldOut_Domestic_LDO_Board", "74387286054a8242314a8ab9a8dc3d177c5454483215119a9cf6fd8aeabe34dc"),
}
PCB = "pcb/PCB1.epcb2"


class CheckFailed(ValueError):
    """Only fixed, public diagnostics may be printed."""


def check(ok, message):
    if not ok:
        raise CheckFailed(message)


def hashed(path):
    return sha256(path.read_bytes()).hexdigest()


def tree(root):
    files = {}
    for p in sorted(root.rglob("*")):
        check(p.resolve() == p and not p.is_symlink(), "redirected source")
        if not p.is_dir():
            check(p.is_file(), "unexpected special file")
            files[p.relative_to(root).as_posix()] = hashed(p)
    return files


def sources(roots):
    for root, pin in zip(roots, LICENSES):
        path = root / "LICENSE"
        check(path.is_file() and path.resolve() == path and hashed(path) == pin
              and b"Permission is hereby granted" in path.read_bytes(), "unverified MIT license")
    projects, hashes = {}, {}
    for name, (index, mirror, upstream, stem, pin) in BOARDS.items():
        choices = [roots[index] / p for p in (mirror, upstream) if (roots[index] / p).is_dir()]
        check(len(choices) == 1 and choices[0].resolve() == choices[0], "ambiguous or missing project")
        folder = choices[0]
        files = tree(folder)
        check(files.get(PCB) == pin and sum(f.lower().endswith(".epcb2") for f in files) == 1,
              "PCB identity mismatch")
        project = folder / (stem + ".eprj3")
        check(project.is_file() and len(list(folder.glob("*.eprj3"))) == 1, "project mismatch")
        projects[name], hashes[name] = project, files
    return projects, hashes


def changed(before, after):
    a, b = before.read_bytes(), after.read_bytes()
    check(b"\r" not in a + b, "expected LF only")
    old, new = a.decode().split("\n"), b.decode().split("\n")
    check(len(old) == len(new), "record count changed")
    changes = []
    for n, (x, y) in enumerate(zip(old, new), 1):
        if x == y:
            continue
        l, r = _split_record(x), _split_record(y)
        check(l and r and l[0] == r[0], "changed record header")
        h, left, right = l[1]["head"], l[1]["body"], r[1]["body"]
        fields = sorted(k for k in left.keys() | right.keys()
                        if k not in left or k not in right or left[k] != right[k])
        check(fields, "format-only record change")
        changes.append(dict(line=n, type=h["type"], id=h.get("id"), fields=fields,
                            before_sha256=sha256(x.encode()).hexdigest(),
                            after_sha256=sha256(y.encode()).hexdigest()))
    return changes


def official(pcb, skip, original=None):
    if skip:
        return {"status": "not_checked"}
    pins = [(p, hashed(p)) for p in (original, pcb) if p]
    result = validate.compare(original, pcb) if original else validate.validate_file(pcb)
    check(all(hashed(p) == pin for p, pin in pins), "validator input changed")
    data = {"status": result.status}
    if original:
        data.update(clean=result.clean, delta_errors=result.delta_errors,
                    delta_total=result.delta_total)
    current = result.after if original else result
    if current and current.completed:
        data.update(errors=current.errors, warnings=current.warnings, info=current.info)
    return data


def geometry(pcb):
    raw = parse_epcb2(pcb)
    check(raw.board_ok, "invalid PCB")
    return raw, from_dict(to_geometry_dict(raw))


def violations(result):
    return result.to_dict(deterministic=True)["violations"]


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")


def case_a(project, out, cfg, skip):
    pcb = project.parent / PCB
    run = run_with_fixes(geometry(pcb)[1], cfg)
    check(run.before.by_severity() == {"fatal": 2, "cost": 5, "delay": 0}
          and sorted(f.action.value for f in run.applied) == ["narrow_trace"] + ["shift_silk"] * 3
          and any(f.target == "e1a61baea7670457" and f.action.value == "narrow_trace"
                  for f in run.applied), "A unexpected repair set")
    result = write_fixes_to_project(project, out, run.applied, source_epcb2=pcb)
    check(len(result.written) == 4 and not result.deferred, "A deferred repair")
    fixed = out / PCB
    diff = changed(pcb, fixed)
    check(sorted(d["type"] for d in diff) == ["ATTR"] * 3 + ["LINE"]
          and all(set(d["fields"]) <= ({"width"} if d["type"] == "LINE" else {"x", "y"})
                  for d in diff), "A unexpected write")
    disk = scan(geometry(fixed)[1], cfg)
    check(violations(disk) == violations(run.after) and len(disk.violations) == 3
          and disk.by_severity()["fatal"] == 1, "A rescan mismatch")
    return dict(before=run.before.by_severity(), after=disk.by_severity(), changes=diff,
                output_sha256=hashed(fixed), official=official(fixed, skip, pcb))


def case_b(project, out, cfg, skip):
    pcb = project.parent / PCB
    geo = geometry(pcb)[1]
    run = run_with_fixes(geo, cfg)
    fatal = [v for v in run.before.violations if v.severity.value == "fatal"]
    fatal_ids = {v.vid for v in fatal}
    check(len(fatal_ids) == 6 and not {f.violation_id for f in run.applied} & fatal_ids
          and {v.vid for v in run.after.violations if v.severity.value == "fatal"} == fatal_ids,
          "B unsafe fatal change")
    contexts = extract_scan_contexts(geo, run.before, radius_mm=3.0, max_items=len(fatal),
                                     only_fatal_or_manual=True)
    check(len(contexts) == len(fatal), "B missing context")
    dump(out, contexts)
    return dict(before=run.before.by_severity(), fatal_auto_changes=0, radius_mm=3.0,
                contexts=len(contexts), contexts_sha256=hashed(out), official=official(pcb, skip))


def case_c(project, out, cfg, skip):
    pcb = project.parent / PCB
    raw, geo = geometry(pcb)
    before = scan(geo, cfg)
    spec = PanelSpec(max_w=100, max_h=100, rail=5, spacing=0, allow_rotate=False, cut=CutType.VCUT)
    plan = solve_grid(raw.width_mm, raw.height_mm, spec)
    dfm = check_panel_dfm(raw.width_mm, raw.height_mm, spec, plan, geo, thickness_mm=1.6)
    check(plan.ok and (plan.row_count, plan.max_cols, plan.total) == (3, 2, 6)
          and dfm.geometry_checked and dfm.vcut_safe and not dfm.size_issues, "C unsafe panel")
    generate_panel_project(project, out, plan, spec)
    panel = out / PCB
    diff = changed(pcb, panel)
    check(len(diff) == 1 and diff[0]["type"] == "PANELIZE", "C changed unrelated records")
    disk = scan(geometry(panel)[1], cfg)
    check(violations(disk) == violations(before) and not disk.by_severity()["fatal"], "C rescan mismatch")
    return dict(before=before.by_severity(), after=disk.by_severity(), changes=diff,
                panel_mm=[round(plan.panel_w, 2), round(plan.panel_h, 2)], pieces=plan.total,
                allow_rotate=False, output_sha256=hashed(panel), official=official(panel, skip, pcb))


def case_d(projects, out, skip):
    boards = [load_source_board(projects[k], name=k, qty=1) for k in ("DualLDO", "MOSFET", "DomesticLDO")]
    res = generate_multi_panel_project(boards, out, max_w=100, max_h=100, rail=5, spacing=0,
                                       cut=CutType.VCUT, thickness_mm=1.6)
    pcb, plan = res.epcb2_path, res.packing
    check(res.merged_boards == 3 and b"\r" not in pcb.read_bytes(), "D merge or LF failure")
    raw = parse_epcb2(pcb)
    originals = [parse_epcb2(b.epcb2_path) for b in boards]
    check(raw.board_ok and all(len(getattr(raw, k)) == sum(len(getattr(p, k)) for p in originals)
                               for k in ("tracks", "vias")), "D reparse mismatch")
    return dict(panel_mm=[round(plan.panel_w, 2), round(plan.panel_h, 2)], boards=res.merged_boards,
                layout_cut="vcut", spacing_mm=0, recommended_cut=plan.recommended_cut,
                full_vcut_feasible=plan.full_vcut_feasible, tracks=len(raw.tracks), vias=len(raw.vias),
                pads=len(raw.pads), silks=len(raw.silks), output_sha256=hashed(pcb),
                official=official(pcb, skip))


def run(agenteda, specguard, out, skip=False):
    roots = agenteda.resolve(), specguard.resolve()
    out = out.resolve()
    check(not out.exists() and not out.is_relative_to(ROOT)
          and all(not out.is_relative_to(r) for r in roots), "use a new external output directory")
    projects, before = sources(roots)
    out.mkdir(parents=True, exist_ok=False)
    copies, cases = {}, {}
    try:
        for name, p in projects.items():
            dest = out / "inputs" / name
            shutil.copytree(p.parent, dest)
            check(tree(dest) == before[name], "snapshot mismatch")
            copies[name] = dest / p.name
        for index, root in enumerate(roots):
            shutil.copyfile(root / "LICENSE", out / "inputs" / f"LICENSE-{index}")
        cfg = load_config(profile="jlc_default")
        cases["A"] = case_a(copies["A"], out / "A-fixed", cfg, skip)
        cases["B"] = case_b(copies["B"], out / "B-contexts.json", cfg, skip)
        cases["C"] = case_c(copies["DualLDO"], out / "C-panel", cfg, skip)
        cases["D"] = case_d(copies, out / "D-merged", skip)
        check(all(tree(p.parent) == before[k] for k, p in copies.items()), "snapshot changed")
    finally:
        check(sources(roots) == (projects, before), "source files changed")
    states = {v["official"]["status"] for v in cases.values()}
    summary = dict(version=__version__, profile="jlc_default", source_unchanged=True,
                   source_sha256=before, license_sha256=LICENSES, cases=cases,
                   status="static_only" if skip else "passed" if states == {"passed"} else "failed")
    dump(out / "summary.json", summary)
    lines = ["# MIT board reproduction", "", "Source hashes unchanged. Status " + summary["status"],
             "", "| Case | Official format | Observations |", "|---|---|---|"]
    for name, case in cases.items():
        if "changes" in case:
            facts = (f"Records changed {len(case['changes'])}. Fatal {case['before']['fatal']} → "
                     f"{case['after']['fatal']}. Cost {case['before']['cost']} → {case['after']['cost']}.")
            if name == "C":
                facts += f" {case['pieces']} pieces on {case['panel_mm']} mm."
        elif name == "B":
            facts = f"No fatal fixes. {case['contexts']} local contexts at 3 mm."
        else:
            facts = (f"Three designs on {case['panel_mm']} mm. V-cut layout, "
                     f"recommended cut {case['recommended_cut']}.")
        lines.append(f"| {name} | {case['official']['status']} | {facts} |")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("agenteda-dir", "specguard-dir", "out"):
        p.add_argument("--" + key, required=True, type=Path)
    p.add_argument("--skip-official-cli", action="store_true")
    args = p.parse_args()
    try:
        data = run(args.agenteda_dir, args.specguard_dir, args.out, args.skip_official_cli)
    except CheckFailed as exc:
        p.error(str(exc))
    except Exception as exc:
        p.error("reproduction stopped: " + type(exc).__name__)
    print(data["status"])
    return int(data["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
