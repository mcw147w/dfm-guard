"""物理查表类规则（不做电气仿真，只做公开标准/用户配置查表比对）。

包含两条规则：
  1. trace_current（线宽载流查表，IPC-2221 经验拟合式）
  2. creepage_clearance（电压差间距查表，支持 IPC-2221B Table 6-1 双源数字化表 + 用户显式配置）

共同铁律（静默品格）：
  - 未在配置中显式声明电流（net_currents）或电压（net_voltages / voltage_clearance_pairs）的网络一律静默，不猜默认值强报。
  - 每条违例必须带出处字段（IPC-2221 / IPC-2221B 双源对照文档，或“用户配置”）。
"""

from __future__ import annotations

import math
from typing import Any

from ..config import severity_for, split_voltage_pair
from ..geometry_engine import (
    Polygon,
    pad_shape,
    shape_aabb,
    shape_distance,
    shape_to_segment,
    track_shapes,
    via_pad_shape,
)
from ..models import (
    Geometry,
    Point,
    Severity,
    Violation,
    copper_layer_key,
    is_copper_layer,
    is_inner_copper_layer,
    is_through_pad,
)
from ..net_classify import is_power_net_name
from .base import Rule, register
from .clearance import _IndexedPolygon, _aabb_within, _build_grid, _in_zone_hole, _query_grid

IPC2221_K_EXTERNAL = 0.048
IPC2221_K_INTERNAL = 0.024
IPC2221_EXP_TEMP = 0.44
IPC2221_EXP_AREA = 0.725
MIL_PER_OZ_COPPER = 1.37  # 1 oz/ft^2 ≈ 34.8 μm ≈ 1.370 mil（与 TraceWidthCalculator 逐点对齐）
MM_PER_MIL = 0.0254

# IPC-2221B Table 6-1 双源核验间距表（单位 mm；双源对照见 docs/IPC2221B_CLEARANCE_CROSSCHECK.md）
# 每项: (上限峰值电压 V, B1 内层, B2 外层裸铜 <=3050m, B4 外层阻焊覆膜)
IPC2221B_TABLE_6_1: tuple[tuple[float, float, float, float], ...] = (
    (15.0, 0.05, 0.10, 0.05),
    (30.0, 0.05, 0.10, 0.05),
    (50.0, 0.10, 0.60, 0.13),
    (100.0, 0.10, 0.60, 0.13),
    (150.0, 0.20, 0.60, 0.40),
    (170.0, 0.20, 1.25, 0.40),
    (250.0, 0.20, 1.25, 0.40),
    (300.0, 0.20, 1.25, 0.40),
    (500.0, 0.25, 2.50, 0.80),
)
IPC2221B_ABOVE_500V_SLOPE: dict[str, tuple[float, float]] = {
    "B1": (0.25, 0.0025),
    "B2": (2.50, 0.0050),
    "B4": (0.80, 0.00305),
}


def is_internal_copper_layer(layer: str | None) -> bool:
    """判断铜层是否为内层（统一复用 models.is_inner_copper_layer 并兼容 mid* 别名）。"""
    if is_inner_copper_layer(layer):
        return True
    low = str(layer or "top").strip().lower()
    return low.startswith("mid")


def _safe_positive_float(raw: Any, default: float) -> float:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val):
        return default
    return val


def ipc2221_required_width_mm(
    current_a: float,
    temp_rise_c: float = 20.0,
    copper_oz: float = 1.0,
    *,
    internal: bool = False,
) -> float:
    """按 IPC-2221 经验拟合式 I = k * ΔT^0.44 * A^0.725 反算最小需求线宽（mm）。"""
    if (
        not math.isfinite(current_a)
        or not math.isfinite(temp_rise_c)
        or not math.isfinite(copper_oz)
        or current_a <= 0
        or temp_rise_c <= 0
        or copper_oz <= 0
    ):
        return 0.0
    k = IPC2221_K_INTERNAL if internal else IPC2221_K_EXTERNAL
    area_mil2 = (current_a / (k * (temp_rise_c ** IPC2221_EXP_TEMP))) ** (1.0 / IPC2221_EXP_AREA)
    width_mil = area_mil2 / (copper_oz * MIL_PER_OZ_COPPER)
    return width_mil * MM_PER_MIL


