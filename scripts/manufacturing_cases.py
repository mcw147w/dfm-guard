"""P2-1 自制静态夹具。只接受新输出目录，不接受用户工程，不调用 EDA。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dfm_evidence import digest, fingerprint, require
from dfm_agent import FixAction, __version__, load_config, scan
from dfm_agent.epcb2 import MM_PER_MIL, parse_epcb2, to_geometry_dict
from dfm_agent.extractor import from_dict
from dfm_agent.panel_project import generate_panel_project
from dfm_agent.panelize import CutType, PanelSpec, check_panel_dfm, solve_grid
from dfm_agent.pipeline import run_with_fixes
from dfm_agent.project_writer import write_fixes_to_project
from dfm_agent.reporter import render_panel_svg, write_html, write_json

PCB = Path("pcb/demo.epcb2")


def _mil(mm):
    return round(mm / MM_PER_MIL, 6)


def _fixture(root, case):
    """最小记录集。A/C 的唯一铜线位于板内，B 有一对异网铜环接触。"""
    records = []

    def add(kind, key, **body):
        head = {"type": kind, "id": key}
        records.append(json.dumps(head) + "||" + json.dumps(body) + "|")

    add("DOCHEAD", "PCB", docType="PCB")
    for lid, name in [(1, "TOP"), (2, "BOTTOM"), (11, "OUTLINE")]:
        add("LAYER", f"L{lid}", layerId=lid, layerType=name)
    add("POLY", "OUT", layerId=11, path=["R", 0, 0, _mil(40), _mil(30)])
    add("PANELIZE", "GRID", on=False, row=1, column=1, horizontalSize={"direction": 0})
    if case == "B":
        for r in range(8):
            for c in range(8):
                x = 10 + c * 0.8 - (0.25 if (r, c) == (3, 4) else 0)
                add("VIA", f"V{r}_{c}", netName="VCC" if c % 2 else "GND",
                    centerX=_mil(x), centerY=_mil(10 + r * 0.8),
                    holeDiameter=_mil(0.3), viaDiameter=_mil(0.6))
    else:
        add("LINE", "SIG1", netName="DATA", layerId=1, startX=_mil(8), endX=_mil(24),
            startY=_mil(10), endY=_mil(10), width=_mil(0.08 if case == "A" else 0.15))
    (root / PCB.parent).mkdir(parents=True)
    (root / PCB).write_text("\n".join(records) + "\n", encoding="utf-8", newline="\n")
    project = root / "demo.eprj3"
    project.write_bytes(b'{"name":"synthetic","format":"folder"}\n')
    return project


def _read(pcb):
    parsed = parse_epcb2(pcb)
    require(parsed.board_ok and not parsed.limitations and
            (parsed.width_mm, parsed.height_mm) == (40, 30), "板框或解析覆盖异常")
    return from_dict(to_geometry_dict(parsed)), parsed.panelize


def _delta(before, after, expected_id):
    """逐行确认唯一改写的记录及其字段，避免只对比总数。"""
    require(b"\r" not in after, "副本换行异常")
    changes = [(a, b) for a, b in zip(before.splitlines(), after.splitlines(), strict=True) if a != b]
    require(len(changes) == 1, "预期只改写一条记录")
    (h1, b1), (h2, b2) = [line.decode().removesuffix("|").split("||", 1) for line in changes[0]]
    require(h1 == h2 and json.loads(h1)["id"] == expected_id, "改写目标不符")
    old, new = json.loads(b1), json.loads(b2)
    require(old.keys() <= new.keys(), "副本丢失原始字段")
    return {k: [old.get(k), new[k]] for k in new if k not in old or old[k] != new[k]}


def _grid(geo, cfg, thickness=1.6):
    spec = PanelSpec(max_w=100, max_h=100, rail=5, cut=CutType.VCUT, allow_rotate=False)
    require(not spec.validate(cfg, for_smt=True), "工艺边/尺寸不合规")
    w, h = geo.board.width, geo.board.height
    plan = solve_grid(w, h, spec)
    check = check_panel_dfm(w, h, spec, plan, geo, thickness_mm=thickness)
    require(plan.ok and check.geometry_checked and check.vcut_safe and not check.size_issues
            and check.min_edge_margin_mm is not None, "拒绝写回不安全的 V-CUT 方案")
    return spec, plan, check


def _case(root, case, cfg):
    project = _fixture(root / "source", case)
    source = project.parent / PCB
    original, entry = source.read_bytes(), project.read_bytes()
    geo, _ = _read(source)
    run = run_with_fixes(geo, cfg)
    write_json(run.before, root / "before.json", deterministic=True)
    write_html(run.before, root / "before.html", f"合成案例 {case} · 原始扫描")
    result = {"input_sha256": digest(original), "before": run.summary()["before"],
              "applied": [f.to_dict() for f in run.applied], "copied": False}
    dest = root / "copy"
    if case == "A":
        require(run.before.by_rule() == {"trace_width": 1} and run.before.fatal_count == 1
                and len(run.applied) == 1 and not run.skipped and not run.after.violations
                and not run.broken_nets, "A 线宽修复前置条件失败")
        fix = run.applied[0]
        require(fix.action == FixAction.WIDEN_TRACE and fix.target == "SIG1"
                and fix.confidence >= 0.9 and fix.params["new_width"] == 0.10, "A 动作不在白名单")
        wb = write_fixes_to_project(project, dest, run.applied, source_epcb2=source)
        require(wb.written == [fix] and not wb.deferred, "A 未完整写入")
    elif case == "B":
        require(len(geo.vias) == 64 and run.before.by_rule() == {"clearance_via_via": 1}
                and run.before.fatal_count == 1, "B 密集过孔漏检或误报")
        v = run.before.violations[0]
        require(set(v.objects) == {"V3_3", "V3_4"} and round(v.measured, 4) == -0.05
                and v.location and not run.applied and len(run.skipped) == 1
                and run.skipped[0].action == FixAction.MANUAL and not run.clean, "B 定位或拒改失败")
        result.update(hotspot=v.to_dict(), manual=run.skipped[0].expect)
    else:
        require(not run.before.violations and len(geo.tracks) == 1, "C 源板不符")
        spec, plan, check = _grid(geo, cfg)
        generate_panel_project(project, dest, plan, spec)
        result.update(check=check.to_dict(), panel_mm=[plan.panel_w, plan.panel_h],
                      utilization=plan.utilization, per_panel=plan.total)
        (root / "layout.svg").write_text(render_panel_svg(40, 30, plan, spec, check), encoding="utf-8")

    if case != "B":
        pcb = dest / PCB
        require((dest / project.name).read_bytes() == entry, "副本工程入口变化")
        delta = _delta(original, pcb.read_bytes(), "SIG1" if case == "A" else "GRID")
        actual, grid = _read(pcb)
        if case == "A":
            require(set(delta) == {"width"} and len(actual.tracks) == 1
                    and actual.tracks[0].width == 0.1, "A 回读不符")
        else:
            require(actual.board.is_panel and actual.board.vcut_enabled
                    and actual.board.vcut_panel_mm == (plan.panel_w, plan.panel_h)
                    and (grid["row"], grid["column"], plan.total) == (3, 2, 6)
                    and grid["horizontalSize"]["direction"] == 0 and all(
                        grid[axis + "Size"]["on"] and
                        abs(grid[axis + "Size"]["sideHeight"] * MM_PER_MIL - 5) < 0.0001
                        for axis in ("horizontal", "vertical")), "C 阵列或工艺边回读不符")
        result.update(copied=True, changed_fields=delta, copy_sha256=digest(pcb.read_bytes()))
    else:
        require(not dest.exists(), "B 不允许写回")
        actual, _ = _read(source)
    after = scan(actual, cfg)
    write_json(after, root / "after.json", deterministic=True)
    require(after.to_dict(deterministic=True)["violations"] ==
            run.after.to_dict(deterministic=True)["violations"], "磁盘复扫不符")
    result.update(after={"total": len(after.violations), **after.by_severity()},
                  final_input_sha256=digest(source.read_bytes()))
    require(result["input_sha256"] == result["final_input_sha256"] and project.read_bytes() == entry,
            "源文件变化")
    return result


def run_cases(out):
    out.mkdir(parents=True, exist_ok=False)
    cfg = load_config(profile="jlc_default")
    report = {"version": __version__, "engine_sha256": fingerprint(),
              "kind": "synthetic_static", "profile": "jlc_default", "official_validation": "not_run",
              "cases": {c: _case(out / c, c, cfg) for c in "ABC"}}
    (out / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False,
                                                 allow_nan=False) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    try:
        run_cases(parser.parse_args().out)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print("A/B/C 合成夹具已复扫，未运行官方格式校验。")
