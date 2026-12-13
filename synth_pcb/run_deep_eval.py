"""深度自动化评测驱动：用 synth_pcb 基准同时压测 dfm-guard 的 --geometry 与 --project (.eprj3/.epcb2) 双轨引擎。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

from dfm_agent.benchmark_eval import MatchStats, evaluate_case, summarize_metrics
from dfm_agent.config import load_config
from dfm_agent.extractor import load_geometry
from dfm_agent.feature_recognizer import recognize_features
from dfm_agent.fixer import generate_fixes
from dfm_agent.scanner import scan
from dfm_agent.smt_audit import audit_smt_readiness


def _normalize_gt_for_dfm(gt_raw: dict[str, Any]) -> dict[str, Any]:
    """把 synth_pcb 的 rule_id 映射为 dfm-guard 规则 ID（优先用 dfm_rule_id）。"""
    ev = []
    for item in gt_raw.get("expected_violations", []):
        c = dict(item)
        c["rule_id"] = item.get("dfm_rule_id") or item["rule_id"]
        ev.append(c)
    fb = []
    for item in gt_raw.get("forbidden_false_positives", []):
        c = dict(item)
        c["rule_id"] = item.get("dfm_rule_id") or item["rule_id"]
        fb.append(c)
    return {
        "case_id": gt_raw["case_id"],
        "expected_features": gt_raw.get("expected_features", []),
        "expected_violations": ev,
        "forbidden_false_positives": fb,
    }


def eval_single_track(
    geo,
    gt: dict[str, Any],
    cfg: dict[str, Any],
    track_name: str,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    res = scan(geo, cfg=cfg)
    feats = recognize_features(geo)
    smt = audit_smt_readiness(geo, region="cn", cfg=cfg)
    fixes = generate_fixes(res.violations, geo, cfg)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    preds: list[dict[str, Any]] = [
        {
            "rule_id": v.rule_id,
            "severity": v.severity.value,
            "location_mm": [v.location.x, v.location.y] if v.location else [0.0, 0.0],
            "measured_mm": v.measured,
            "objects": v.objects,
            "message": v.message,
        }
        for v in res.violations
    ]
    # 把 SMT Mark 点禁布区违例也纳入预测集合，以完整评测 fiducial_keepout_trap
    for fkv in smt.fiducial_keepout_violations:
        fid_id = fkv.get("fiducial_id")
        pad = next((p for p in geo.pads if p.id == fid_id), None)
        loc = [pad.x, pad.y] if pad else [0.0, 0.0]
        preds.append({
            "rule_id": "smt_fiducial_keepout",
            "severity": "fatal",
            "location_mm": loc,
            "measured_mm": fkv.get("measured_mm", fkv.get("clearance_mm")),
            "objects": [fid_id],
            "message": f"Mark 点 {fid_id} 禁布区侵入",
        })
    for pv in smt.pofv_to_pth_violations:
        preds.append({
            "rule_id": "smt_pofv_to_pth",
            "severity": "fatal",
            "location_mm": [pv["x"], pv["y"]],
            "measured_mm": pv.get("measured_mm"),
            "objects": [pv.get("via_id"), pv.get("pth_id")],
            "message": f"盘中孔 {pv.get('via_id')} 距插件孔 {pv.get('pth_id')} <= 1.0mm",
        })
    for issue in smt.fiducial_layout_issues:
        if issue.get("kind") == "edge_distance":
            preds.append({
                "rule_id": "smt_fiducial_edge",
                "severity": "fatal",
                "location_mm": [issue["x"], issue["y"]],
                "measured_mm": issue.get("measured_mm"),
                "objects": [issue.get("fiducial_id")],
                "message": issue.get("message", ""),
            })

    focus_rules = {
        item["rule_id"]
        for item in (gt["expected_violations"] + gt["forbidden_false_positives"])
    }
    focused_preds = [p for p in preds if p["rule_id"] in focus_rules]
    by_sev = evaluate_case(focused_preds, gt)
    err_stats = by_sev["ERROR"]

    # 定位具体漏报（FN）与禁止误报（Forbidden FP）明细
    fn_details = []
    for ev in gt["expected_violations"]:
        gx, gy = float(ev["location_mm"][0]), float(ev["location_mm"][1])
        rad = float(ev.get("match_radius_mm", 0.5))
        hit = any(
            p["rule_id"] == ev["rule_id"]
            and math.hypot(p["location_mm"][0] - gx, p["location_mm"][1] - gy) <= rad
            for p in focused_preds
        )
        if not hit:
            fn_details.append({
                "gt_id": ev.get("gt_id"),
                "rule_id": ev["rule_id"],
                "location_mm": ev["location_mm"],
                "measured_mm": ev.get("measured_mm"),
                "tags": ev.get("tags", []),
            })

    fp_forbidden_details = []
    for p in focused_preds:
        px, py = p["location_mm"]
        for fb in gt["forbidden_false_positives"]:
            x0, y0, x1, y1 = fb["region_bbox_mm"]
            if p["rule_id"] == fb["rule_id"] and x0 <= px <= x1 and y0 <= py <= y1:
                fp_forbidden_details.append({
                    "rule_id": p["rule_id"],
                    "location_mm": p["location_mm"],
                    "measured_mm": p.get("measured_mm"),
                    "objects": p.get("objects"),
                    "reason": fb.get("reason"),
                })

    # 特征识别评测
    feat_hits = 0
    feat_misses = []
    for ef in gt["expected_features"]:
        kind = ef["kind"]
        min_conf = float(ef.get("min_confidence", 0.85))
        if "object_ids" in ef:
            matched = any(
                t.kind == kind and t.confidence >= min_conf and set(ef["object_ids"]).issubset(t.object_ids)
                for t in feats.tags
            )
        elif "center_mm" in ef:
            cx, cy = ef["center_mm"]
            tol = float(ef.get("center_tol_mm", 0.15))
            matched = any(
                t.kind == kind and t.confidence >= min_conf and math.hypot(t.center[0] - cx, t.center[1] - cy) <= tol
                for t in feats.tags
            )
        else:
            matched = any(t.kind == kind and t.confidence >= min_conf for t in feats.tags)
        if matched:
            feat_hits += 1
        else:
            feat_misses.append(ef)

    return {
        "track": track_name,
        "elapsed_ms": round(elapsed_ms, 2),
        "geo_stats": geo.stats(),
        "total_violations": len(res.violations),
        "fixes_generated": len(fixes),
        "error_metrics": summarize_metrics(err_stats, beta=2.0),
        "feature_recall": round(feat_hits / max(len(gt["expected_features"]), 1), 4),
        "fn_details": fn_details,
        "fp_forbidden_details": fp_forbidden_details,
        "feature_misses": feat_misses,
    }


def run_suite(manifest_path: Path, profile_override: str | None = None) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    results = []
    agg_geom = MatchStats()
    agg_eprj = MatchStats()

    for entry in manifest:
        gt_raw = json.loads(Path(entry["ground_truth"]).read_text(encoding="utf-8"))
        gt = _normalize_gt_for_dfm(gt_raw)
        profile = profile_override or entry.get("profile") or "jlc_4layer"
        cfg = load_config(profile=profile)

        # 轨道 A: --geometry (extracted.json)
        geo_a = load_geometry(snapshot=Path(entry["extracted_json"]))
        res_a = eval_single_track(geo_a, gt, cfg, "extracted_json")

        # 轨道 B: --project (.eprj3 离线 .epcb2 解析)
        geo_b = load_geometry(project=Path(entry["eprj3"]), exe="/nonexistent/force-offline")
        res_b = eval_single_track(geo_b, gt, cfg, "eprj3_offline")

        for agg, r in [(agg_geom, res_a), (agg_eprj, res_b)]:
            m = r["error_metrics"]
            agg.tp += m["tp"]
            agg.fp += m["fp"]
            agg.fn += m["fn"]
            agg.forbidden_hits += m["forbidden_fp_hits"]
            if m["distance_mae_mm"] > 0:
                agg.distance_errors.append(m["distance_mae_mm"])

        results.append({
            "case_id": entry["case_id"],
            "profile": profile,
            "extracted_json": res_a,
            "eprj3_offline": res_b,
        })

    return {
        "manifest": str(manifest_path),
        "case_count": len(results),
        "summary_extracted_json": summarize_metrics(agg_geom, beta=2.0),
        "summary_eprj3_offline": summarize_metrics(agg_eprj, beta=2.0),
        "cases": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="运行 synth_pcb x dfm-guard 双轨深度评测")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--profile", type=str, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    report = run_suite(args.manifest, profile_override=args.profile)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=" * 72)
    print(f"Suite: {args.manifest} ({report['case_count']} cases)")
    print("  [Track A: extracted.json] ", report["summary_extracted_json"])
    print("  [Track B: eprj3_offline ] ", report["summary_eprj3_offline"])
    print("-" * 72)
    for c in report["cases"]:
        a = c["extracted_json"]
        b = c["eprj3_offline"]
        print(
            f"  {c['case_id']:30s} | "
            f"JSON: TP={a['error_metrics']['tp']} FN={a['error_metrics']['fn']} "
            f"FP={a['error_metrics']['fp']} FFP={a['error_metrics']['forbidden_fp_hits']} "
            f"MAE={a['error_metrics']['distance_mae_mm']:.5f} Feat={a['feature_recall']:.2f} | "
            f"EPRJ3: TP={b['error_metrics']['tp']} FN={b['error_metrics']['fn']} "
            f"FP={b['error_metrics']['fp']} FFP={b['error_metrics']['forbidden_fp_hits']} "
            f"MAE={b['error_metrics']['distance_mae_mm']:.5f} Feat={b['feature_recall']:.2f}"
        )
        if a["fn_details"]:
            print(f"      JSON  FN: {a['fn_details']}")
        if a["fp_forbidden_details"]:
            print(f"      JSON  FFP: {a['fp_forbidden_details']}")
        if a["feature_misses"]:
            print(f"      JSON  FeatMiss: {a['feature_misses']}")
        if b["fn_details"]:
            print(f"      EPRJ3 FN: {b['fn_details']}")
        if b["fp_forbidden_details"]:
            print(f"      EPRJ3 FFP: {b['fp_forbidden_details']}")
        if b["feature_misses"]:
            print(f"      EPRJ3 FeatMiss: {b['feature_misses']}")
    print("=" * 72)


if __name__ == "__main__":
    main()
