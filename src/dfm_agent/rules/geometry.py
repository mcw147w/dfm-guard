"""线宽 / 板边距 / 拼板间距 / V-CUT 余量。"""

from __future__ import annotations

from typing import Any

from ..geometry_engine import (
    Polygon,
    pad_hole_shape, pad_shape,
    shape_aabb,
    shape_distance,
    shape_to_board_edge,
    shape_to_segment,
    track_shapes,
    via_pad_shape,
)
from ..config import severity_for
from ..models import Board, Geometry, Point, Severity, Violation, is_copper_layer
from ..panelize import PanelSpec
from .base import Rule, register


@register
class TraceWidth(Rule):
    id = "trace_width"
    name = "走线线宽"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：最小线宽极限 0.10 mm（1oz 单双面）/ 0.09 mm（多层），低于极限无法生产"
    description = "走线宽度低于板厂物理制造极限。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_trace_width_mm"])
        return f"嘉立创官方工艺：最小线宽物理极限 {lim:.2f} mm（低于极限无法生产）"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        limit = float(cfg["min_trace_width_mm"])
        out: list[Violation] = []
        for tr in geo.tracks:
            if not is_copper_layer(tr.layer):
                continue
            if tr.width >= limit:
                continue
            first = tr.pts[0] if tr.pts else Point(0, 0)
            out.append(
                self.violate(
                    f"走线 {tr.id} 线宽 {tr.width:.3f} mm < 下限 {limit:.3f} mm"
                    f"（网络 {tr.net}，层 {tr.layer}）",
                    [tr.id],
                    cfg,
                    location=first,
                    measured=tr.width,
                    limit=limit,
                    fix_hint=f"将 {tr.id} 加宽至 {limit:.3f} mm 以上，并复核阻抗",
                )
            )
        return out


def _vcut_board_edges(board: Board) -> set[str]:
    """返回与 V-CUT 线重合的板边名（left/right/bottom/top）。"""
    if not getattr(board, "vcut_enabled", False):
        return set()
    lines = getattr(board, "vcut_lines", None) or []
    tol = 0.05
    names: set[str] = set()
    for line in lines:
        if not isinstance(line, (list, tuple)) or len(line) < 2:
            continue
        try:
            orient = str(line[0]).lower()
            pos = float(line[1])
        except (TypeError, ValueError):
            continue
        if orient == "v":
            if abs(pos) <= tol:
                names.add("left")
            if abs(pos - board.width) <= tol:
                names.add("right")
        elif orient == "h":
            if abs(pos) <= tol:
                names.add("bottom")
            if abs(pos - board.height) <= tol:
                names.add("top")
    return names


def _edge_limit(
    shape: Any, board: Board, route_lim: float, vcut_lim: float
) -> tuple[float, float, bool]:
    """返回 (到板边距离, 适用下限, 最近边是否为 V-CUT 边)。"""
    d = shape_to_board_edge(shape, board)
    vcut_edges = _vcut_board_edges(board)
    if not vcut_edges:
        return d, route_lim, False
    edges = {
        "left": (Point(0.0, 0.0), Point(0.0, board.height)),
        "right": (Point(board.width, 0.0), Point(board.width, board.height)),
        "bottom": (Point(0.0, 0.0), Point(board.width, 0.0)),
        "top": (Point(0.0, board.height), Point(board.width, board.height)),
    }
    dists = {name: shape_to_segment(shape, a, b) for name, (a, b) in edges.items()}
    nearest = min(dists.values())
    nearest_edges = [name for name, dv in dists.items() if dv <= nearest + 1e-9]
    is_vcut = any(name in vcut_edges for name in nearest_edges)
    return d, (vcut_lim if is_vcut else route_lim), is_vcut