def ipc2221b_required_clearance_mm(delta_v: float, surface_class: str = "B4") -> float:
    """按 IPC-2221B Table 6-1 查表返回峰值电压差 delta_v 对应的最小导体间距（mm）。"""
    if not math.isfinite(delta_v) or delta_v <= 0:
        return 0.0
    sc = str(surface_class or "B4").strip().upper()
    col_map = {"B1": 1, "B2": 2, "B4": 3}
    if sc not in col_map:
        sc = "B4"
    col = col_map[sc]
    for max_v, b1, b2, b4 in IPC2221B_TABLE_6_1:
        if delta_v <= max_v:
            return (max_v, b1, b2, b4)[col]
    base_500, slope = IPC2221B_ABOVE_500V_SLOPE[sc]
    return round(base_500 + (delta_v - 500.0) * slope, 4)


def _normalize_net_map(raw: Any) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        name = str(k or "").strip()
        if not name:
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(fv):
            continue
        out[name.upper()] = fv
    return out


def _track_midpoint(pts: list[Point]) -> Point | None:
    if not pts:
        return None
    if len(pts) == 1:
        return pts[0]
    mid = len(pts) // 2
    a, b = pts[mid - 1], pts[mid]
    return Point((a.x + b.x) / 2.0, (a.y + b.y) / 2.0)


@register
class TraceCurrent(Rule):
    id = "trace_current"
    name = "线宽载流查表（IPC-2221）"
    default_severity = Severity.MORTAL
    basis = "IPC-2221 载流经验式查表（k=0.048 外层 / 0.024 内层，1oz=1.37mil；双源对照见 docs/IPC2221_CROSSCHECK.md）"
    description = "仅对配置 net_currents 中显式声明电流的网络按 IPC-2221 经验式校验最小线宽，未声明网络静默不猜"

    def format_basis(self, cfg: dict[str, Any]) -> str:
        dt = _safe_positive_float(cfg.get("current_temp_rise_c", 20.0), 20.0)
        oz = _safe_positive_float(cfg.get("current_copper_oz", 1.0), 1.0)
        inner_oz = _safe_positive_float(cfg.get("current_inner_copper_oz"), 0.0)
        thickness = f"外层 {oz:g}oz"
        if inner_oz > 0:
            thickness += f"、内层 {inner_oz:g}oz"
        return (
            f"IPC-2221 载流经验式查表（ΔT={dt:g}℃ / {thickness}，k=0.048 外层 / 0.024 内层，"
            "双源对照见 docs/IPC2221_CROSSCHECK.md）"
        )

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        net_currents = _normalize_net_map(cfg.get("net_currents"))
        if not net_currents:
            return []  # 静默品格：无电流声明一律不报不猜

        temp_rise_c = _safe_positive_float(cfg.get("current_temp_rise_c", 20.0), 0.0)
        copper_oz = _safe_positive_float(cfg.get("current_copper_oz", 1.0), 0.0)
        inner_copper_oz = _safe_positive_float(cfg.get("current_inner_copper_oz"), 0.0)
        if temp_rise_c <= 0 or copper_oz <= 0:
            return []

        basis = self.format_basis(cfg)
        out: list[Violation] = []
        for tr in geo.tracks:
            if not is_copper_layer(tr.layer):
                continue
            net_key = str(tr.net or "").strip().upper()
            if not net_key or net_key not in net_currents:
                continue
            current_a = net_currents[net_key]
            if current_a <= 0:
                continue

            internal = is_internal_copper_layer(tr.layer)
            if internal and inner_copper_oz <= 0:
                out.append(Violation(
                    rule_id=self.id,
                    severity=Severity.DELAY,
                    objects=[tr.id],
                    measured=round(tr.width, 4),
                    limit=None,
                    message=(f"走线 {tr.id}（网络 {tr.net}，内层，{current_a:g} A）载流能力未知，"
                             "内层铜厚未声明，未按外层铜厚估算"),
                    basis=basis,
                    location=_track_midpoint(tr.pts),
                    fix_hint="请按叠层声明 current_inner_copper_oz（oz）后重新检查",
                ))
                continue
            eff_oz = inner_copper_oz if internal else copper_oz
            req_mm = ipc2221_required_width_mm(
                current_a,
                temp_rise_c=temp_rise_c,
                copper_oz=eff_oz,
                internal=internal,
            )
            if tr.width + 1e-4 >= req_mm:
                continue

            ratio = tr.width / req_mm if req_mm > 0 else 1.0
            sev = Severity.MORTAL if ratio < 0.5 else Severity.COST
            layer_tag = "内层" if internal else "外层"
            pwr_note = "（电源网络）" if is_power_net_name(tr.net) else ""
            out.append(
                Violation(
                    rule_id=self.id,
                    severity=sev,
                    objects=[tr.id],
                    measured=round(tr.width, 4),
                    limit=round(req_mm, 4),
                    message=(
                        f"走线 {tr.id}（网络 {tr.net}{pwr_note}，{layer_tag}）实测线宽 {tr.width:.4f} mm，"
                        f"声明电流 {current_a:g} A / ΔT={temp_rise_c:g}℃ / {eff_oz:g}oz "
                        f"按 IPC-2221 查表需 ≥{req_mm:.4f} mm"
                    ),
                    basis=basis,
                    location=_track_midpoint(tr.pts),
                    fix_hint=f"将该段走线加宽至 ≥{req_mm:.4f} mm 或加铺铜/增厚至 2oz（IPC-2221 查表非热仿真）",
                )
            )
        return out


