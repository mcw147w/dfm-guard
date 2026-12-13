"""线宽 / 板边距 / 拼板间距 / V-CUT 余量。"""

from __future__ import annotations

from typing import Any

from ..geometry_engine import (
    pad_shape,
    shape_to_board_edge,
    shape_to_segment,
    track_shapes,
    via_pad_shape,
)
from ..models import Board, Geometry, Point, Severity, Violation, is_copper_layer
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
        from ..feature_recognizer import recognize_features

        route_lim = float(cfg["min_board_edge_margin_mm"])
        vcut_lim = float(cfg.get("vcut_clearance_mm", 0.40))
        out: list[Violation] = []
        exempt_ids = recognize_features(geo).exempt_ids_for("board_edge_margin")

        def _note(is_vcut: bool) -> str:
            return "（V-CUT 边）" if is_vcut else ""

        for pad in geo.pads:
            if pad.id in exempt_ids:
                continue
            d, limit, is_vcut = _edge_limit(pad_shape(pad), geo.board, route_lim, vcut_lim)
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

        for tr in geo.tracks:
            if not is_copper_layer(tr.layer):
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
                d = shape_to_segment(pad_shape(pad), a, b)
                if d >= clearance - 1e-12:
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
        return out