@register
class BoardEdgeMargin(Rule):
    id = "board_edge_margin"
    name = "板边安全距离"
    default_severity = Severity.MORTAL
    basis = "嘉立创官方工艺：锣边处铜/孔到板框最小 0.20 mm"
    description = "焊盘、过孔、走线离板边太近，铣板时会露铜或破孔。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_board_edge_margin_mm"])
        return f"嘉立创官方工艺：锣边处铜/孔到板框最小 {lim:.2f} mm"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        from ..feature_recognizer import get_feature_report

        route_lim = float(cfg["min_board_edge_margin_mm"])
        vcut_lim = float(cfg.get("vcut_clearance_mm", 0.40))
        out: list[Violation] = []
        if (geo.board.width <= 0 or geo.board.height <= 0) and not geo.board.outline:
            return out
        feat_report = get_feature_report(geo)
        exempt_ids = feat_report.exempt_ids_for("board_edge_margin")

        def _note(is_vcut: bool) -> str:
            return "（V-CUT 边）" if is_vcut else ""

        for pad in geo.pads:
            if pad.id in exempt_ids:
                continue
            cands = []
            if pad.w > 0 and pad.h > 0:
                cands.append(_edge_limit(pad_shape(pad), geo.board, route_lim, vcut_lim))
            hsh = pad_hole_shape(pad)
            if hsh is not None:
                cands.append(_edge_limit(hsh, geo.board, route_lim, vcut_lim))
            if not cands:
                continue
            d, limit, is_vcut = min(cands, key=lambda item: item[0])
            if d >= limit - 1e-12:
                continue
            out.append(
                self.violate(
                    f"焊盘 {pad.id} 距板边 {d:.3f} mm < 下限 {limit:.3f} mm{_note(is_vcut)}",
                    [pad.id],
                    cfg,
                    location=Point(pad.x, pad.y),
                    measured=d,
                    limit=limit,
                    fix_hint=f"将 {pad.id} 向内移 {limit - d + 0.01:.3f} mm",
                )
            )

        for via in geo.vias:
            if via.id in exempt_ids:
                continue
            d, limit, is_vcut = _edge_limit(via_pad_shape(via), geo.board, route_lim, vcut_lim)
            if d >= limit - 1e-12:
                continue
            out.append(
                self.violate(
                    f"过孔 {via.id} 距板边 {d:.3f} mm < 下限 {limit:.3f} mm{_note(is_vcut)}",
                    [via.id],
                    cfg,
                    location=Point(via.x, via.y),
                    measured=d,
                    limit=limit,
                    fix_hint=f"将 {via.id} 向内移 {limit - d + 0.01:.3f} mm",
                )
            )

        cast_fanout_pads = [
            p for p in geo.pads
            if p.id in {oid for ct in feat_report.by_kind("CASTELLATED", min_confidence=0.85) for oid in ct.object_ids}
        ]

        def _is_cast_fanout_track(tr_obj: Any) -> bool:
            if not cast_fanout_pads or not tr_obj.net or not tr_obj.pts:
                return False
            for cp in cast_fanout_pads:
                if cp.net != tr_obj.net:
                    continue
                rad = max(cp.w, cp.h) * 0.5 + 0.10
                for pt in (tr_obj.pts[0], tr_obj.pts[-1]):
                    if (pt.x - cp.x) ** 2 + (pt.y - cp.y) ** 2 <= rad * rad:
                        return True
            return False

        for tr in geo.tracks:
            if not is_copper_layer(tr.layer):
                continue
            if _is_cast_fanout_track(tr):
                continue
            hits: list[tuple[float, float, bool]] = []
            for cap in track_shapes(tr):
                d, limit, is_vcut = _edge_limit(cap, geo.board, route_lim, vcut_lim)
                if d < limit - 1e-12:
                    hits.append((d, limit, is_vcut))
            if not hits:
                continue
            d, limit, is_vcut = min(hits, key=lambda item: item[0])
            out.append(
                self.violate(
                    f"走线 {tr.id} 距板边 {d:.3f} mm < 下限 {limit:.3f} mm{_note(is_vcut)}",
                    [tr.id],
                    cfg,
                    location=tr.pts[0] if tr.pts else Point(0, 0),
                    measured=d,
                    limit=limit,
                    fix_hint=f"内移走线 {tr.id} 或收窄板框",
                )
            )

        for zone in (getattr(geo, "zones", None) or []):
            if len(zone.pts) < 3 or not is_copper_layer(zone.layer):
                continue
            d, limit, is_vcut = _edge_limit(Polygon(tuple(zone.pts)), geo.board, route_lim, vcut_lim)
            if d >= limit - 1e-12:
                continue
            out.append(
                self.violate(
                    f"铺铜 {zone.id} 距板边 {d:.3f} mm < 下限 {limit:.3f} mm{_note(is_vcut)}",
                    [zone.id],
                    cfg,
                    location=zone.pts[0],
                    measured=d,
                    limit=limit,
                    fix_hint=f"内缩铺铜 {zone.id} 距板边至 ≥{limit:.2f} mm",
                )
            )

        # ---- 嘉立创半孔专项工艺门禁（最小孔径 0.50mm / 最小单板 10×10mm / 距非半孔异网铜 >= 1.0mm）----
        cast_tags = feat_report.by_kind("CASTELLATED", min_confidence=0.85)
        if cast_tags:
            min_cast_board = float(cfg["castellated_min_board_mm"])
            min_cast_drill = float(cfg["castellated_min_drill_mm"])
            min_cast_cu_clr = float(cfg["castellated_copper_clearance_mm"])
            if (geo.board.width > 0 and geo.board.height > 0 and
                    (geo.board.width < min_cast_board - 1e-9 or geo.board.height < min_cast_board - 1e-9)):
                min_dim = min(geo.board.width, geo.board.height)
                out.append(
                    self.violate(
                        f"半孔板单板尺寸 {geo.board.width:.2f}×{geo.board.height:.2f} mm < 嘉立创半孔工艺下限 {min_cast_board:.0f}×{min_cast_board:.0f} mm",
                        ["BOARD"],
                        cfg,
                        location=Point(geo.board.width / 2.0, geo.board.height / 2.0),
                        measured=min_dim,
                        limit=min_cast_board,
                        fix_hint=f"将半孔单板外形扩大至至少 {min_cast_board:.0f}×{min_cast_board:.0f} mm",
                    )
                )

            all_cast_ids: set[str] = set()
            for ct in cast_tags:
                all_cast_ids.update(ct.object_ids)

            pad_by_id = {p.id: p for p in geo.pads}
            cast_pads = [pad_by_id[pid] for pid in sorted(all_cast_ids) if pid in pad_by_id]
            non_cast_pads = [p for p in geo.pads if p.id not in all_cast_ids]

            for cp in cast_pads:
                drill = float(getattr(cp, "hole_diameter", 0.0) or 0.0)
                if 0 < drill < min_cast_drill - 1e-9:
                    out.append(
                        self.violate(
                            f"半孔 {cp.id} 钻孔径 {drill:.3f} mm < 嘉立创半孔工艺下限 {min_cast_drill:.2f} mm",
                            [cp.id],
                            cfg,
                            location=Point(cp.x, cp.y),
                            measured=drill,
                            limit=min_cast_drill,
                            fix_hint=f"将半孔 {cp.id} 钻孔径加大至 {min_cast_drill:.2f} mm 及以上（推荐 0.60~0.80 mm）",
                        )
                    )

                cshape = pad_shape(cp)
                best_d = 1e9
                best_obj: str | None = None
                for op in non_cast_pads:
                    if cp.net and op.net and cp.net == op.net:
                        continue
                    if abs(op.x - cp.x) > (cp.w + op.w) * 0.5 + min_cast_cu_clr + 0.5:
                        continue
                    if abs(op.y - cp.y) > (cp.h + op.h) * 0.5 + min_cast_cu_clr + 0.5:
                        continue
                    d = shape_distance(cshape, pad_shape(op))
                    if d < best_d:
                        best_d = d
                        best_obj = op.id
                for v in geo.vias:
                    if cp.net and v.net and cp.net == v.net:
                        continue
                    if abs(v.x - cp.x) > cp.w * 0.5 + v.pad * 0.5 + min_cast_cu_clr + 0.5:
                        continue
                    if abs(v.y - cp.y) > cp.h * 0.5 + v.pad * 0.5 + min_cast_cu_clr + 0.5:
                        continue
                    d = shape_distance(cshape, via_pad_shape(v))
                    if d < best_d:
                        best_d = d
                        best_obj = v.id
                cx0, cy0, cx1, cy1 = shape_aabb(cshape)
                cast_reach = min_cast_cu_clr + 0.5
                for tr in geo.tracks:
                    if not is_copper_layer(tr.layer) or not tr.pts:
                        continue
                    if cp.net and tr.net and cp.net == tr.net:
                        continue
                    hw = tr.width * 0.5
                    txs = [pt.x for pt in tr.pts]
                    tys = [pt.y for pt in tr.pts]
                    if (
                        max(txs) + hw + cast_reach < cx0
                        or cx1 + cast_reach < min(txs) - hw
                        or max(tys) + hw + cast_reach < cy0
                        or cy1 + cast_reach < min(tys) - hw
                    ):
                        continue
                    for cap in track_shapes(tr):
                        d = shape_distance(cshape, cap)
                        if d < best_d:
                            best_d = d
                            best_obj = tr.id
                for zone in (getattr(geo, "zones", None) or []):
                    if len(zone.pts) < 3 or not is_copper_layer(zone.layer):
                        continue
                    if cp.net and zone.net and cp.net == zone.net:
                        continue
                    zxs = [pt.x for pt in zone.pts]
                    zys = [pt.y for pt in zone.pts]
                    if (
                        max(zxs) + cast_reach < cx0
                        or cx1 + cast_reach < min(zxs)
                        or max(zys) + cast_reach < cy0
                        or cy1 + cast_reach < min(zys)
                    ):
                        continue
                    d = shape_distance(cshape, Polygon(tuple(zone.pts)))
                    if d < best_d:
                        best_d = d
                        best_obj = zone.id
                if best_obj is not None and best_d < min_cast_cu_clr - 1e-9:
                    out.append(
                        self.violate(
                            f"半孔 {cp.id} 距邻近非半孔铜 {best_obj} 仅 {best_d:.3f} mm < 嘉立创半孔工艺下限 {min_cast_cu_clr:.2f} mm",
                            [cp.id, best_obj],
                            cfg,
                            location=Point(cp.x, cp.y),
                            measured=best_d,
                            limit=min_cast_cu_clr,
                            fix_hint=f"将 {best_obj} 退让至距半孔 {cp.id} 至少 {min_cast_cu_clr:.2f} mm",
                        )
                    )
        return out


