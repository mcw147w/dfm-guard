"""嘉立创 SMT 贴片可制造性预审模块（工艺边夹持区避让、细间距钢网厚度、盘中孔/高密过孔与炉前检查清单）。

零外部依赖，直接基于 Geometry 焊盘与过孔坐标进行确定性空间审计：
  1. SMT 导轨夹持区（板边 < clamp_keepout_mm）器件焊盘干涉风险
  2. 细间距 IC（pitch <= 0.55mm）识别与最优激光钢网厚度推荐（0.10 / 0.12 mm）
  3. 盘中孔（Via-in-Pad）与高密小孔径过孔（drill < 0.30mm）产线加价/工艺提示
  4. 国内站（CNY）与海外站（USD）双口径成本提示及回流焊炉前自查清单
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .config import load_jlc_spec_2026
from .feature_recognizer import recognize_features
from .geometry_engine import (
    Polygon,
    pad_shape,
    shape_aabb,
    shape_distance,
    track_shapes,
    via_pad_shape,
)
from .models import Geometry
from .panelize import min_rail_mm

_SMT_SPEC_FALLBACK = {
    "yinyang_saving_cny": 50.0,
    "min_assembly_fee_per_board_cny": 3.5,
    "extended_part_fee_cny": 20.0,
    "yinyang_saving_usd": 33.77,
    "min_assembly_fee_per_board_usd": 0.48,
}


def _smt_spec() -> dict[str, Any]:
    loaded = load_jlc_spec_2026().get("smt_pcba")
    spec = dict(_SMT_SPEC_FALLBACK)
    if isinstance(loaded, dict):
        spec.update(loaded)
    return spec


def _fab_process_rules() -> dict[str, Any]:
    loaded = load_jlc_spec_2026().get("pcb_fabrication")
    if isinstance(loaded, dict) and isinstance(loaded.get("process_rules"), dict):
        return loaded["process_rules"]
    return {}


def _pad_side(layer: str) -> str | None:
    compact = "".join(ch for ch in str(layer or "").lower() if ch.isalnum())
    if compact in ("top", "toplayer", "fcu", "l1"):
        return "top"
    if compact in ("bottom", "bottomlayer", "bcu", "l2"):
        return "bottom"
    return None


@dataclass
class SmtAuditResult:
    """SMT 贴片可制造性预审结果。"""

    board_w: float
    board_h: float
    rail_mm: float
    cut: str
    pad_count: int
    region: str = "cn"
    edge_clamp_risk_pads: list[dict[str, Any]] = field(default_factory=list)
    min_pad_pitch_mm: float | None = None
    fine_pitch_pairs: int = 0
    via_in_pad_hits: list[dict[str, Any]] = field(default_factory=list)
    thermal_pad_via_count: int = 0
    pofv_to_pth_violations: list[dict[str, Any]] = field(default_factory=list)
    fiducial_count: int = 0
    fiducial_layout_issues: list[dict[str, Any]] = field(default_factory=list)
    fiducial_keepout_violations: list[dict[str, Any]] = field(default_factory=list)
    recognized_features: dict[str, Any] = field(default_factory=dict)
    micro_drill_via_count: int = 0
    recommended_stencil_mm: float = 0.12
    stencil_reason: str = ""
    readiness_score: int = 100
    checklist: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "board": {"w": round(self.board_w, 2), "h": round(self.board_h, 2)},
            "rail_mm": self.rail_mm,
            "cut": self.cut,
            "region": self.region,
            "pad_count": self.pad_count,
            "edge_clamp_risk_count": len(self.edge_clamp_risk_pads),
            "edge_clamp_risk_pads": self.edge_clamp_risk_pads[:20],
            "min_pad_pitch_mm": round(self.min_pad_pitch_mm, 3) if self.min_pad_pitch_mm is not None else None,
            "fine_pitch_pairs": self.fine_pitch_pairs,
            "via_in_pad_count": len(self.via_in_pad_hits),
            "via_in_pad_hits": self.via_in_pad_hits[:20],
            "thermal_pad_via_count": self.thermal_pad_via_count,
            "pofv_to_pth_violations": self.pofv_to_pth_violations[:20],
            "fiducial_count": self.fiducial_count,
            "fiducial_layout_issues": self.fiducial_layout_issues[:20],
            "fiducial_keepout_violations": self.fiducial_keepout_violations[:20],
            "recognized_features": self.recognized_features,
            "micro_drill_via_count": self.micro_drill_via_count,
            "recommended_stencil_mm": self.recommended_stencil_mm,
            "stencil_reason": self.stencil_reason,
            "readiness_score": self.readiness_score,
            "checklist": list(self.checklist),
            "warnings": list(self.warnings),
        }


def audit_smt_readiness(
    geo: Geometry,
    *,
    rail_mm: float = 5.0,
    cut: str = "vcut",
    clamp_keepout_mm: float = 3.0,
    region: str = "cn",
    cfg: dict[str, Any] | None = None,
) -> SmtAuditResult:
    """对 Geometry 执行确定性 SMT 贴片可制造性审计。"""
    smt_limit = min_rail_mm(cfg, for_smt=True)
    protected = rail_mm >= smt_limit - 1e-9
    bw = float(geo.board.width)
    bh = float(geo.board.height)
    pads = list(geo.pads)
    vias = list(geo.vias)

    # 1. 扫描贴片轨道夹持区（默认距上下/左右板边 < clamp_keepout_mm，且未加工艺边时风险最高）
    edge_risks: list[dict[str, Any]] = []
    if bw > 0 and bh > 0:
        for p in pads:
            rx = p.w * 0.5
            ry = p.h * 0.5
            d_left = p.x - rx
            d_right = bw - (p.x + rx)
            d_bottom = p.y - ry
            d_top = bh - (p.y + ry)
            min_edge = min(d_left, d_right, d_bottom, d_top)
            if min_edge < clamp_keepout_mm:
                edge_risks.append({
                    "id": p.id,
                    "net": p.net,
                    "layer": p.layer,
                    "x": round(p.x, 3),
                    "y": round(p.y, 3),
                    "edge_clearance_mm": round(min_edge, 3),
                })

    # 2. 空间网格加速计算最小焊盘中心距（仅统计相邻 <= 1.2mm 的同层焊盘对）
    cell = 1.2
    grid: dict[tuple[str, int, int], list[Any]] = {}
    for p in pads:
        gx = int(math.floor(p.x / cell))
        gy = int(math.floor(p.y / cell))
        grid.setdefault((p.layer, gx, gy), []).append(p)

    min_pitch: float | None = None
    fine_pairs = 0
    seen_pairs: set[tuple[str, str]] = set()
    for (layer, gx, gy), bucket in grid.items():
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nb = grid.get((layer, gx + dx, gy + dy))
                if not nb:
                    continue
                for a in bucket:
                    for b in nb:
                        if a.id >= b.id:
                            continue
                        key = (a.id, b.id)
                        if key in seen_pairs:
                            continue
                        dist = math.hypot(a.x - b.x, a.y - b.y)
                        if dist < 0.05 or dist > 1.2:
                            continue
                        seen_pairs.add(key)
                        if min_pitch is None or dist < min_pitch:
                            min_pitch = dist
                        if dist <= 0.55:
                            fine_pairs += 1

    # 3. 盘中孔（Via-in-Pad）与高密小孔径过孔（drill < 0.30mm）检测
    proc_rules = _fab_process_rules()
    free_min_drill = float(proc_rules.get("free_min_via_drill_mm", 0.30))
    free_vip_layers = int(proc_rules.get("free_via_in_pad_min_layers", 6))

    feat_report = recognize_features(geo)
    thermal_exempt_ids = feat_report.exempt_ids_for("JLC-COST-001-THERMAL", min_confidence=0.85)

    micro_drill_count = sum(1 for v in vias if 0 < float(v.drill) < free_min_drill - 1e-6)
    via_in_pad_hits: list[dict[str, Any]] = []
    thermal_pad_via_count = 0
    pofv_vias: list[Any] = []
    if vias and pads:
        smd_grid: dict[tuple[int, int], list[Any]] = {}
        vip_cell = 2.0
        for p in pads:
            if not p.is_smd:
                continue
            x0, y0, x1, y1 = shape_aabb(pad_shape(p))
            gx0 = int(math.floor(x0 / vip_cell))
            gx1 = int(math.floor(x1 / vip_cell))
            gy0 = int(math.floor(y0 / vip_cell))
            gy1 = int(math.floor(y1 / vip_cell))
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    smd_grid.setdefault((gx, gy), []).append(p)
        for v in vias:
            gx = int(math.floor(v.x / vip_cell))
            gy = int(math.floor(v.y / vip_cell))
            matched = False
            seen_pad_ids: set[str] = set()
            for dx in (-1, 0, 1):
                if matched:
                    break
                for dy in (-1, 0, 1):
                    if matched:
                        break
                    for p in smd_grid.get((gx + dx, gy + dy), ()):
                        if p.id in seen_pad_ids:
                            continue
                        seen_pad_ids.add(p.id)
                        if abs(v.x - p.x) <= p.w * 0.5 and abs(v.y - p.y) <= p.h * 0.5:
                            if p.id in thermal_exempt_ids or v.id in thermal_exempt_ids:
                                thermal_pad_via_count += 1
                            else:
                                pofv_vias.append(v)
                                via_in_pad_hits.append({
                                    "via_id": v.id,
                                    "pad_id": p.id,
                                    "net": v.net or p.net,
                                    "x": round(v.x, 3),
                                    "y": round(v.y, 3),
                                })
                            matched = True
                            break

    # 3b. Mark 点 3.0mm 禁布区核验（先由特征识别器认出本体，再校验周围铜皮侵入）
    fid_keepout_violations: list[dict[str, Any]] = []
    pad_by_id = {p.id: p for p in pads}
    for ftag in feat_report.by_kind("FIDUCIAL", min_confidence=0.85):
        for fid_id in ftag.object_ids:
            fpad = pad_by_id.get(fid_id)
            if fpad is None:
                continue
            fshape = pad_shape(fpad)
            min_cu_dist = 1e9
            for z in geo.zones:
                if z.layer != fpad.layer:
                    continue
                d = shape_distance(fshape, Polygon(z.pts))
                if d < min_cu_dist:
                    min_cu_dist = d
            fside = _pad_side(fpad.layer)
            for op in pads:
                if op.id == fpad.id:
                    continue
                is_tht = (not op.is_smd) or str(op.layer).lower() == "through" or float(getattr(op, "hole_diameter", 0.0) or 0.0) > 0.0
                if not is_tht and op.layer != fpad.layer and _pad_side(op.layer) != fside:
                    continue
                d = shape_distance(fshape, pad_shape(op))
                if d < min_cu_dist:
                    min_cu_dist = d
            for tr in geo.tracks:
                if tr.layer != fpad.layer and _pad_side(tr.layer) != fside:
                    continue
                for ts in track_shapes(tr):
                    d = shape_distance(fshape, ts)
                    if d < min_cu_dist:
                        min_cu_dist = d
            for v in vias:
                d = shape_distance(fshape, via_pad_shape(v))
                if d < min_cu_dist:
                    min_cu_dist = d
            if min_cu_dist < 3.0 - 1e-6:
                fid_keepout_violations.append({
                    "fiducial_id": fpad.id,
                    "layer": fpad.layer,
                    "x": round(fpad.x, 3),
                    "y": round(fpad.y, 3),
                    "measured_mm": round(min_cu_dist, 3),
                    "limit_mm": 3.0,
                })

    # 3c. 盘中孔（POFV）距插件孔/安装孔 > 1.0 mm 校验（排除半孔/邮票孔等板边工艺孔）
    pofv_pth_lim = float((cfg or {}).get("pofv_to_pth_min_mm", 1.0))
    edge_feature_ids: set[str] = set()
    for kind_name in ("CASTELLATED", "MOUSE_BITE"):
        for ft in feat_report.by_kind(kind_name, min_confidence=0.85):
            edge_feature_ids.update(ft.object_ids)
    pofv_to_pth_violations: list[dict[str, Any]] = []
    pth_pads = [
        p for p in pads
        if float(getattr(p, "hole_diameter", 0.0) or 0.0) > 0.0 and p.id not in edge_feature_ids
    ]
    if pofv_vias and pth_pads:
        for v in pofv_vias:
            v_r = float(v.drill) * 0.5
            for pth in pth_pads:
                pth_r = float(getattr(pth, "hole_diameter", 0.0) or 0.0) * 0.5
                edge_dist = math.hypot(float(v.x) - float(pth.x), float(v.y) - float(pth.y)) - v_r - pth_r
                if edge_dist <= pofv_pth_lim + 1e-9:
                    pofv_to_pth_violations.append({
                        "via_id": v.id,
                        "pth_id": pth.id,
                        "x": round(float(v.x), 3),
                        "y": round(float(v.y), 3),
                        "measured_mm": round(max(0.0, edge_dist), 3),
                        "limit_mm": pofv_pth_lim,
                    })

    # 3d. Mark 点整板几何校验（数量 >= 3、中心距板边 >= 3.85mm、L 形不对称分布防呆）
    fid_pads: list[Any] = []
    seen_fid: set[str] = set()
    for ftag in feat_report.by_kind("FIDUCIAL", min_confidence=0.85):
        for fid_id in ftag.object_ids:
            if fid_id not in seen_fid and fid_id in pad_by_id:
                seen_fid.add(fid_id)
                fid_pads.append(pad_by_id[fid_id])

    fiducial_count = len(fid_pads)
    fiducial_layout_issues: list[dict[str, Any]] = []
    has_any_smd = any(p.is_smd for p in pads)

    fid_min_edge = float((cfg or {}).get("fiducial_min_edge_mm", 3.85))
    fid_min_cnt = int((cfg or {}).get("fiducial_min_count", 3))
    if bw > 0 and bh > 0:
        for fp in fid_pads:
            edge_d = min(float(fp.x), bw - float(fp.x), float(fp.y), bh - float(fp.y))
            if edge_d < fid_min_edge - 1e-6:
                fiducial_layout_issues.append({
                    "kind": "edge_distance",
                    "fiducial_id": fp.id,
                    "x": round(float(fp.x), 3),
                    "y": round(float(fp.y), 3),
                    "measured_mm": round(edge_d, 3),
                    "limit_mm": fid_min_edge,
                    "message": f"Mark 点 {fp.id} 中心距板边 {edge_d:.2f} mm < 嘉立创 SMT 下限 {fid_min_edge:.2f} mm",
                })

    # 按贴片面（top / bottom）分面校验 Mark 点，避免双面混池导致 2+2 绕过 >=3 或镜像 L 形误报对称
    fid_by_side: dict[str, list[Any]] = {"top": [], "bottom": []}
    for fp in fid_pads:
        side = _pad_side(str(getattr(fp, "layer", "top") or "top")) or "top"
        fid_by_side[side].append(fp)

    smd_sides: list[str] = []
    if any(p.is_smd and (_pad_side(p.layer) or "top") == "top" for p in pads):
        smd_sides.append("top")
    if any(p.is_smd and _pad_side(p.layer) == "bottom" for p in pads):
        smd_sides.append("bottom")
    if not smd_sides and fid_pads:
        smd_sides = [s for s in ("top", "bottom") if fid_by_side[s]]

    fid_col_h = float((cfg or {}).get("fiducial_collinear_min_height_mm", 3.0))
    fid_col_ratio = float((cfg or {}).get("fiducial_collinear_min_area_ratio", 0.01))

    for side in smd_sides:
        side_fids = fid_by_side[side]
        side_cnt = len(side_fids)
        side_label = "顶面" if side == "top" else "底面"
        if has_any_smd and side_cnt < fid_min_cnt:
            fiducial_layout_issues.append({
                "kind": "insufficient_count",
                "side": side,
                "count": side_cnt,
                "required": fid_min_cnt,
                "message": (
                    f"{side_label}仅检测到 {side_cnt} 个 Mark 点（嘉立创 SMT 规范建议单贴片面 ≥ {fid_min_cnt} 个呈 L 形不对称分布）"
                    + (f"；已配置 ≥{smt_limit:g}mm 工艺边，请确认在工艺边补齐 Mark 点" if protected else "")
                ),
            })
        elif side_cnt >= max(3, fid_min_cnt) and bw > 0 and bh > 0:
            pts_f = [(float(fp.x), float(fp.y)) for fp in side_fids]
            # 共线性检验：三角形面积与最长边对应的高（避免短边作底导致伪高漏检共线）
            max_area = 0.0
            max_height = 0.0
            n_f = len(pts_f)
            for i in range(n_f):
                for j in range(i + 1, n_f):
                    d_ij = math.hypot(pts_f[j][0] - pts_f[i][0], pts_f[j][1] - pts_f[i][1])
                    for k in range(j + 1, n_f):
                        d_jk = math.hypot(pts_f[k][0] - pts_f[j][0], pts_f[k][1] - pts_f[j][1])
                        d_ki = math.hypot(pts_f[i][0] - pts_f[k][0], pts_f[i][1] - pts_f[k][1])
                        longest = max(d_ij, d_jk, d_ki)
                        if longest < 1e-6:
                            continue
                        area = 0.5 * abs(
                            (pts_f[j][0] - pts_f[i][0]) * (pts_f[k][1] - pts_f[i][1])
                            - (pts_f[k][0] - pts_f[i][0]) * (pts_f[j][1] - pts_f[i][1])
                        )
                        if area > max_area:
                            max_area = area
                        h_tri = (2.0 * area) / longest
                        if h_tri > max_height:
                            max_height = h_tri
            if max_height < fid_col_h or max_area < fid_col_ratio * (bw * bh):
                fiducial_layout_issues.append({
                    "kind": "collinear",
                    "side": side,
                    "count": side_cnt,
                    "max_triangle_area_mm2": round(max_area, 2),
                    "message": f"{side_label} Mark 点近乎共线，无法构成 L 形光学定位基准，SMT 贴片机易产生旋转偏置",
                })
            else:
                all_sym = True
                for x1, y1 in pts_f:
                    rx, ry = bw - x1, bh - y1
                    if not any(math.hypot(rx - x2, ry - y2) <= 1.0 for x2, y2 in pts_f):
                        all_sym = False
                        break
                if all_sym:
                    fiducial_layout_issues.append({
                        "kind": "rotational_symmetric",
                        "side": side,
                        "count": side_cnt,
                        "message": f"{side_label} Mark 点呈 180° 中心对称分布，存在贴片反板防呆失效风险，建议偏移其中 1 颗形成 L 形不对称布局",
                    })

    # 4. 激光钢网厚度推荐
    if min_pitch is not None and min_pitch <= 0.45:
        stencil_mm = 0.10
        stencil_reason = f"检测到超细间距焊盘（最小中心距 {min_pitch:.2f} mm ≤ 0.45 mm），推荐 0.10 mm 激光钢网防连锡"
    elif min_pitch is not None and min_pitch <= 0.65:
        stencil_mm = 0.12
        stencil_reason = f"检测到细间距 IC（最小中心距 {min_pitch:.2f} mm），推荐标准 0.12 mm 钢网兼顾下锡与防桥连"
    else:
        stencil_mm = 0.12
        stencil_reason = "未发现 ≤0.5mm 超细间距器件，默认采用嘉立创标准 0.12 mm 激光钢网"

    warnings: list[str] = []
    smt_spec = _smt_spec()
    has_top_smt = any(p.is_smd and _pad_side(p.layer) == "top" for p in pads)
    has_bottom_smt = any(p.is_smd and _pad_side(p.layer) == "bottom" for p in pads)
    score = 100

    if edge_risks:
        if not protected:
            score -= min(25, 10 + len(edge_risks))
            warnings.append(
                f"板边 {clamp_keepout_mm:.1f}mm 夹持区内有 {len(edge_risks)} 个焊盘，且当前工艺边 {rail_mm:.1f}mm < {smt_limit}mm，强烈建议拼板加 {smt_limit:g}mm 工艺边防止 SMT 轨道压损器件"
            )
        else:
            # 工艺边达到 SMT 下限时，夹持区已有保护，仅做轻度应力提醒
            score -= min(5, 2 + len(edge_risks) // 10)
            warnings.append(
                f"板边 {clamp_keepout_mm:.1f}mm 内有 {len(edge_risks)} 个焊盘（已配置 {rail_mm:.1f}mm 工艺边保护，若含板边连接器/按键可忽略，分板时注意 V-CUT 应力）"
            )

    if fine_pairs > 0:
        if min_pitch is not None and min_pitch <= 0.40:
            score -= min(18, 8 + fine_pairs // 6)
        else:
            score -= min(10, 3 + fine_pairs // 12)
        warnings.append(
            f"存在 {fine_pairs} 对 ≤0.55mm 细间距焊盘，建议优先选用沉金（ENIG）表面处理并启用 0.10~0.12mm 钢网"
        )

    raw_ls = getattr(geo.board, "layer_stack", None)
    board_layers = len(raw_ls) if isinstance(raw_ls, (list, tuple)) else int(raw_ls or 2)
    cfg_free_vip = (cfg or {}).get("free_via_in_pad")
    is_free_vip = bool(cfg_free_vip) if cfg_free_vip is not None else (board_layers >= free_vip_layers)
    if via_in_pad_hits:
        if is_free_vip:
            warnings.append(
                f"检测到 {len(via_in_pad_hits)} 个信号焊盘盘中孔（Via-in-Pad）：当前 {board_layers} 层板符合嘉立创 {free_vip_layers} 层及以上免费盘中孔（树脂塞孔电镀盖帽）政策"
            )
        else:
            score -= min(15, 5 + len(via_in_pad_hits))
            warnings.append(
                f"检测到 {len(via_in_pad_hits)} 个信号焊盘盘中孔（Via-in-Pad）：2/4 层常规工艺易漏锡或需加收树脂塞孔费，{free_vip_layers} 层及以上嘉立创免费盘中孔"
            )
    if pofv_to_pth_violations:
        score -= min(15, 6 * len(pofv_to_pth_violations))
        worst_p = min(pofv_to_pth_violations, key=lambda x: x["measured_mm"])
        warnings.append(
            f"检测到 {len(pofv_to_pth_violations)} 处盘中孔距插件孔/安装孔 ≤ {pofv_pth_lim:.1f}mm（最紧 {worst_p['via_id']}↔{worst_p['pth_id']} 仅 {worst_p['measured_mm']:.2f}mm），不符合嘉立创盘中孔 > {pofv_pth_lim:.1f}mm 间距要求"
        )
    if thermal_pad_via_count > 0:
        warnings.append(
            f"检测到 {thermal_pad_via_count} 个散热焊盘内部同网热过孔（已与高价信号盘中孔分流，建议钢网分格并注意背面盖油防漏锡）"
        )
    if fid_keepout_violations:
        score -= min(15, 6 * len(fid_keepout_violations))
        worst = min(fid_keepout_violations, key=lambda x: x["measured_mm"])
        warnings.append(
            f"检测到 {len(fid_keepout_violations)} 个 Mark 点周围 3.0mm 禁布区被铜皮侵入（最紧仅 {worst['measured_mm']:.2f}mm），SMT 视觉定位易失败"
        )
    for issue in fiducial_layout_issues:
        kind = issue["kind"]
        if kind == "edge_distance":
            score -= 6
            warnings.append(issue["message"])
        elif kind in ("collinear", "rotational_symmetric"):
            score -= 10
            warnings.append(issue["message"])
        elif kind == "insufficient_count":
            # 工艺边达到 SMT 下限时 Mark 点常置于工艺边，板内不足时不扣分，仅保留提示
            if not protected:
                score -= 8
                warnings.append(issue["message"])

    if micro_drill_count > 0:
        score -= min(8, 2 + micro_drill_count // 10)
        warnings.append(
            f"存在 {micro_drill_count} 个钻孔径 <{free_min_drill:.2f}mm 的高密过孔（嘉立创免费过孔下限通常为 {free_min_drill:.2f}mm，低于此值可能触发小孔径加价）"
        )

    yinyang_saving_cny = float(smt_spec.get("yinyang_saving_cny", 50.0))
    yinyang_saving_usd = float(smt_spec.get("yinyang_saving_usd", 33.77))
    if has_top_smt and has_bottom_smt:
        if region == "intl":
            warnings.append(
                f"检测到 TOP/BOTTOM 双面 SMT 贴片，阴阳拼（panelize --yin-yang）可省 1 次开机+钢网费 ${yinyang_saving_usd:.2f}/批"
            )
        else:
            warnings.append(
                f"检测到 TOP/BOTTOM 双面 SMT 贴片，阴阳拼（panelize --yin-yang）国内站可省 1 次开机+钢网费约 ¥{yinyang_saving_cny:.0f}/批（海外站参考 ${yinyang_saving_usd:.2f}/批）"
            )

    min_fee_cny = float(smt_spec.get("min_assembly_fee_per_board_cny", 3.5))
    min_fee_usd = float(smt_spec.get("min_assembly_fee_per_board_usd", 0.48))
    if bw < 20.0 or bh < 20.0:
        score -= 15
        warnings.append(f"单板尺寸 {bw:.1f}×{bh:.1f}mm 过小，SMT 机器无法单板夹持，必须拼板至 ≥70×70mm 并加工艺边")
        if region == "intl":
            warnings.append(
                f"小批量超小板单板贴片费低于 ${min_fee_usd:.2f}/片时会补收差额，建议拼板规避"
            )
        else:
            warnings.append(
                f"小批量超小板单板贴片费低于约 ¥{min_fee_cny:.2f}/片（海外站 ${min_fee_usd:.2f}/片）时会补收差额，建议拼板规避"
            )

    score = max(35, min(100, score))
    ext_fee_cny = float(smt_spec.get("extended_part_fee_cny", 20.0))
    checklist = [
        f"激光钢网厚度：{stencil_mm:.2f} mm（{stencil_reason}）",
        "工艺边规格：建议 ≥5.0 mm（含 4×Ø2.0mm 定位孔 + 3×Ø1.0mm L 形防反 Mark 点）",
        f"分板工艺核对：{cut.upper()}（高敏 MLCC 电容距 V-CUT 线建议 ≥2.0 mm，防止分板应力裂纹）",
        f"BOM 与物料库核对：优先选用立创商城基础库（扩展库通常加收约 ¥{ext_fee_cny:.0f}/种换料费），并核对 0° 封装方向与 LCSC 编号（Cxxxxxxx）",
    ]
    if via_in_pad_hits:
        checklist.append(
            f"盘中孔核对：共 {len(via_in_pad_hits)} 处，2/4 层建议移出焊盘或勾选树脂塞孔，{free_vip_layers} 层及以上享免费盘中孔"
        )
    if has_top_smt and has_bottom_smt:
        if region == "intl":
            checklist.append(
                f"双面 SMT：评估 1:1 阴阳拼，单批可省开机+钢网费 ${yinyang_saving_usd:.2f}（panelize --yin-yang）"
            )
        else:
            checklist.append(
                f"双面 SMT：评估 1:1 阴阳拼，国内站单批可省开机+钢网费约 ¥{yinyang_saving_cny:.0f}（海外站 ${yinyang_saving_usd:.2f}，panelize --yin-yang）"
            )
    if bw < 20.0 or bh < 20.0:
        if region == "intl":
            checklist.append(
                f"超小板：拼板至标准整板，规避 ${min_fee_usd:.2f}/片 的单板最低贴片费补收"
            )
        else:
            checklist.append(
                f"超小板：拼板至标准整板，规避约 ¥{min_fee_cny:.2f}/片（海外站 ${min_fee_usd:.2f}/片）的单板最低贴片费补收"
            )

    return SmtAuditResult(
        board_w=bw,
        board_h=bh,
        rail_mm=rail_mm,
        cut=cut,
        pad_count=len(pads),
        region=region,
        edge_clamp_risk_pads=edge_risks,
        min_pad_pitch_mm=min_pitch,
        fine_pitch_pairs=fine_pairs,
        via_in_pad_hits=via_in_pad_hits,
        thermal_pad_via_count=thermal_pad_via_count,
        pofv_to_pth_violations=pofv_to_pth_violations,
        fiducial_count=fiducial_count,
        fiducial_layout_issues=fiducial_layout_issues,
        fiducial_keepout_violations=fid_keepout_violations,
        recognized_features=feat_report.to_dict(),
        micro_drill_via_count=micro_drill_count,
        recommended_stencil_mm=stencil_mm,
        stencil_reason=stencil_reason,
        readiness_score=score,
        checklist=checklist,
        warnings=warnings,
    )
