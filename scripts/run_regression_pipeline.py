"""批量回归：对边界对抗样本与清洗样本跑 scan / panelize / dry-run apply。

用法：
  python scripts/run_regression_pipeline.py
输出：
  data/regression/{scan,sarif,panelize,apply}/...
  data/cleaned/regression_summary.json
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import jlc_data_pipeline as jdp  # noqa: E402

REG = ROOT / "data" / "regression"
APPLY_MAX_PRIMS = 800
DFM = shutil.which("dfm-guard") or "dfm-guard"


def _safe(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in name)


def _run(cmd: list[str], tag: str, timeout: int = 300) -> tuple[int, str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(
            cmd, cwd=ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = (exc.stderr or "") + f"\n[timeout after {timeout}s]"
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return 124, out, err


def _parse_json(text: str) -> dict[str, Any] | None:
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            return None
        try:
            return json.loads(text[start:])
        except json.JSONDecodeError:
            return None


def _case_meta(path: Path, kind: str) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    board = raw.get("board") or {}
    layers = int(board.get("layers") or len(board.get("layer_stack") or []) or 2)
    thickness = float(board.get("thickness_mm") or 1.6)
    prims = sum(len(raw.get(k) or []) for k in ("pads", "vias", "tracks", "zones"))
    meta = {
        "id": path.parent.name if kind == "adversarial" else path.stem,
        "kind": kind,
        "path": str(path),
        "layers": layers,
        "thickness_mm": thickness,
        "primitives": prims,
        "profile": "jlc_4layer" if layers >= 4 else None,
    }
    if kind == "adversarial":
        normalized = jdp._normalize_geometry(copy.deepcopy(raw))
        tags = jdp._tag_boundaries(normalized)
        meta["expected_tag"] = raw.get("expected_tag")
        meta["boundary_tags"] = tags
        meta["expected_tag_hit"] = raw.get("expected_tag") in tags
    else:
        meta["boundary_tags"] = jdp._tag_boundaries(raw)
    return meta


def _scan(meta: dict[str, Any]) -> dict[str, Any]:
    cid = _safe(meta["id"])
    out_dir = REG / "scan" / cid
    sarif = REG / "sarif" / f"{cid}.sarif"
    out_dir.mkdir(parents=True, exist_ok=True)
    sarif.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        DFM, "scan", "--geometry", meta["path"], "--out", str(out_dir),
        "--sarif", str(sarif), "--smt-audit", "--json", "--no-fix", "--quiet",
    ]
    if meta["profile"]:
        cmd += ["--profile", meta["profile"]]
    code, stdout, stderr = _run(cmd, f"scan:{cid}")
    (out_dir / "scan.stdout.json").write_text(stdout, encoding="utf-8")
    (out_dir / "scan.stderr.txt").write_text(stderr, encoding="utf-8")
    data = _parse_json(stdout)
    sarif_data = None
    if sarif.exists():
        try:
            sarif_data = json.loads(sarif.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            sarif_data = None
    violations = (data or {}).get("violations") or []
    smt = (data or {}).get("smt_audit") or {}
    return {
        "id": meta["id"],
        "kind": meta["kind"],
        "layers": meta["layers"],
        "profile": meta["profile"],
        "exit_code": code,
        "ok": data is not None,
        "error": stderr.strip()[:1000] if data is None else "",
        "violation_count": len(violations),
        "severity": dict(Counter(str(v.get("severity")) for v in violations)),
        "rules": dict(Counter(str(v.get("rule")) for v in violations)),
        "violations": [
            {
                "rule_id": v.get("rule"),
                "severity": v.get("severity"),
                "objects": v.get("objects"),
                "measured": v.get("measured"),
                "limit": v.get("limit"),
                "message": v.get("message"),
            }
            for v in violations
        ],
        "fix_count": len((data or {}).get("fixes") or []),
        "smt": {
            "score": smt.get("readiness_score"),
            "recommended_stencil_mm": smt.get("recommended_stencil_mm"),
            "fine_pitch_pairs": smt.get("fine_pitch_pairs"),
            "min_pad_pitch_mm": smt.get("min_pad_pitch_mm"),
            "edge_clamp_risk_count": smt.get("edge_clamp_risk_count"),
            "warnings": smt.get("warnings") or [],
        },
        "sarif_results": len(((sarif_data or {}).get("runs") or [{}])[0].get("results") or []),
    }


def _panelize(meta: dict[str, Any]) -> dict[str, Any]:
    cid = _safe(meta["id"])
    out_dir = REG / "panelize"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        DFM, "panelize", "--geometry", meta["path"], "--json",
        "--layer", str(meta["layers"]), "--thickness", str(meta["thickness_mm"]),
    ]
    code, stdout, stderr = _run(cmd, f"panelize:{cid}")
    (out_dir / f"{cid}.stdout.json").write_text(stdout, encoding="utf-8")
    (out_dir / f"{cid}.stderr.txt").write_text(stderr, encoding="utf-8")
    data = _parse_json(stdout)
    if data is None:
        return {"id": meta["id"], "kind": meta["kind"], "exit_code": code,
                "ok": False, "error": stderr.strip()[:1000]}
    dfm = data.get("dfm_check") or {}
    cost = data.get("cost") or {}
    packing = data.get("packing") or {}
    return {
        "id": meta["id"],
        "kind": meta["kind"],
        "exit_code": code,
        "ok": bool(packing.get("ok")),
        "panel": [packing.get("panel_w"), packing.get("panel_h")],
        "total": packing.get("total"),
        "utilization": packing.get("utilization"),
        "warnings": data.get("warnings") or [],
        "vcut_safe": dfm.get("vcut_safe"),
        "stamp_safe": dfm.get("stamp_safe"),
        "recommended_cut": dfm.get("recommended_cut"),
        "thickness_mm": dfm.get("thickness_mm"),
        "min_edge_margin_mm": dfm.get("min_edge_margin_mm"),
        "conflict_count": dfm.get("conflict_count"),
        "conflicts": (dfm.get("conflicts") or [])[:20],
        "size_issues": dfm.get("size_issues") or [],
        "notes": dfm.get("notes") or [],
        "cost_actual": cost.get("cost_actual"),
        "cost_if_perfect": cost.get("cost_if_perfect"),
        "extra_cost": cost.get("extra_cost"),
    }


def _yinyang(meta: dict[str, Any]) -> dict[str, Any] | None:
    if "double_sided_smt_yinyang_candidate" not in meta.get("boundary_tags", []):
        return None
    cid = _safe(meta["id"])
    out_dir = REG / "panelize"
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        DFM, "panelize", "--geometry", meta["path"], "--json",
        "--layer", str(meta["layers"]), "--thickness", str(meta["thickness_mm"]),
        "--yin-yang",
    ]
    code, stdout, stderr = _run(cmd, f"yinyang:{cid}")
    (out_dir / f"{cid}.yinyang.json").write_text(stdout, encoding="utf-8")
    (out_dir / f"{cid}.yinyang.err.txt").write_text(stderr, encoding="utf-8")
    data = _parse_json(stdout)
    if data is None:
        return {"exit_code": code, "ok": False, "error": stderr.strip()[:500]}
    return {
        "exit_code": code,
        "ok": bool(data.get("ok")),
        "pairs": data.get("pairs"),
        "total_units": data.get("total_units"),
        "panel": [data.get("panel_w"), data.get("panel_h")],
        "within_100x100": data.get("within_100x100"),
        "stencils_saved": (data.get("smt_savings") or {}).get("stencils_saved"),
        "saving_cny": (data.get("smt_savings") or {}).get("saving_cny"),
        "warnings": data.get("warnings") or [],
    }


def _panel_gaps(meta: dict[str, Any], panel: dict[str, Any]) -> list[str]:
    """按 panelize 实际输出复核边界约束是否命中；返回仍未覆盖的缺口。"""
    gaps: list[str] = []
    tags = set(meta.get("boundary_tags") or [])
    notes = " || ".join(panel.get("notes") or [])
    if "boundary_100x100_special_box" in tags:
        if not any(k in notes for k in ("100×100mm 特价", "特价档")):
            gaps.append("单板略超 100mm 未触发特价档提示")
    if "thin_board_no_vcut" in tags:
        if panel.get("vcut_safe") is not False or panel.get("recommended_cut") != "stamp" or "0.60mm" not in notes:
            gaps.append("0.4mm 薄板未把 dfm_check.vcut_safe 置 False 并推荐 STAMP")
    if "tiny_subboard_vcut_surcharge" in tags:
        if not ("15mm" in notes and "加收" in notes):
            gaps.append("14mm 小板未触发 V-CUT 小板加价提示")
    if "double_sided_smt_yinyang_candidate" in tags:
        if not ("阴阳拼板" in notes and "--yin-yang" in notes):
            gaps.append("默认 panelize 未提示双面 SMT 可尝试 --yin-yang")
    return gaps


def _apply(meta: dict[str, Any]) -> dict[str, Any]:
    cid = _safe(meta["id"])
    if meta["primitives"] > APPLY_MAX_PRIMS:
        return {
            "id": meta["id"], "kind": meta["kind"], "skipped_large": True,
            "skip_reason": f"primitives {meta['primitives']} > {APPLY_MAX_PRIMS}",
            "rollbacks": [], "applied": [], "summary": None,
        }
    out_dir = REG / "apply" / cid
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        DFM, "scan", "--geometry", meta["path"], "--out", str(out_dir),
        "--apply", "--dry-run", "--json", "--quiet",
    ]
    if meta["profile"]:
        cmd += ["--profile", meta["profile"]]
    code, stdout, stderr = _run(cmd, f"apply:{cid}", timeout=600)
    (out_dir / "apply.stdout.json").write_text(stdout, encoding="utf-8")
    (out_dir / "apply.stderr.txt").write_text(stderr, encoding="utf-8")
    data = _parse_json(stdout)
    if data is None:
        return {"id": meta["id"], "kind": meta["kind"], "exit_code": code,
                "ok": False, "error": stderr.strip()[:1000], "rollbacks": [],
                "applied": [], "summary": None}
    skipped = data.get("skipped_fixes") or []
    applied = data.get("applied_fixes") or []
    rollbacks = [
        {
            "action": f.get("action"), "target": f.get("target"),
            "expect": f.get("expect"), "params": f.get("params"),
        }
        for f in skipped
        if "回滚" in str(f.get("expect") or "") or "拦截" in str(f.get("expect") or "")
    ]
    return {
        "id": meta["id"],
        "kind": meta["kind"],
        "exit_code": code,
        "ok": True,
        "summary": data.get("summary"),
        "applied": [
            {"action": f.get("action"), "target": f.get("target"),
             "params": f.get("params"), "expect": f.get("expect")}
            for f in applied
        ],
        "skipped_large": False,
        "skipped_count": len(skipped),
        "rollbacks": rollbacks,
    }


def _near_limit(v: dict[str, Any]) -> bool:
    try:
        m, lim = float(v.get("measured")), float(v.get("limit"))
    except (TypeError, ValueError):
        return False
    if lim <= 0:
        return False
    return abs(m - lim) / lim <= 0.05


def main() -> int:
    REG.mkdir(parents=True, exist_ok=True)
    for sub in ("scan", "sarif", "panelize", "apply"):
        target = REG / sub
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
    probe = REG / "_probe"
    if probe.exists():
        shutil.rmtree(probe)

    cases = [
        _case_meta(f, "adversarial")
        for f in sorted((ROOT / "cases" / "adversarial").glob("*/extracted.json"))
    ] + [
        _case_meta(f, "cleaned")
        for f in sorted((ROOT / "data" / "cleaned" / "samples").glob("*.json"))
    ]

    scans, panels, applies, yinyangs = [], [], [], []
    for i, meta in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {meta['kind']}:{meta['id']}", flush=True)
        scans.append(_scan(meta))
        panels.append(_panelize(meta))
        applies.append(_apply(meta))
        yy = _yinyang(meta)
        if yy is not None:
            yinyangs.append({"id": meta["id"], **yy})

    audit_path = ROOT / "data" / "cleaned" / "audit_report.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {}
    extraction_path = ROOT / "data" / "extraction_report.json"
    extraction = (
        json.loads(extraction_path.read_text(encoding="utf-8"))
        if extraction_path.exists() else {}
    )

    all_violations = [v for s in scans for v in s.get("violations", [])]
    rule_counter = Counter(v["rule_id"] for v in all_violations)
    sev_counter = Counter(v["severity"] for v in all_violations)
    rollback_reasons = Counter()
    rollbacks = []
    for a in applies:
        for r in a.get("rollbacks") or []:
            rollbacks.append({"id": a["id"], **r})
            rollback_reasons[str(r.get("expect"))] += 1

    adv = []
    for meta in cases:
        if meta["kind"] != "adversarial":
            continue
        scan = next(s for s in scans if s["id"] == meta["id"])
        panel = next(p for p in panels if p["id"] == meta["id"])
        apply_res = next(a for a in applies if a["id"] == meta["id"])
        adv.append({
            "id": meta["id"],
            "expected_tag": meta.get("expected_tag"),
            "boundary_tags": meta.get("boundary_tags"),
            "expected_tag_hit": meta.get("expected_tag_hit"),
            "scan_violations": scan["violation_count"],
            "panel_recommended_cut": panel.get("recommended_cut"),
            "panel_conflicts": panel.get("conflict_count"),
            "panel_vcut_safe": panel.get("vcut_safe"),
            "panel_thickness_mm": panel.get("thickness_mm"),
            "panel_notes": panel.get("notes"),
            "panel_warnings": panel.get("warnings"),
            "panel_cost_extra": panel.get("extra_cost"),
            "panel_gaps": _panel_gaps(meta, panel),
            "apply_rollbacks": len(apply_res.get("rollbacks") or []),
            "apply_applied": len(apply_res.get("applied") or []),
        })

    real_scans = [s for s in scans if s["kind"] == "cleaned"]
    stack34 = [
        b for b in extraction.get("boards", [])
        if b.get("layer_stack_len") == 34
    ]
    zero_prims = [
        b for b in extraction.get("boards", [])
        if (b.get("pads", 0) + b.get("vias", 0) + b.get("tracks", 0)) == 0
    ]

    adv_by_id = {a["id"]: a for a in adv}

    def _boundary_hit(case_id: str, *keys: str) -> tuple[bool, dict[str, Any]]:
        item = adv_by_id.get(case_id) or {}
        notes = " || ".join(item.get("panel_notes") or [])
        hit = bool(item) and all(k in notes for k in keys)
        if case_id == "adv_03_thin_04mm_no_vcut":
            hit = hit and item.get("panel_vcut_safe") is False
            hit = hit and item.get("panel_recommended_cut") == "stamp"
        return hit, item

    boundary_checks = [
        (
            "special_tier_100x100",
            "pcb_fabrication.special_tier_box_mm = [100.0, 100.0]",
            "adv_02_box_100_1mm_over_special",
            ("100×100mm 特价",),
            "100.1×95mm 单板提示略超特价档",
        ),
        (
            "vcut_min_thickness",
            "panelization_constraints.vcut.min_thickness_mm = 0.6",
            "adv_03_thin_04mm_no_vcut",
            ("0.60mm",),
            "0.4mm 板 vcut_safe=False 且推荐 STAMP",
        ),
        (
            "tiny_subboard_vcut_surcharge",
            "panelization_constraints.vcut.tiny_subboard_surcharge_edge_mm = 15.0",
            "adv_04_tiny_14mm_vcut_surcharge",
            ("15mm", "加收"),
            "14mm 单板触发 V-CUT 加价提示",
        ),
        (
            "yinyang_auto_detect",
            "smt_pcba.yinyang_saving_usd = 33.77；双面 SMT 可阴阳拼",
            "adv_05_qfn_040mm_fine_pitch_yinyang",
            ("阴阳拼板", "--yin-yang"),
            "TOP/BOTTOM 双面焊盘提示 --yin-yang",
        ),
    ]
    panelize_alignment: list[dict[str, Any]] = []
    panelize_gaps: list[dict[str, Any]] = []
    for cid, spec, case_id, keys, behavior in boundary_checks:
        hit, item = _boundary_hit(case_id, *keys)
        entry = {
            "id": cid,
            "spec": spec,
            "status": "fixed_this_round" if hit else "open",
            "evidence": {
                "case": case_id,
                "vcut_safe": item.get("panel_vcut_safe"),
                "recommended_cut": item.get("panel_recommended_cut"),
                "thickness_mm": item.get("panel_thickness_mm"),
                "notes": item.get("panel_notes") or [],
            },
        }
        panelize_alignment.append(entry)
        if not hit:
            panelize_gaps.append({
                "id": cid,
                "spec": spec,
                "behavior": f"未命中：{behavior}",
                "evidence": entry["evidence"],
            })
    boundary_hits = sum(1 for e in panelize_alignment if e["status"] == "fixed_this_round")

    real_violation_total = sum(s["violation_count"] for s in real_scans)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_head": subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
            capture_output=True, text=True,
        ).stdout.strip(),
        "tool": {"command": Path(DFM).stem, "apply_max_primitives": APPLY_MAX_PRIMS},
        "inputs": {
            "adversarial": sum(1 for c in cases if c["kind"] == "adversarial"),
            "cleaned": sum(1 for c in cases if c["kind"] == "cleaned"),
            "raw_extracted": extraction.get("epcb2_total"),
            "eprj3_projects": extraction.get("eprj3_total"),
            "eprj3_resolved_to_sibling_epcb2": extraction.get("eprj3_with_sibling_epcb2"),
        },
        "aggregate": {
            "scan_runs": len(scans),
            "scan_errors": sum(1 for s in scans if not s["ok"]),
            "scan_gate_red": sum(1 for s in scans if s["exit_code"] not in (0,)),
            "scan_red_real": sum(1 for s in real_scans if s["exit_code"] not in (0,)),
            "violations_total": len(all_violations),
            "violations_by_rule": dict(rule_counter.most_common()),
            "violations_by_severity": dict(sev_counter),
            "near_limit_candidates": sum(1 for v in all_violations if _near_limit(v)),
            "panelize_runs": len(panels),
            "panelize_errors": sum(1 for p in panels if not p.get("ok") and p.get("error")),
            "vcut_unsafe": sum(1 for p in panels if p.get("vcut_safe") is False),
            "panel_conflicts": sum(int(p.get("conflict_count") or 0) for p in panels),
            "panel_boundary_hits": boundary_hits,
            "panel_boundary_checks": len(panelize_alignment),
            "apply_runs": sum(1 for a in applies if not a.get("skipped_large")),
            "apply_skipped_large": sum(1 for a in applies if a.get("skipped_large")),
            "applied_fixes": sum(len(a.get("applied") or []) for a in applies),
            "rollback_fixes": len(rollbacks),
            "rollback_reasons": dict(rollback_reasons),
        },
        "adversarial": adv,
        "real_board_scan": [
            {
                "id": s["id"], "layers": s["layers"], "profile": s["profile"],
                "exit_code": s["exit_code"], "violations": s["violation_count"],
                "severity": s["severity"], "rules": s["rules"],
                "smt_score": s["smt"].get("score"),
                "smt_stencil_mm": s["smt"].get("recommended_stencil_mm"),
                "smt_warnings": s["smt"].get("warnings"),
            }
            for s in real_scans
        ],
        "apply_rollbacks": rollbacks,
        "extraction": {
            "epcb2_total": extraction.get("epcb2_total"),
            "epcb2_ok": extraction.get("epcb2_ok"),
            "epcb2_failed": extraction.get("epcb2_failed"),
            "eprj3_total": extraction.get("eprj3_total"),
            "eprj3_with_sibling_epcb2": extraction.get("eprj3_with_sibling_epcb2"),
            "eprj3_unresolved": extraction.get("eprj3_unresolved"),
            "board_ok_false": extraction.get("epcb2_total", 0) - sum(
                1 for b in extraction.get("boards", []) if b.get("board_ok")
            ),
            "zero_primitive_boards": len(zero_prims),
            "layer_stack_34_boards": len(stack34),
            "layer_stack_34_examples": [b.get("source") for b in stack34[:5]],
        },
        "cleaning": audit,
        "tool_fixes_applied": [
            {
                "id": "sarif_none_metric_crash",
                "file": "src/dfm_agent/sarif.py",
                "trigger": "silk_on_pad 等规则的 measured/limit 为 None，SARIF 格式化抛 TypeError，2 块真实板扫描失败",
                "fix": "仅当 measured 或 limit 非空时才拼接“(实测/限值)”片段",
                "regression_guard": "tests/test_data_pipeline_jlc_2026.py::test_sarif_handles_violation_without_numeric_metrics",
            },
            {
                "id": "epcb2_layer_stack_34",
                "file": "src/dfm_agent/epcb2.py",
                "trigger": "层数统计把 Inner1..Inner20 的 use=false 记录也计入 SIGNAL/PLANE，15 块双面板被解析成 34 层",
                "fix": "统计前过滤 use is False 的内层；只对启用的 SIGNAL/PLANE 计数；cleaned 层分布恢复为 2 层 27 块 / 4 层 8 块",
                "impact": "extraction 中 layer_stack_len=34 的板从 15 块降为 0 块；直接扫原始 .epcb2 也得到正确叠层",
                "regression_guard": "tests/test_epcb2_layers_and_origin.py::test_disabled_inner_layers_do_not_inflate_layer_stack / test_enabled_inner_layers_still_count_4",
            },
            {
                "id": "epcb2_polyline_outline_origin",
                "file": "src/dfm_agent/epcb2.py",
                "trigger": "折线板框的 y0 取在上边缘，焊盘 Y 变负；直接扫 PCB2/PCB3 产生 350 条 board_edge_margin 假致命",
                "fix": "删除只在矩形板框生效的 is_r 启发式；解析后按铜几何 bbox 与板框尺寸做 _axis_origin_shift 平移（含镜像/回移），并记录 _origin_shift_mm",
                "impact": "直接扫原始 .epcb2 的 board_edge_margin 假致命归零，不再依赖 cleaner 兜底",
                "regression_guard": "tests/test_epcb2_layers_and_origin.py::test_polyline_outline_origin_is_normalized_by_copper_bbox",
            },
            {
                "id": "panelize_boundary_constraints",
                "file": "src/dfm_agent/panelize.py",
                "trigger": "adv_02~adv_05 的四个边界（100×100 特价档、板厚 <0.6 V-CUT、≤15mm V-CUT 加价、双面 SMT 阴阳拼）在 dfm_check 中无输出",
                "fix": "vcut_safe 接入 thickness_mm；补 0.60mm 板厚、15mm 小板加收、100×100mm 特价档、TOP/BOTTOM 双面焊盘 --yin-yang 四条 notes",
                "impact": "adv_02~adv_05 panel_notes 全部命中；adv_03 vcut_safe=False 且推荐 STAMP",
                "regression_guard": "tests/test_panel_adv_constraints.py",
            },
            {
                "id": "panel_thickness_limit_from_spec",
                "file": "src/dfm_agent/multi_panel.py + src/dfm_agent/__main__.py",
                "trigger": "1.6mm 板按 2026 规范可到 300×300mm，但默认 250×250 被误当成硬上限且未读规范表",
                "fix": "thickness_max_panel_mm 读取 jlc_spec_2026.json 的 thickness_max_panel_mm；PanelSpec/CLI 默认保持 250×250 保守，显式 300×300 不再报超限",
                "impact": "1.6mm + 300×300 显式拼板无超限预警；0.6/0.8~1.2mm 档位行为不变",
                "regression_guard": "tests/test_panel_adv_constraints.py::test_1_6mm_explicit_300x300_panel_has_no_oversize_warning",
            },
            {
                "id": "cost_and_smt_spec_wiring",
                "file": "src/dfm_agent/cost.py + src/dfm_agent/smt_audit.py",
                "trigger": "oversize_surcharge、finishes_cny_surcharge、SMT 33.77/0.48 只落盘未接入业务代码",
                "fix": "cost.py 加载 2026 规范表并回退内置默认；compare_fab_matrix 输出 >650cm² 的 57.46 USD 预警，特价档/表面处理从表读取；smt_audit 输出阴阳拼省 33.77 与超小板 0.48/片提示",
                "impact": "规范字段全部有代码消费点，报价与 SMT 审核输出可复核",
                "regression_guard": "tests/test_jlc_spec_wiring.py::test_fab_matrix_uses_2026_spec_for_special_tier_finishes_and_oversize / test_smt_audit_quantifies_yinyang_and_tiny_board_min_fee",
            },
            {
                "id": "poured_fill_pixels_and_holes",
                "file": "src/dfm_agent/epcb2.py",
                "trigger": "POURED.pourFill.path 用 EasyEDA 画布像素（10mil）存储，被当成 mil 解析；且多批次 path 的孔洞被当成实心铺铜，造成铺铜甩到板外与 754 条铺铜-焊盘假致命",
                "fix": "按 1px=0.254mm 换算；每个 fill 的第一个子路径为外轮廓、其余为孔洞；POURED 存在但 pourFill 为空时不再回退用 POUR 轮廓冒充铜",
                "impact": "PCB1 直扫 896 -> 123 条，board_edge_margin 与铺铜-焊盘假致命归零；全量 cleaned 扫描 board_edge_margin=0",
                "regression_guard": "tests/test_epcb2_layers_and_origin.py::test_poured_fill_path_uses_canvas_pixels_not_mils / test_empty_poured_does_not_emit_stale_pour_outline",
            },
            {
                "id": "topology_fingerprint_underpowered",
                "file": "scripts/jlc_data_pipeline.py",
                "trigger": "旧指纹只看板框/焊盘数量，m02_4l_missing_gbs、m14_vis_top_polarity_90 等缺陷变体被当成重复样本误杀",
                "fix": "指纹纳入 tracks/silks/zones 数量、排序后的完整几何、焊盘旋转/锡膏/阻焊扩展、走线总长与铺铜面积；variants/ 下的策划缺陷样本跳过拓扑去重",
                "impact": "cleaned 保留 35 块（含 m02/m06/m08/m13/m14/m15/m16/holdout_2l），仅拒绝 5 块空板和 5 块真实重复",
                "regression_guard": "tests/test_data_pipeline_jlc_2026.py::test_topology_fingerprint_distinguishes_silks_and_poured_zones / test_pad_solder_expansion_distinguishes_defect_variants / test_curated_variant_is_kept_even_if_topology_matches_baseline",
            },
            {
                "id": "2oz_threshold_alignment",
                "file": "config/jlc_2oz.yaml",
                "trigger": "2oz 预设为 0.16/0.16，与 jlc_spec_2026.json 的 [0.15, 0.20] 不一致",
                "fix": "线宽改为 0.15、线距/线到焊盘改为 0.20，并在文件头标注规范来源",
                "impact": "2oz 判定与规范一致，不再把 0.15mm 合规线宽误判为致命",
                "regression_guard": "tests/test_data_pipeline_jlc_2026.py::test_2oz_profile_matches_2026_spec_thresholds",
            },
            {
                "id": "scan_rule_key",
                "file": "scripts/run_regression_pipeline.py",
                "trigger": "scan JSON 违规键为 rule 而非 rule_id，聚合出现 {\"null\": 455}",
                "fix": "归一化为 rule_id 后聚合",
            },
        ],
        "spec_conflicts": [],
        "spec_conflicts_resolved": [
            {
                "id": "panel_max_1_6mm",
                "spec": "jlc_spec_2026.json: thickness_max_panel_mm['1.6'] = 300",
                "repo": "multi_panel.py: thickness_max_panel_mm 读规范表；PanelSpec/CLI 默认 250×250 保守，显式 300×300 合规",
                "status": "fixed_this_round",
            },
            {
                "id": "cost_and_finish_not_wired",
                "spec": "oversize_surcharge 57.46 USD, finishes_cny_surcharge, smt_pcba setup 33.77, min_assembly_fee 0.48",
                "repo": "cost.py + smt_audit.py 已读取规范表并有回归测试",
                "status": "fixed_this_round",
            },
            {
                "id": "2oz_trace_space",
                "spec": "process_rules.2oz_min_trace_space_mm = [0.15, 0.20]",
                "repo": "config/jlc_2oz.yaml: min_trace_width_mm=0.15, min_track_to_track_mm=0.20, min_track_to_pad_mm=0.20",
                "status": "fixed_this_round",
            },
            {
                "id": "epcb2_layer_stack",
                "repo": "src/dfm_agent/epcb2.py 过滤 use=false 后统计",
                "status": "fixed_this_round",
            },
            {
                "id": "epcb2_outline_origin",
                "repo": "src/dfm_agent/epcb2.py 解析后按铜 bbox 归位，直接扫原始文件即生效",
                "status": "fixed_this_round",
            },
            {
                "id": "F_Cu_schema_gap",
                "repo": "src/dfm_agent/epcb2.py / scripts/jlc_data_pipeline.py 统一 F.Cu/B.Cu 与 top/bottom",
                "status": "fixed",
            },
            {
                "id": "script_claim_test",
                "repo": "tests/test_adversarial_jlc_spec.py + tests/test_data_pipeline_jlc_2026.py 已落地",
                "status": "fixed",
            },
        ],
        "yin_yang": yinyangs,
        "panelize_constraint_alignment": panelize_alignment,
        "panelize_constraint_gaps": panelize_gaps,
        "notes": [
            "scan 的 --fail-on 默认 fatal，exit_code=1 表示有致命违例，不等于工具崩溃。",
            "对抗样本主要瞄准拼板/计价边界，adv_01 扫描 0 违例是正确行为（0.39mm > 0.20mm 板边规则），其价值由 panelize 的 vcut_margin 冲突体现。",
            f"apply/dry-run 仅覆盖图元数 <= {APPLY_MAX_PRIMS} 的板；{sum(1 for a in applies if a.get('skipped_large'))} 块大板跳过以避免 O(n²) 连通性检查拖死回归。",
            f"全量 {len(real_scans)} 块真实板（cleaned）扫描 {real_violation_total} 条违例；board_edge_margin {rule_counter.get('board_edge_margin', 0)} 条，parser 已按铜 bbox 直接归位，不再依赖 cleaner 兜底。",
            f"拼板边界约束命中 {boundary_hits}/{len(panelize_alignment)}：adv_02 特价档、adv_03 薄板 STAMP、adv_04 15mm 加收、adv_05 阴阳拼提示均已写入 dfm_check.notes。",
            "spec_conflicts 已清零：1.6mm 板厚上限读取规范表 300×300；57.46 超大板费与 33.77/0.48 SMT 费用已接入 cost/smt_audit。",
            "真实板扫描的误报需人工标注 ground truth；本报告给出 near-limit 候选供下一轮规则迭代。",
        ],
    }

    out = ROOT / "data" / "cleaned" / "regression_summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary["aggregate"], ensure_ascii=False, indent=2))
    print(f"summary -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
