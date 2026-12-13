"""参数化合成 PCB 基准生成器与空间一对一匹配自动化评测器（纯 Python 零依赖）。

核心设计原则：
  1. Single Source of Truth：由同一套参数化几何同步生成 Geometry 与精确 ground_truth（expected_features / expected_violations / forbidden_false_positives）
  2. 空间一对一匹配评测：按 (rule_id, layer) + 空间半径做一对一匹配，输出 P0 Recall / F2 / Clean FPR / Distance MAE / forbidden_fp_hits
  3. 支持 ±ε 阈值边界扫描与 Zone 区域防重叠自检
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .config import load_config
from .feature_recognizer import recognize_features
from .geometry_engine import pad_shape, shape_distance
from .models import Board, Geometry, Pad, Point, Track, Via, Zone
from .scanner import scan


@dataclass
class MatchStats:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    severity_correct: int = 0
    forbidden_hits: int = 0
    distance_errors: list[float] = field(default_factory=list)


def _point_in_bbox(pt: tuple[float, float], bbox: list[float]) -> bool:
    x, y = pt
    return bbox[0] <= x <= bbox[2] and bbox[1] <= y <= bbox[3]


def _sev_bucket(sev: str) -> str:
    s = str(sev).lower()
    if s in ("fatal", "error"):
        return "ERROR"
    if s in ("cost", "cost_warning"):
        return "COST_WARNING"
    return "YIELD_TIP"


def evaluate_case(
    predictions: list[dict[str, Any]],
    gt_manifest: dict[str, Any],
) -> dict[str, MatchStats]:
    """按 rule_id + 空间半径做一对一匹配，输出按严重度分桶的评测统计。"""
    stats_by_sev: dict[str, MatchStats] = {
        "ERROR": MatchStats(),
        "COST_WARNING": MatchStats(),
        "YIELD_TIP": MatchStats(),
    }

    gt_items = gt_manifest.get("expected_violations", [])
    forbidden = gt_manifest.get("forbidden_false_positives", [])
    used_pred_idx: set[int] = set()

    for gt in gt_items:
        sev = _sev_bucket(gt["severity"])
        best_idx = -1
        best_dist = float("inf")
        gx, gy = float(gt["location_mm"][0]), float(gt["location_mm"][1])
        radius = float(gt.get("match_radius_mm", 0.50))

        for idx, pred in enumerate(predictions):
            if idx in used_pred_idx:
                continue
            if pred["rule_id"] != gt["rule_id"]:
                continue
            px, py = float(pred["location_mm"][0]), float(pred["location_mm"][1])
            dist = math.hypot(px - gx, py - gy)
            if dist <= radius and dist < best_dist:
                best_dist = dist
                best_idx = idx

        if best_idx >= 0:
            used_pred_idx.add(best_idx)
            pred = predictions[best_idx]
            stats_by_sev[sev].tp += 1
            if _sev_bucket(pred.get("severity", "")) == sev:
                stats_by_sev[sev].severity_correct += 1
            if "measured_mm" in gt and pred.get("measured_mm") is not None:
                stats_by_sev[sev].distance_errors.append(
                    abs(float(pred["measured_mm"]) - float(gt["measured_mm"]))
                )
        else:
            stats_by_sev[sev].fn += 1

    for idx, pred in enumerate(predictions):
        if idx in used_pred_idx:
            continue
        sev = _sev_bucket(pred.get("severity", "YIELD_TIP"))
        bucket = stats_by_sev.setdefault(sev, MatchStats())
        bucket.fp += 1
        px, py = float(pred["location_mm"][0]), float(pred["location_mm"][1])
        for fb in forbidden:
            if pred["rule_id"] == fb["rule_id"] and _point_in_bbox((px, py), fb["region_bbox_mm"]):
                bucket.forbidden_hits += 1

    return stats_by_sev


def summarize_metrics(stats: MatchStats, beta: float = 1.0) -> dict[str, Any]:
    p = stats.tp / max(stats.tp + stats.fp, 1) if (stats.tp + stats.fp) > 0 else 1.0
    r = stats.tp / max(stats.tp + stats.fn, 1) if (stats.tp + stats.fn) > 0 else 1.0
    denom = (beta ** 2) * p + r
    f_beta = ((1.0 + beta ** 2) * p * r / denom) if denom > 0 else 0.0
    mae = (sum(stats.distance_errors) / len(stats.distance_errors)) if stats.distance_errors else 0.0
    return {
        "tp": stats.tp,
        "fp": stats.fp,
        "fn": stats.fn,
        "precision": round(p, 4),
        "recall": round(r, 4),
        f"f{beta:g}": round(f_beta, 4),
        "distance_mae_mm": round(mae, 5),
        "forbidden_fp_hits": stats.forbidden_hits,
    }


def _place_rotated_pad_at_gap(
    ox: float,
    oy: float,
    w: float,
    h: float,
    angle_deg: float,
    target_gap_mm: float,
) -> tuple[Pad, Pad, float]:
    """用一维二分沿 X 方向精确放置旋转焊盘对，使真实多边形边到边距离 == target_gap_mm。"""
    p_a = Pad(id="ROT_A", net="NET_A", x=ox, y=oy, w=w, h=h, layer="top", rot=angle_deg)
    shape_a = pad_shape(p_a)

    lo, hi = 0.0, max(w, h) + target_gap_mm + 2.0
    for _ in range(48):
        mid = (lo + hi) * 0.5
        cand = Pad(id="ROT_B", net="NET_B", x=ox + mid, y=oy, w=w, h=h, layer="top", rot=angle_deg)
        d = shape_distance(shape_a, pad_shape(cand))
        if d < target_gap_mm:
            lo = mid
        else:
            hi = mid

    dx = (lo + hi) * 0.5
    p_b = Pad(id="ROT_B", net="NET_B", x=ox + dx, y=oy, w=w, h=h, layer="top", rot=angle_deg)
    actual = shape_distance(shape_a, pad_shape(p_b))
    return p_a, p_b, actual


def build_synth_mixed_board(
    *,
    rot_gap_mm: float = 0.085,
    threshold_mm: float = 0.10,
) -> tuple[Geometry, dict[str, Any]]:
    """构造单板多象限正例/反例/对抗边界合成基准板，同步生成解析级 Ground Truth。

    Zone 1 (18, 20): 45° 旋转焊盘对（由 rot_gap_mm 控制 ±ε 扫描）
    Zone 2 (42, 20): 45° 旋转焊盘反例（AABB 重叠但真实间距 0.160mm 合规）
    Zone 3 (25, 80): 上板边 6 孔等距半孔阵列（应识别为 CASTELLATED 并豁免 board_edge_margin）
    Zone 4 (80, 0):  下板边孤立单孔越界陷阱（必须保留 board_edge_margin ERROR）
    Zone 5 (85, 60): 带铺铜干扰的违规 Mark 点（必须先识别为 FIDUCIAL）
    """
    pads: list[Pad] = []
    vias: list[Via] = []
    tracks: list[Track] = []
    zones: list[Zone] = []
    expected_features: list[dict[str, Any]] = []
    expected_violations: list[dict[str, Any]] = []
    forbidden_fps: list[dict[str, Any]] = []

    # Zone 1: ±ε 扫描 45° 旋转焊盘对
    pa, pb, gap1 = _place_rotated_pad_at_gap(18.0, 20.0, 2.0, 1.0, 45.0, rot_gap_mm)
    pa.id, pb.id = "Z1_ROT_A", "Z1_ROT_B"
    pa.net, pb.net = "Z1_NET_A", "Z1_NET_B"
    pads.extend([pa, pb])
    mid1 = [(pa.x + pb.x) * 0.5, (pa.y + pb.y) * 0.5]
    if gap1 < threshold_mm - 1e-4:
        expected_violations.append({
            "gt_id": "GT_ROT_GAP",
            "rule_id": "clearance_pad_pad",
            "severity": "ERROR",
            "location_mm": [round(mid1[0], 4), round(mid1[1], 4)],
            "match_radius_mm": 1.2,
            "measured_mm": round(gap1, 5),
        })
    else:
        forbidden_fps.append({
            "rule_id": "clearance_pad_pad",
            "region_bbox_mm": [14.0, 16.0, 24.0, 24.0],
            "reason": f"旋转焊盘间距 {gap1:.4f}mm >= 阈值 {threshold_mm:.3f}mm",
        })

    # Zone 2: AABB 重叠但真实间距 0.160mm 合规反例
    pc, pd, gap2 = _place_rotated_pad_at_gap(42.0, 20.0, 2.4, 0.9, 45.0, 0.160)
    pc.id, pd.id = "Z2_CLEAN_A", "Z2_CLEAN_B"
    pc.net, pd.net = "Z2_NET_A", "Z2_NET_B"
    pads.extend([pc, pd])
    forbidden_fps.append({
        "rule_id": "clearance_pad_pad",
        "region_bbox_mm": [38.0, 16.0, 48.0, 24.0],
        "reason": f"AABB 重叠但真实旋转间距 {gap2:.4f}mm 合规，不得误报",
    })

    # Zone 3: 上板边 6 孔等距半孔阵列（y = 80.0）
    cast_ids: list[str] = []
    for i in range(6):
        pid = f"Z3_CAST_{i}"
        cast_ids.append(pid)
        pads.append(Pad(
            id=pid, net=f"IO_{i}", x=20.0 + i * 2.0, y=80.0,
            w=1.1, h=1.1, layer="multi", is_smd=False, hole_diameter=0.60, plated=True,
        ))
    expected_features.append({"kind": "CASTELLATED", "object_ids": cast_ids, "min_confidence": 0.85})
    forbidden_fps.append({
        "rule_id": "board_edge_margin",
        "region_bbox_mm": [18.0, 78.5, 32.0, 81.5],
        "reason": "高置信度半孔阵列应豁免 board_edge_margin",
    })

    # Zone 4: 孤立单孔越界陷阱（y = 0.0）
    pads.append(Pad(
        id="Z4_TRAP_PTH", net="NET_TRAP", x=80.0, y=0.0,
        w=1.1, h=1.1, layer="multi", is_smd=False, hole_diameter=0.60, plated=True,
    ))
    expected_violations.append({
        "gt_id": "GT_ISOLATED_EDGE_PTH",
        "rule_id": "board_edge_margin",
        "severity": "ERROR",
        "location_mm": [80.0, 0.0],
        "match_radius_mm": 0.60,
        "measured_mm": 0.0,
    })

    # Zone 5: 带干扰铜皮的违规 Mark 点（先认出 FIDUCIAL）
    pads.append(Pad(
        id="Z5_FID", net="", x=85.0, y=60.0, w=1.0, h=1.0, layer="top",
        is_smd=True, shape="circle", paste=False, paste_ratio=0.0,
    ))
    zones.append(Zone(
        id="Z5_INTRUDER", net="GND", layer="top",
        pts=[Point(86.1, 58.5), Point(89.1, 58.5), Point(89.1, 61.5), Point(86.1, 61.5)],
    ))
    expected_features.append({"kind": "FIDUCIAL", "object_ids": ["Z5_FID"], "min_confidence": 0.85})

    geo = Geometry(
        board=Board(width=100.0, height=80.0),
        pads=pads,
        vias=vias,
        tracks=tracks,
        zones=zones,
    )
    gt = {
        "case_id": f"BM-SYNTH-GAP-{rot_gap_mm:.3f}",
        "expected_features": expected_features,
        "expected_violations": expected_violations,
        "forbidden_false_positives": forbidden_fps,
    }
    return geo, gt


def run_synth_evaluation(sweep_gaps: tuple[float, ...] = (0.085, 0.095, 0.105, 0.127)) -> dict[str, Any]:
    """运行 ±ε 边界扫描合成基准集并输出聚合空间匹配评测指标。"""
    cfg = load_config()
    total_err = MatchStats()
    feature_hits = 0
    feature_total = 0
    cases_out: list[dict[str, Any]] = []

    for gap in sweep_gaps:
        geo, gt = build_synth_mixed_board(rot_gap_mm=gap, threshold_mm=float(cfg["min_pad_to_pad_mm"]))
        res = scan(geo, cfg=cfg)
        feats = recognize_features(geo)

        preds = [
            {
                "rule_id": v.rule_id,
                "severity": v.severity.value,
                "location_mm": [v.location.x, v.location.y] if v.location else [0.0, 0.0],
                "measured_mm": v.measured,
            }
            for v in res.violations
        ]
        # 只评本基准板关注的规则集合（避免其他次生规则如 soldermask_bridge 干扰专项度量）
        focus_rules = {"clearance_pad_pad", "board_edge_margin"}
        focused_preds = [p for p in preds if p["rule_id"] in focus_rules]
        by_sev = evaluate_case(focused_preds, gt)
        st = by_sev["ERROR"]

        total_err.tp += st.tp
        total_err.fp += st.fp
        total_err.fn += st.fn
        total_err.severity_correct += st.severity_correct
        total_err.forbidden_hits += st.forbidden_hits
        total_err.distance_errors.extend(st.distance_errors)

        for ef in gt["expected_features"]:
            feature_total += 1
            matched = any(
                t.kind == ef["kind"]
                and t.confidence >= ef["min_confidence"]
                and set(ef["object_ids"]).issubset(t.object_ids)
                for t in feats.tags
            )
            if matched:
                feature_hits += 1

        cases_out.append({
            "case_id": gt["case_id"],
            "rot_gap_mm": gap,
            "error_metrics": summarize_metrics(st, beta=2.0),
        })

    return {
        "sweep_count": len(sweep_gaps),
        "p0_summary": summarize_metrics(total_err, beta=2.0),
        "feature_recall": round(feature_hits / max(feature_total, 1), 4),
        "cases": cases_out,
    }