def _pair_key(net_a: str, net_b: str) -> tuple[str, str]:
    a, b = net_a.strip().upper(), net_b.strip().upper()
    return (a, b) if a <= b else (b, a)


def _required_voltage_clearance(
    net_a: str,
    net_b: str,
    net_voltages: dict[str, float],
    tiers: list[dict[str, Any]],
    pairs: dict[tuple[str, str], float],
    *,
    standard: str = "ipc2221b",
    surface_class: str = "B4",
) -> tuple[float | None, float | None, str]:
    """返回 (最小间距 mm, 电压差 V, 出处说明)；未显式声明则返回 (None, None, '')。"""
    pk = _pair_key(net_a, net_b)
    va = net_voltages.get(pk[0])
    vb = net_voltages.get(pk[1])
    delta_v = abs(va - vb) if (va is not None and vb is not None) else None

    if pk in pairs:
        return pairs[pk], delta_v, "用户配置（指定网络对最小间距）"

    if delta_v is None:
        return None, None, ""

    if tiers:
        matched: float | None = None
        for t in tiers:
            if not isinstance(t, dict):
                continue
            try:
                min_dv = float(t["min_delta_v"])
                min_clr = float(t["min_clearance_mm"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (math.isfinite(min_dv) and math.isfinite(min_clr)):
                continue
            if delta_v >= min_dv and min_clr > 0:
                if matched is None or min_clr > matched:
                    matched = min_clr
        if matched is not None:
            return matched, delta_v, "用户配置（电压差档位表）"
        return None, None, ""

    if str(standard or "").strip().lower() == "ipc2221b":
        sc = str(surface_class or "B4").strip().upper()
        req = ipc2221b_required_clearance_mm(delta_v, surface_class=sc)
        if req > 0:
            return (
                req,
                delta_v,
                f"IPC-2221B Table 6-1 ({sc}，双源对照见 docs/IPC2221B_CLEARANCE_CROSSCHECK.md)",
            )

    return None, None, ""


def _zone_shape_distance(
    zone: Any,
    ipoly: _IndexedPolygon,
    shape: Any,
    sbox: tuple[float, float, float, float],
    center: Point,
    reach: float,
) -> float:
    """计算图元形状到铺铜多边形（含挖空洞 holes）的精确最短距离。"""
    # 凹多边形焊盘的中心可能落在无铜的凹口内。用实际铜边的顶点判包含，交叉仍由边距检测。
    probe = shape.pts[0] if isinstance(shape, Polygon) else center
    if ipoly.contains(probe):
        if not _in_zone_hole(zone, probe):
            return 0.0
        # 探测点在铺铜挖空反焊盘内：距离为到各挖空洞边及外轮廓边的最小值
        best = ipoly.min_edge_distance(shape, sbox, reach)
        for hole in (getattr(zone, "holes", None) or []):
            n = len(hole)
            if n < 3:
                continue
            for i in range(n):
                a, b = hole[i], hole[(i + 1) % n]
                d = shape_to_segment(shape, a, b)
                if d < best:
                    best = d
                    if best <= 1e-9:
                        return 0.0
        return best
    return ipoly.min_edge_distance(shape, sbox, reach)


def _track_total_aabb(shapes: list[Any]) -> tuple[float, float, float, float]:
    boxes = [shape_aabb(s) for s in shapes]
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


@register
class CreepageClearance(Rule):
    id = "creepage_clearance"
    name = "电压差间距查表（IPC-2221B / 用户配置）"
    default_severity = Severity.MORTAL
    basis = "IPC-2221B Table 6-1（B1/B2/B4 双源对照见 docs/IPC2221B_CLEARANCE_CROSSCHECK.md）或用户显式配置"
    description = "仅对配置 net_voltages 或 voltage_clearance_pairs 显式声明电压的网络对检查最小间距，未声明网络静默"

    def format_basis(self, cfg: dict[str, Any]) -> str:
        std = str(cfg.get("voltage_clearance_standard", "ipc2221b")).strip().lower()
        sc = str(cfg.get("voltage_surface_class", "B4")).strip().upper()
        if std == "ipc2221b":
            return (
                f"IPC-2221B Table 6-1（默认 {sc}，双源对照见 docs/IPC2221B_CLEARANCE_CROSSCHECK.md；"
                "支持用户档位/网络对覆盖）"
            )
        return "用户配置（电压差档位/网络对最小间距，未声明网络静默）"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        net_voltages = _normalize_net_map(cfg.get("net_voltages"))
        raw_tiers = cfg.get("voltage_clearance_tiers") or []
        tiers = raw_tiers if isinstance(raw_tiers, list) else []
        raw_pairs = cfg.get("voltage_clearance_pairs") or {}
        pairs: dict[tuple[str, str], float] = {}
        if isinstance(raw_pairs, dict):
            for k, v in raw_pairs.items():
                parts = split_voltage_pair(str(k))
                if parts is not None:
                    try:
                        val = float(v)
                        if math.isfinite(val) and val > 0:
                            pairs[_pair_key(parts[0], parts[1])] = val
                    except (TypeError, ValueError):
                        pass

        standard = str(cfg.get("voltage_clearance_standard", "ipc2221b")).strip().lower()
        surface_class = str(cfg.get("voltage_surface_class", "B4")).strip().upper()

        # 静默品格：无电压声明且无网络对直配时一律静默
        if not pairs and not net_voltages:
            return []
        if not pairs and not tiers and standard != "ipc2221b":
            return []

        active_nets = set(net_voltages.keys())
        for a, b in pairs:
            active_nets.add(a)
            active_nets.add(b)
        if len(active_nets) < 2:
            return []

        # 预缓存全部声明网络对的需求间距，并求全局最大搜索半径（供空间网格无损剪枝）
        req_cache: dict[tuple[str, str, str], tuple[float | None, float | None, str]] = {}
        max_req = 0.0
        sorted_nets = sorted(active_nets)
        sc_variants = {surface_class, "B1"}
        for i in range(len(sorted_nets)):
            na = sorted_nets[i]
            for j in range(i + 1, len(sorted_nets)):
                nb = sorted_nets[j]
                for sc in sc_variants:
                    res = _required_voltage_clearance(
                        na, nb, net_voltages, tiers, pairs,
                        standard=standard, surface_class=sc,
                    )
                    req_cache[(na, nb, sc)] = res
                    if res[0] is not None and res[0] > max_req:
                        max_req = res[0]
        if max_req <= 0:
            return []

        def _get_req(net_a: str, net_b: str, sc: str) -> tuple[float | None, float | None, str]:
            pk = _pair_key(net_a, net_b)
            return req_cache.get((pk[0], pk[1], sc), (None, None, ""))

        sev_cfg = severity_for(cfg, self.id, self.default_severity)
        out: list[Violation] = []
        seen_obj_pairs: set[tuple[str, str]] = set()
        cell = max(2.0, max_req)

        def _emit(
            oid_a: str,
            oid_b: str,
            net_a: str,
            net_b: str,
            dist: float,
            req: float,
            dv: float | None,
            source_basis: str,
            loc: Point | None,
        ) -> None:
            key = (oid_a, oid_b) if oid_a <= oid_b else (oid_b, oid_a)
            if key in seen_obj_pairs:
                return
            seen_obj_pairs.add(key)
            dv_txt = f"（ΔV={dv:g}V）" if dv is not None else ""
            out.append(
                Violation(
                    rule_id=self.id,
                    severity=sev_cfg,
                    objects=[oid_a, oid_b],
                    measured=round(dist, 4),
                    limit=round(req, 4),
                    message=(
                        f"{oid_a}({net_a}) 与 {oid_b}({net_b}){dv_txt} 实测间距 {dist:.4f} mm，"
                        f"小于电压差最小间距 {req:.4f} mm"
                    ),
                    basis=source_basis,
                    location=loc,
                    fix_hint=f"拉大 {oid_a} 与 {oid_b} 间距至 ≥{req:.4f} mm 或在高压侧开槽增加爬电距离",
                )
            )

        # 预提取声明网络图元及其精确几何与 AABB
        rel_pads = [
            p for p in geo.pads
            if is_copper_layer(p.layer) and (p.net or "").strip().upper() in active_nets
        ]
        pad_shapes = [pad_shape(p) for p in rel_pads]
        pad_boxes = [shape_aabb(s) for s in pad_shapes]
        pad_thru = [is_through_pad(p) for p in rel_pads]
        pad_layers = [copper_layer_key(p.layer) for p in rel_pads]
        pad_inner = [(not pad_thru[i]) and is_internal_copper_layer(rel_pads[i].layer) for i in range(len(rel_pads))]
        pad_nets = [p.net.strip().upper() for p in rel_pads]

        rel_tracks = []
        track_shape_lists = []
        track_boxes = []
        track_layers = []
        track_inner = []
        track_nets = []
        for t in geo.tracks:
            if not is_copper_layer(t.layer):
                continue
            nu = (t.net or "").strip().upper()
            if nu not in active_nets:
                continue
            shs = track_shapes(t)
            if not shs:
                continue
            rel_tracks.append(t)
            track_shape_lists.append(shs)
            track_boxes.append(_track_total_aabb(shs))
            track_layers.append(copper_layer_key(t.layer))
            track_inner.append(is_internal_copper_layer(t.layer))
            track_nets.append(nu)

        rel_vias = [v for v in geo.vias if (v.net or "").strip().upper() in active_nets]
        via_shapes = [via_pad_shape(v) for v in rel_vias]
        via_boxes = [shape_aabb(s) for s in via_shapes]
        via_nets = [v.net.strip().upper() for v in rel_vias]

        pad_grid = _build_grid(pad_boxes, cell) if pad_boxes else {}
        track_grid = _build_grid(track_boxes, cell) if track_boxes else {}
        via_grid = _build_grid(via_boxes, cell) if via_boxes else {}

        # 1. 焊盘-焊盘（含通孔焊盘跨层交互，空间网格加速）
        if len(rel_pads) >= 2:
            for i in range(len(rel_pads)):
                for j in _query_grid(pad_grid, pad_boxes[i], max_req, cell):
                    if j <= i or pad_nets[i] == pad_nets[j]:
                        continue
                    if not (pad_thru[i] or pad_thru[j] or pad_layers[i] == pad_layers[j]):
                        continue
                    # 同层筛选后，只要一方是内层单层焊盘，另一方即使是通孔也只在该内层相遇。
                    sc = "B1" if (pad_inner[i] or pad_inner[j]) else surface_class
                    req, dv, src_basis = _get_req(pad_nets[i], pad_nets[j], sc)
                    if req is None or not _aabb_within(pad_boxes[i], pad_boxes[j], req):
                        continue
                    d = shape_distance(pad_shapes[i], pad_shapes[j])
                    if d + 1e-4 < req:
                        pa, pb = rel_pads[i], rel_pads[j]
                        _emit(pa.id, pb.id, pa.net, pb.net, d, req, dv, src_basis, Point((pa.x + pb.x) / 2.0, (pa.y + pb.y) / 2.0))

        # 2. 同层走线-走线（空间网格加速）
        if len(rel_tracks) >= 2:
            for i in range(len(rel_tracks)):
                for j in _query_grid(track_grid, track_boxes[i], max_req, cell):
                    if j <= i or track_nets[i] == track_nets[j] or track_layers[i] != track_layers[j]:
                        continue
                    sc = "B1" if track_inner[i] else surface_class
                    req, dv, src_basis = _get_req(track_nets[i], track_nets[j], sc)
                    if req is None or not _aabb_within(track_boxes[i], track_boxes[j], req):
                        continue
                    d = min(
                        (shape_distance(sa, sb) for sa in track_shape_lists[i] for sb in track_shape_lists[j]),
                        default=1e9,
                    )
                    if d + 1e-4 < req:
                        ta, tb = rel_tracks[i], rel_tracks[j]
                        _emit(ta.id, tb.id, ta.net, tb.net, d, req, dv, src_basis, _track_midpoint(ta.pts))

        # 3. 走线-焊盘（含通孔焊盘跨层交互，空间网格加速）
        if rel_tracks and rel_pads:
            for ti, ta in enumerate(rel_tracks):
                tbox = track_boxes[ti]
                tnet = track_nets[ti]
                tlyr = track_layers[ti]
                t_in = track_inner[ti]
                sc = "B1" if t_in else surface_class
                for pi in _query_grid(pad_grid, tbox, max_req, cell):
                    if tnet == pad_nets[pi]:
                        continue
                    if not (pad_thru[pi] or tlyr == pad_layers[pi]):
                        continue
                    req, dv, src_basis = _get_req(tnet, pad_nets[pi], sc)
                    if req is None or not _aabb_within(tbox, pad_boxes[pi], req):
                        continue
                    d = min((shape_distance(sa, pad_shapes[pi]) for sa in track_shape_lists[ti]), default=1e9)
                    if d + 1e-4 < req:
                        pb = rel_pads[pi]
                        _emit(ta.id, pb.id, ta.net, pb.net, d, req, dv, src_basis, Point(pb.x, pb.y))

        # 4. 过孔-过孔（贯通外层，空间网格加速）
        if len(rel_vias) >= 2:
            for i in range(len(rel_vias)):
                for j in _query_grid(via_grid, via_boxes[i], max_req, cell):
                    if j <= i or via_nets[i] == via_nets[j]:
                        continue
                    req, dv, src_basis = _get_req(via_nets[i], via_nets[j], surface_class)
                    if req is None or not _aabb_within(via_boxes[i], via_boxes[j], req):
                        continue
                    va, vb = rel_vias[i], rel_vias[j]
                    d = math.hypot(va.x - vb.x, va.y - vb.y) - (va.pad + vb.pad) / 2.0
                    if d + 1e-4 < req:
                        _emit(va.id, vb.id, va.net, vb.net, d, req, dv, src_basis, Point((va.x + vb.x) / 2.0, (va.y + vb.y) / 2.0))

        # 5. 过孔-焊盘（过孔贯穿全层：遇内层非通孔焊盘按 B1，否则按外层口径）
        if rel_vias and rel_pads:
            for vi, va in enumerate(rel_vias):
                vbox = via_boxes[vi]
                vnet = via_nets[vi]
                vsh = via_shapes[vi]
                for pi in _query_grid(pad_grid, vbox, max_req, cell):
                    if vnet == pad_nets[pi]:
                        continue
                    sc = "B1" if pad_inner[pi] else surface_class
                    req, dv, src_basis = _get_req(vnet, pad_nets[pi], sc)
                    if req is None or not _aabb_within(vbox, pad_boxes[pi], req):
                        continue
                    d = shape_distance(vsh, pad_shapes[pi])
                    if d + 1e-4 < req:
                        pb = rel_pads[pi]
                        _emit(va.id, pb.id, va.net, pb.net, d, req, dv, src_basis, Point((va.x + pb.x) / 2.0, (va.y + pb.y) / 2.0))

        # 6. 过孔-走线（过孔贯穿全层：遇内层走线按 B1，外层走线按外层口径）
        if rel_vias and rel_tracks:
            for vi, va in enumerate(rel_vias):
                vbox = via_boxes[vi]
                vnet = via_nets[vi]
                vsh = via_shapes[vi]
                for ti in _query_grid(track_grid, vbox, max_req, cell):
                    if vnet == track_nets[ti]:
                        continue
                    sc = "B1" if track_inner[ti] else surface_class
                    req, dv, src_basis = _get_req(vnet, track_nets[ti], sc)
                    if req is None or not _aabb_within(vbox, track_boxes[ti], req):
                        continue
                    d = min((shape_distance(vsh, sa) for sa in track_shape_lists[ti]), default=1e9)
                    if d + 1e-4 < req:
                        tb = rel_tracks[ti]
                        _emit(va.id, tb.id, va.net, tb.net, d, req, dv, src_basis, Point(va.x, va.y))

        # 7. 铺铜 Zone ↔ 焊盘 / 走线 / 过孔（支持高顶点铺铜边索引与反焊盘挖空 holes）
        rel_zones = [
            z for z in (getattr(geo, "zones", None) or [])
            if is_copper_layer(z.layer)
            and len(getattr(z, "pts", None) or []) >= 3
            and (z.net or "").strip().upper() in active_nets
        ]
        if rel_zones:
            for z in rel_zones:
                znet = z.net.strip().upper()
                zlyr = copper_layer_key(z.layer)
                z_sc = "B1" if is_internal_copper_layer(z.layer) else surface_class
                ipoly = _IndexedPolygon(z.pts, cell=cell)
                zbox = ipoly.bbox

                # 7a. Zone <-> Pad
                if pad_grid:
                    for pi in _query_grid(pad_grid, zbox, max_req, cell):
                        if znet == pad_nets[pi]:
                            continue
                        if not (pad_thru[pi] or zlyr == pad_layers[pi]):
                            continue
                        req, dv, src_basis = _get_req(znet, pad_nets[pi], z_sc)
                        if req is None or not _aabb_within(zbox, pad_boxes[pi], req):
                            continue
                        pb = rel_pads[pi]
                        d = _zone_shape_distance(z, ipoly, pad_shapes[pi], pad_boxes[pi], Point(pb.x, pb.y), req)
                        if d + 1e-4 < req:
                            _emit(z.id, pb.id, z.net, pb.net, d, req, dv, src_basis, Point(pb.x, pb.y))

                # 7b. Zone <-> Track
                if track_grid:
                    for ti in _query_grid(track_grid, zbox, max_req, cell):
                        if znet == track_nets[ti] or zlyr != track_layers[ti]:
                            continue
                        req, dv, src_basis = _get_req(znet, track_nets[ti], z_sc)
                        if req is None or not _aabb_within(zbox, track_boxes[ti], req):
                            continue
                        tb = rel_tracks[ti]
                        best_d = req + 1.0
                        for sa in track_shape_lists[ti]:
                            sbox = shape_aabb(sa)
                            if not _aabb_within(zbox, sbox, req):
                                continue
                            scenter = Point((sbox[0] + sbox[2]) / 2.0, (sbox[1] + sbox[3]) / 2.0)
                            d = _zone_shape_distance(z, ipoly, sa, sbox, scenter, req)
                            if d < best_d:
                                best_d = d
                                if best_d <= 1e-9:
                                    break
                        if best_d + 1e-4 < req:
                            _emit(z.id, tb.id, z.net, tb.net, best_d, req, dv, src_basis, _track_midpoint(tb.pts))

                # 7c. Zone <-> Via
                if via_grid:
                    for vi in _query_grid(via_grid, zbox, max_req, cell):
                        if znet == via_nets[vi]:
                            continue
                        req, dv, src_basis = _get_req(znet, via_nets[vi], z_sc)
                        if req is None or not _aabb_within(zbox, via_boxes[vi], req):
                            continue
                        vb = rel_vias[vi]
                        d = _zone_shape_distance(z, ipoly, via_shapes[vi], via_boxes[vi], Point(vb.x, vb.y), req)
                        if d + 1e-4 < req:
                            _emit(z.id, vb.id, z.net, vb.net, d, req, dv, src_basis, Point(vb.x, vb.y))

        return out