@register
class PanelSpacing(Rule):
    id = "panel_spacing"
    name = "拼板间距"
    default_severity = Severity.COST
    basis = "嘉立创拼板工艺：邮票孔/铣槽拼板单元间距最小 1.60 mm"
    description = "拼板单元之间间距不足，铣槽会切到邻近单元。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        lim = float(cfg["min_panel_spacing_mm"])
        return f"嘉立创拼板工艺：邮票孔/铣槽拼板单元间距最小 {lim:.2f} mm"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        if not geo.board.is_panel:
            return []
        limit = float(cfg["min_panel_spacing_mm"])
        spacing = getattr(geo.board, "unit_spacing", None)
        if spacing is None:
            return []
        if spacing >= limit:
            return []
        return [
            self.violate(
                f"拼板单元间距 {spacing:.3f} mm < 下限 {limit:.3f} mm",
                ["BOARD"],
                cfg,
                location=Point(geo.board.width / 2, geo.board.height / 2),
                measured=spacing,
                limit=limit,
                fix_hint=f"将拼板间距调至 {limit:.3f} mm 以上",
            )
        ]


@register
class VcutMargin(Rule):
    id = "vcut_margin"
    name = "V-CUT 余量"
    default_severity = Severity.COST
    basis = "嘉立创 V-CUT 工艺：相邻 V 割线极限 2.00 mm；器件/铜到 V-CUT 线最小 0.40 mm"
    description = "启用 V-CUT 时，器件或铜离切割线太近会被切伤。"

    def format_basis(self, cfg: dict[str, Any] | None = None) -> str:
        if not cfg:
            return self.basis
        tab = float(cfg["vcut_min_tab_mm"])
        clr = float(cfg["vcut_clearance_mm"])
        return f"嘉立创 V-CUT 工艺：连接筋最小 {tab:.2f} mm；铜到 V-CUT 线最小 {clr:.2f} mm"

    def check(self, geo: Geometry, cfg: dict[str, Any]) -> list[Violation]:
        if not geo.board.vcut_enabled:
            return []
        clearance = float(cfg["vcut_clearance_mm"])
        tab_min = float(cfg["vcut_min_tab_mm"])
        out: list[Violation] = []

        vcut_lines = getattr(geo.board, "vcut_lines", None) or []
        for idx, line in enumerate(vcut_lines):
            orient, pos = line[0], float(line[1])
            label = f"V-CUT#{idx + 1}({orient}@{pos:.2f})"
            if orient == "h":
                a, b = Point(0, pos), Point(geo.board.width, pos)
            else:
                a, b = Point(pos, 0), Point(pos, geo.board.height)

            for pad in geo.pads:
                dists = []
                if pad.w > 0 and pad.h > 0:
                    dists.append(shape_to_segment(pad_shape(pad), a, b))
                hsh = pad_hole_shape(pad)
                if hsh is not None:
                    dists.append(shape_to_segment(hsh, a, b))
                if not dists:
                    continue
                d = min(dists)
                if d >= clearance - 1e-4:
                    continue
                out.append(
                    self.violate(
                        f"焊盘 {pad.id} 距 {label} 仅 {d:.3f} mm < 下限 {clearance:.3f} mm",
                        [pad.id, label],
                        cfg,
                        location=Point(pad.x, pad.y),
                        measured=d,
                        limit=clearance,
                        fix_hint=f"移开 {pad.id} 或调整 V-CUT 位置",
                    )
                )

            for via in geo.vias:
                d = shape_to_segment(via_pad_shape(via), a, b)
                if d >= clearance - 1e-12:
                    continue
                out.append(
                    self.violate(
                        f"过孔 {via.id} 距 {label} 仅 {d:.3f} mm < 下限 {clearance:.3f} mm",
                        [via.id, label],
                        cfg,
                        location=Point(via.x, via.y),
                        measured=d,
                        limit=clearance,
                        fix_hint=f"移开过孔 {via.id} 或调整 V-CUT 位置",
                    )
                )

            for tr in geo.tracks:
                if not is_copper_layer(tr.layer):
                    continue
                caps = track_shapes(tr)
                if not caps:
                    continue
                d = min(shape_to_segment(cap, a, b) for cap in caps)
                if d >= clearance - 1e-12:
                    continue
                loc = tr.pts[0] if tr.pts else Point(0.0, 0.0)
                out.append(
                    self.violate(
                        f"走线 {tr.id} 距 {label} 仅 {d:.3f} mm < 下限 {clearance:.3f} mm",
                        [tr.id, label],
                        cfg,
                        location=loc,
                        measured=d,
                        limit=clearance,
                        fix_hint=f"将走线 {tr.id} 退让至距 {label} 至少 {clearance:.2f} mm",
                    )
                )

            for zone in (getattr(geo, "zones", None) or []):
                if len(zone.pts) < 3 or not is_copper_layer(zone.layer):
                    continue
                d = shape_to_segment(Polygon(tuple(zone.pts)), a, b)
                if d >= clearance - 1e-4:
                    continue
                out.append(
                    self.violate(
                        f"铺铜 {zone.id} 距 {label} 仅 {d:.3f} mm < 下限 {clearance:.3f} mm",
                        [zone.id, label],
                        cfg,
                        location=zone.pts[0],
                        measured=d,
                        limit=clearance,
                        fix_hint=f"将铺铜 {zone.id} 退让至距 {label} 至少 {clearance:.2f} mm",
                    )
                )

        tabs = getattr(geo.board, "vcut_tab_widths", None) or []
        for idx, tw in enumerate(tabs):
            if tw >= tab_min:
                continue
            out.append(
                self.violate(
                    f"V-CUT 第 {idx + 1} 处连接筋 {tw:.3f} mm < 下限 {tab_min:.3f} mm",
                    [f"VCUT_TAB_{idx + 1}"],
                    cfg,
                    measured=tw,
                    limit=tab_min,
                    fix_hint=f"加宽连接筋至 {tab_min:.3f} mm 以上，或改邮票孔拼板",
                )
            )

        # 旧快照的 width/height 已是外形，PANELIZE 静态解析则另有整拼尺寸。
        pw, ph = getattr(geo.board, "vcut_panel_mm", (geo.board.width, geo.board.height))
        vcut_min_panel = float(cfg.get("vcut_min_panel_mm", PanelSpec.vcut_min_panel))
        vcut_max_panel = float(cfg.get("vcut_max_panel_mm", PanelSpec.vcut_max_panel))
        if geo.board.is_panel and 0 < min(pw, ph) < vcut_min_panel - 1e-9:
            v = self.violate(
                f"V-CUT 拼板外形 {pw:.2f}×{ph:.2f} mm 小于嘉立创最小夹持尺寸 {vcut_min_panel:.0f}×{vcut_min_panel:.0f} mm",
                ["BOARD"],
                cfg,
                location=Point(geo.board.width / 2.0, geo.board.height / 2.0),
                measured=min(pw, ph),
                limit=vcut_min_panel,
                fix_hint=f"增大拼数使拼板长宽均 >= {vcut_min_panel:.0f} mm，或改用邮票孔/CNC 锣空拼板",
            )
            v.severity = severity_for(cfg, "vcut_hard_gate", Severity.MORTAL)
            out.append(v)

        if geo.board.is_panel and max(pw, ph) > vcut_max_panel + 1e-9:
            v = self.violate(
                f"V-CUT 拼板外形 {pw:.2f}×{ph:.2f} mm 超过最大尺寸 {vcut_max_panel:g} mm",
                ["BOARD", "VCUT_MAX"], cfg,
                location=Point(geo.board.width / 2.0, geo.board.height / 2.0),
                measured=max(pw, ph), limit=vcut_max_panel,
                fix_hint="减少行列数并计入两侧工艺边后复核拼板外形",
            )
            v.severity = severity_for(cfg, "vcut_hard_gate", Severity.MORTAL)
            out.append(v)

        # ---- 含半孔的板边严禁 V-CUT（产线红线：必须改用 CNC 锣空 / 邮票孔）----
        from ..feature_recognizer import get_feature_report

        cast_tags = get_feature_report(geo).by_kind("CASTELLATED", min_confidence=0.85)
        if cast_tags:
            vcut_edges = _vcut_board_edges(geo.board)
            for ct in cast_tags:
                cx, cy = ct.center
                conflict = bool(ct.edge and ct.edge in vcut_edges)
                if not conflict and vcut_lines:
                    for line in vcut_lines:
                        orient, pos = str(line[0]).lower(), float(line[1])
                        if orient == "h" and abs(cy - pos) <= 0.5:
                            conflict = True
                            break
                        if orient == "v" and abs(cx - pos) <= 0.5:
                            conflict = True
                            break
                if conflict:
                    v = self.violate(
                        f"板边（{ct.edge or 'edge'}）含金属化半孔阵列且启用了 V-CUT：嘉立创规范严禁半孔边走 V-CUT，必须改用 CNC 锣空或邮票孔分板",
                        sorted(ct.object_ids),
                        cfg,
                        location=Point(cx, cy),
                        measured=0.0,
                        limit=1.0,
                        fix_hint="将半孔所在板边由 V-CUT 改为 CNC 锣空（无连接）或邮票孔拼板",
                    )
                    v.severity = severity_for(cfg, "vcut_hard_gate", Severity.MORTAL)
                    out.append(v)

        return out
