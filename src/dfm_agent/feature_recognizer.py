"""PCB 语义特征识别器（纯 Python 零依赖预处理层）。

在物理 DFM 规则执行前识别五类刻意设计的工程特征，并通过置信度门控降低误报：
  1. CASTELLATED（半孔阵列）：被板框切穿的共线等距金属化 PTH
  2. MOUSE_BITE（邮票孔）：板边/槽口处紧密共线聚簇的无网络小孔
  3. GOLD_FINGER（金手指）：垂直贴近直板边的高长宽比 SMD 焊盘阵列（兼容防呆缺口）
  4. FIDUCIAL（Mark 点）：孤立圆形无钢网 SMD + 同心大倍径阻焊开窗（不以周围无铜为前提）
  5. THERMAL_PAD（散热焊盘）：封装中心/功率大面积 SMD + 内部同网热过孔阵

置信度分级策略：
  - confidence >= 0.85（CONFIRMED）：豁免对应通用规则误报，并路由至专项规则
  - 0.55 <= confidence < 0.85（CANDIDATE）：不静默豁免，仅输出特征提示供人工确认
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .models import Board, Geometry, Pad, Via, is_through_pad


@dataclass
class FeatureTag:
    kind: str  # CASTELLATED | MOUSE_BITE | GOLD_FINGER | FIDUCIAL | THERMAL_PAD
    object_ids: set[str]
    confidence: float
    exempt_rules: set[str] = field(default_factory=set)
    routed_rules: set[str] = field(default_factory=set)
    reason: str = ""
    layer: str = "multi"
    center: tuple[float, float] = (0.0, 0.0)
    edge: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "object_ids": sorted(self.object_ids),
            "confidence": round(self.confidence, 3),
            "exempt_rules": sorted(self.exempt_rules),
            "routed_rules": sorted(self.routed_rules),
            "reason": self.reason,
            "layer": self.layer,
            "center_mm": [round(self.center[0], 3), round(self.center[1], 3)],
            **({"edge": self.edge} if self.edge else {}),
        }


@dataclass
class FeatureReport:
    tags: list[FeatureTag] = field(default_factory=list)

    def exempt_ids_for(self, rule_id: str, min_confidence: float = 0.85) -> set[str]:
        ids: set[str] = set()
        for t in self.tags:
            if t.confidence >= min_confidence and rule_id in t.exempt_rules:
                ids.update(t.object_ids)
        return ids

    def by_kind(self, kind: str, min_confidence: float = 0.55) -> list[FeatureTag]:
        return [t for t in self.tags if t.kind == kind and t.confidence >= min_confidence]

    def to_dict(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for t in self.tags:
            counts[t.kind] = counts.get(t.kind, 0) + 1
        return {
            "total": len(self.tags),
            "by_kind": counts,
            "features": [t.to_dict() for t in self.tags],
        }


def analyze_collinear_array(
    centers: list[tuple[float, float]],
    max_residual_mm: float = 0.05,
    max_pitch_std_mm: float = 0.06,
    min_pitch_mm: float = 0.30,
) -> tuple[bool, float, float]:
    """用 2×2 协方差矩阵闭式 PCA 检验点集是否共线且等距（纯 Python 零依赖）。"""
    n = len(centers)
    if n < 3:
        return False, 0.0, 999.0

    mx = sum(p[0] for p in centers) / n
    my = sum(p[1] for p in centers) / n
    centered = [(p[0] - mx, p[1] - my) for p in centers]

    cxx = sum(x * x for x, _ in centered) / n
    cyy = sum(y * y for _, y in centered) / n
    cxy = sum(x * y for x, y in centered) / n

    # 2×2 对称矩阵主特征向量
    theta = 0.5 * math.atan2(2.0 * cxy, cxx - cyy)
    ax, ay = math.cos(theta), math.sin(theta)
    nx, ny = -ay, ax

    # 若主轴方向方差小于法向，交换
    var_a = sum((x * ax + y * ay) ** 2 for x, y in centered)
    var_n = sum((x * nx + y * ny) ** 2 for x, y in centered)
    if var_n > var_a:
        ax, ay, nx, ny = nx, ny, -ax, -ay

    residuals = [abs(x * nx + y * ny) for x, y in centered]
    if max(residuals) > max_residual_mm:
        return False, 0.0, 999.0

    projs = sorted(x * ax + y * ay for x, y in centered)
    pitches = [projs[i + 1] - projs[i] for i in range(n - 1)]
    mean_pitch = sum(pitches) / len(pitches)
    var_p = sum((dp - mean_pitch) ** 2 for dp in pitches) / len(pitches)
    std_pitch = math.sqrt(var_p)
    return (mean_pitch >= min_pitch_mm and std_pitch <= max_pitch_std_mm), mean_pitch, std_pitch


def cluster_by_distance(items: list[Any], eps_mm: float) -> list[list[Any]]:
    """轻量级欧氏距离连通分量聚类。"""
    n = len(items)
    visited = [False] * n
    clusters: list[list[Any]] = []
    for i in range(n):
        if visited[i]:
            continue
        queue = [i]
        comp: list[Any] = []
        visited[i] = True
        while queue:
            cur = queue.pop()
            comp.append(items[cur])
            cx, cy = float(items[cur].x), float(items[cur].y)
            for j in range(n):
                if not visited[j]:
                    if math.hypot(cx - float(items[j].x), cy - float(items[j].y)) <= eps_mm:
                        visited[j] = True
                        queue.append(j)
        clusters.append(comp)
    return clusters


def _point_to_board_edge(x: float, y: float, board: Board) -> float:
    if board.width <= 0 or board.height <= 0:
        return 1e9
    return min(abs(x), abs(board.width - x), abs(y), abs(board.height - y))


def _nearest_board_edge_name(x: float, y: float, board: Any) -> str:
    if board.width <= 0 or board.height <= 0:
        return ""
    dists = {
        "left": abs(x),
        "right": abs(board.width - x),
        "bottom": abs(y),
        "top": abs(board.height - y),
    }
    return min(dists, key=dists.get)


def _pad_obb_axis(pad: Pad) -> tuple[float, float, tuple[float, float]]:
    """返回焊盘 (长边, 短边, 长轴单位向量)。"""
    w, h = float(pad.w), float(pad.h)
    ang = math.radians(float(getattr(pad, "rot", 0.0) or 0.0))
    if w >= h:
        return w, h, (math.cos(ang), math.sin(ang))
    return h, w, (-math.sin(ang), math.cos(ang))


def _pad_has_connected_track(pad: Pad, geo: Geometry) -> bool:
    rx = max(float(pad.w), float(pad.h)) * 0.5 + 0.05
    px, py = float(pad.x), float(pad.y)
    for tr in geo.tracks:
        if tr.layer != pad.layer and pad.layer != "multi":
            continue
        for pt in tr.pts:
            if math.hypot(float(pt.x) - px, float(pt.y) - py) <= rx:
                return True
    return False


def detect_castellated_and_mouse_bites(geo: Geometry) -> list[FeatureTag]:
    """联合识别半孔（Castellated）与邮票孔（Mouse Bites）。"""
    tags: list[FeatureTag] = []
    board = geo.board
    if board.width <= 0 or board.height <= 0:
        return tags

    # 1) 半孔候选：被外框切穿的金属化 PTH
    cast_cands: list[Pad] = []
    for p in geo.pads:
        drill = float(getattr(p, "hole_diameter", 0.0) or 0.0)
        if getattr(p, "plated", True) and drill >= 0.30:
            dist = _point_to_board_edge(float(p.x), float(p.y), board)
            if dist <= 0.35 * (drill * 0.5) + 1e-6:
                cast_cands.append(p)

    # 按最近板边分桶后再聚类，防止 L/U 形多边半孔模块在转角处被合并成非共线簇导致漏检
    cast_by_edge: dict[str, list[Pad]] = {}
    for p in cast_cands:
        ename = _nearest_board_edge_name(float(p.x), float(p.y), board)
        cast_by_edge.setdefault(ename, []).append(p)

    cast_clusters: list[list[Pad]] = []
    for edge_pads in cast_by_edge.values():
        cast_clusters.extend(cluster_by_distance(edge_pads, eps_mm=4.0))

    for cl in cast_clusters:
        if len(cl) < 3:
            continue
        centers = [(float(p.x), float(p.y)) for p in cl]
        ok, pitch, _ = analyze_collinear_array(centers)
        if not ok:
            continue
        has_nets = any(bool(p.net) for p in cl)
        conf = 0.95 if has_nets else 0.78
        cx = sum(c[0] for c in centers) / len(centers)
        cy = sum(c[1] for c in centers) / len(centers)
        tags.append(FeatureTag(
            kind="CASTELLATED",
            object_ids={p.id for p in cl},
            confidence=conf,
            exempt_rules={"board_edge_margin", "via_annular_ring"} if conf >= 0.85 else set(),
            routed_rules={"JLC-COST-003"},
            reason=f"{len(cl)} 个共线切边金属化半孔，pitch≈{pitch:.2f} mm",
            layer="multi",
            center=(cx, cy),
            edge=_nearest_board_edge_name(cx, cy, board),
        ))

    # 2) 邮票孔候选：小孔径无网络 NPTH（或无焊盘孔）紧密共线聚簇
    mb_cands: list[Any] = []
    for p in geo.pads:
        drill = float(getattr(p, "hole_diameter", 0.0) or 0.0)
        if (not getattr(p, "plated", True) or not p.net) and 0.35 <= drill <= 0.85:
            if not getattr(p, "plated", True) or max(float(p.w), float(p.h)) <= drill + 0.15:
                mb_cands.append(p)
    for v in geo.vias:
        drill = float(v.drill)
        if (not v.net) and 0.35 <= drill <= 0.85 and float(v.pad) <= drill + 0.15:
            mb_cands.append(v)

    for cl in cluster_by_distance(mb_cands, eps_mm=1.5):
        if not (3 <= len(cl) <= 10):
            continue
        centers = [(float(h.x), float(h.y)) for h in cl]
        ok, pitch, _ = analyze_collinear_array(centers)
        if not ok:
            continue
        avg_d = sum(float((getattr(h, "hole_diameter", None) or getattr(h, "drill", 0.0))) for h in cl) / len(cl)
        wall_gap = pitch - avg_d
        near_edge = all(_point_to_board_edge(float(h.x), float(h.y), board) <= 1.2 for h in cl)
        if 0.10 <= wall_gap <= 0.60 and near_edge:
            cx = sum(c[0] for c in centers) / len(centers)
            cy = sum(c[1] for c in centers) / len(centers)
            tags.append(FeatureTag(
                kind="MOUSE_BITE",
                object_ids={h.id for h in cl},
                confidence=0.92,
                exempt_rules={"board_edge_margin", "clearance_via_via"},
                routed_rules={"panel_spacing"},
                reason=f"{len(cl)} 孔密集共线邮票孔桥接，孔壁距≈{wall_gap:.2f} mm",
                layer="multi",
                center=(cx, cy),
            ))

    return tags


def detect_gold_fingers(geo: Geometry) -> list[FeatureTag]:
    """按高长宽比 + 垂直直板边 + 等距排布（兼容防呆缺口）识别金手指。"""
    tags: list[FeatureTag] = []
    board = geo.board
    if board.width <= 0 or board.height <= 0:
        return tags

    # 四条直板边：(边名, 边方向单位向量, 计算焊盘外侧短边到边距离的函数, 投影坐标函数)
    edges = [
        ("bottom", (1.0, 0.0), lambda p, L, W: float(p.y) - L * 0.5, lambda p: float(p.x)),
        ("top", (1.0, 0.0), lambda p, L, W: board.height - (float(p.y) + L * 0.5), lambda p: float(p.x)),
        ("left", (0.0, 1.0), lambda p, L, W: float(p.x) - L * 0.5, lambda p: float(p.y)),
        ("right", (0.0, 1.0), lambda p, L, W: board.width - (float(p.x) + L * 0.5), lambda p: float(p.y)),
    ]

    sin_tol = math.sin(math.radians(3.5))
    for edge_name, (edx, edy), dist_fn, proj_fn in edges:
        by_layer: dict[str, list[Pad]] = {}
        for p in geo.pads:
            if not p.is_smd or float(getattr(p, "hole_diameter", 0.0) or 0.0) > 0:
                continue
            length, width, (ax, ay) = _pad_obb_axis(p)
            if length < 1.8 or width <= 0 or (length / width) < 1.8:
                continue
            # 长轴垂直于板边（点积绝对值 <= sin(3.5°)）
            if abs(ax * edx + ay * edy) > sin_tol:
                continue
            d_edge = dist_fn(p, length, width)
            if -0.2 <= d_edge <= 1.2:
                by_layer.setdefault(p.layer, []).append(p)

        for layer, pads in by_layer.items():
            if len(pads) < 4:
                continue
            pads_sorted = sorted(pads, key=proj_fn)
            coords = [proj_fn(p) for p in pads_sorted]
            gaps = [coords[i + 1] - coords[i] for i in range(len(coords) - 1)]
            sorted_gaps = sorted(g for g in gaps if g > 1e-4)
            if not sorted_gaps:
                continue
            median_pitch = sorted_gaps[len(sorted_gaps) // 2]
            # 允许防呆缺口（gap > 2.2 * median_pitch）将金手指切分为若干等距子段
            sub_arrays: list[list[Pad]] = [[pads_sorted[0]]]
            for idx, g in enumerate(gaps):
                if g > 2.2 * median_pitch:
                    sub_arrays.append([pads_sorted[idx + 1]])
                else:
                    sub_arrays[-1].append(pads_sorted[idx + 1])

            valid_pads: list[Pad] = []
            for sub in sub_arrays:
                if len(sub) >= 3:
                    ok, _, _ = analyze_collinear_array([(float(p.x), float(p.y)) for p in sub], max_residual_mm=0.10, max_pitch_std_mm=0.08)
                    if ok:
                        valid_pads.extend(sub)
                elif len(sub) == 2 and len(sub_arrays) > 1:
                    if abs((proj_fn(sub[1]) - proj_fn(sub[0])) - median_pitch) <= 0.08:
                        valid_pads.extend(sub)

            if len(valid_pads) >= 4:
                cx = sum(float(p.x) for p in valid_pads) / len(valid_pads)
                cy = sum(float(p.y) for p in valid_pads) / len(valid_pads)
                tags.append(FeatureTag(
                    kind="GOLD_FINGER",
                    object_ids={p.id for p in valid_pads},
                    confidence=0.90,
                    exempt_rules={"board_edge_margin"},
                    routed_rules={"JLC-GF-BEVEL"},
                    reason=f"{layer} 面 {edge_name} 边检测到 {len(valid_pads)} 根垂直贴边金手指（支持防呆缺口分段）",
                    layer=layer,
                    center=(cx, cy),
                ))

    return tags


def detect_fiducials(geo: Geometry) -> list[FeatureTag]:
    """按本体结构识别 Mark 点（圆形无钢网 + 同心大阻焊开窗），不以周围无铜为前提。"""
    tags: list[FeatureTag] = []
    for p in geo.pads:
        if not p.is_smd or float(getattr(p, "hole_diameter", 0.0) or 0.0) > 0:
            continue
        length, width, _ = _pad_obb_axis(p)
        if width <= 0 or (length / width) > 1.10 or not (0.75 <= length <= 1.60):
            continue
        # 必须无钢网开窗（paste is False 或 paste_ratio == 0）
        paste_flag = getattr(p, "paste", True)
        paste_ratio = getattr(p, "paste_ratio", None)
        no_paste = (paste_flag is False) or (paste_ratio is not None and float(paste_ratio) <= 1e-4)
        if not no_paste:
            continue
        d_cu = (length + width) * 0.5
        mask_exp = getattr(p, "mask_expansion", None)
        if mask_exp is not None:
            d_mask = d_cu + 2.0 * float(mask_exp)
            ratio = d_mask / d_cu
            if not (1.6 <= ratio <= 3.5):
                continue
        else:
            # 无显式阻焊扩展字段时，要求显式圆形焊盘以区分普通方焊盘
            if str(getattr(p, "shape", "")).lower() not in ("circle", "round"):
                continue
            d_mask = d_cu * 2.0

        has_track = _pad_has_connected_track(p, geo)
        conf = 0.95 if (not has_track and not p.net) else 0.72
        tags.append(FeatureTag(
            kind="FIDUCIAL",
            object_ids={p.id},
            confidence=conf,
            exempt_rules={"JLC-CU-ISOLATED"} if conf >= 0.85 else set(),
            routed_rules={"JLC-SMT-002"},
            reason=f"圆形无钢网焊盘 Ø{d_cu:.2f} mm + 同心大阻焊开窗 Ø{d_mask:.2f} mm",
            layer=p.layer,
            center=(float(p.x), float(p.y)),
        ))
    return tags


def detect_thermal_pads(geo: Geometry) -> list[FeatureTag]:
    """识别 QFN/DFN/功率器件散热焊盘，并将内部同网热过孔从高价盘中孔分流。"""
    tags: list[FeatureTag] = []
    smd_pads = [p for p in geo.pads if p.is_smd and float(getattr(p, "hole_diameter", 0.0) or 0.0) <= 0]
    if not smd_pads:
        return tags

    by_comp: dict[tuple[str, str], list[Pad]] = {}
    no_comp: list[Pad] = []
    for p in smd_pads:
        if p.component:
            by_comp.setdefault((p.component, p.layer), []).append(p)
        else:
            no_comp.append(p)

    seen_pads: set[str] = set()

    def _eval_thermal_candidate(pad: Pad, peers: list[Pad], ref_label: str) -> None:
        if pad.id in seen_pads:
            return
        area = float(pad.w) * float(pad.h)
        if area < 3.0:
            return
        peer_areas = sorted(float(q.w) * float(q.h) for q in peers if q.id != pad.id)
        if not peer_areas:
            return
        med = peer_areas[len(peer_areas) // 2]
        if area < 3.5 * max(med, 0.1):
            return

        inner_vias = [
            v for v in geo.vias
            if abs(float(v.x) - float(pad.x)) <= float(pad.w) * 0.5
            and abs(float(v.y) - float(pad.y)) <= float(pad.h) * 0.5
            and (not pad.net or not v.net or v.net == pad.net)
        ]
        score = 0.65
        if inner_vias:
            score += 0.25
        if len(peers) >= 8:
            score += 0.08
        conf = min(score, 0.98)
        seen_pads.add(pad.id)
        tags.append(FeatureTag(
            kind="THERMAL_PAD",
            object_ids={pad.id} | {v.id for v in inner_vias},
            confidence=conf,
            exempt_rules={"JLC-COST-001-THERMAL"} if conf >= 0.85 else set(),
            routed_rules={"JLC-SMT-004", "JLC-COST-001-DOWNGRADE"},
            reason=f"{ref_label} 大面积散热焊盘({area:.1f} mm²)，含 {len(inner_vias)} 个内部同网热过孔",
            layer=pad.layer,
            center=(float(pad.x), float(pad.y)),
        ))

    # 1) EDA 原生模式（按器件位号分组）
    for (ref, _layer), pads in by_comp.items():
        if len(pads) < 3:
            continue
        for p in pads:
            _eval_thermal_candidate(p, pads, ref)

    # 2) 纯几何兜底模式（无 component 属性时按 3.0mm 邻域小引脚包围识别）
    for p in no_comp:
        area = float(p.w) * float(p.h)
        if area < 3.0:
            continue
        rx, ry = float(p.w) * 0.5 + 3.0, float(p.h) * 0.5 + 3.0
        nearby = [
            q for q in smd_pads
            if q.layer == p.layer and q.id != p.id
            and abs(float(q.x) - float(p.x)) <= rx
            and abs(float(q.y) - float(p.y)) <= ry
        ]
        if len(nearby) >= 4:
            _eval_thermal_candidate(p, nearby + [p], p.id)

    return tags


def recognize_features(geo: Geometry) -> FeatureReport:
    """运行全部五类特征识别器并返回置信度分级报告。"""
    tags: list[FeatureTag] = []
    tags.extend(detect_castellated_and_mouse_bites(geo))
    tags.extend(detect_gold_fingers(geo))
    tags.extend(detect_fiducials(geo))
    tags.extend(detect_thermal_pads(geo))
    return FeatureReport(tags=tags)
def get_feature_report(geo: Geometry) -> FeatureReport:
    """带缓存的特征识别入口：单次扫描内在同一 Geometry 实例上只运行一次。"""
    cached = geo.__dict__.get("_feature_report")
    if isinstance(cached, FeatureReport):
        return cached
    rep = recognize_features(geo)
    geo.__dict__["_feature_report"] = rep
    return rep
