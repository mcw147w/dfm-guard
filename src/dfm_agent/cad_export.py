"""零依赖 CAD/CAM 拼板工程图导出器（AutoCAD R12 ASCII DXF + RS-274X Gerber .GKO + 板厂下单工艺包 ZIP）。

支持三种拼板模式统一导出：
  1. 单板精确拼板（PackingResult + PanelSpec）
  2. 双面 SMT 阴阳拼（YinYangResult，含 TOP_BOARDS / BOTTOM_BOARDS 分层）
  3. 多板混拼（MultiPanelResult，含贯通/受阻 V-CUT 刀路）

输出坐标原点统一为拼板左下角 (0, 0)，单位毫米（mm），可直接导入：
  - AutoCAD / LibreCAD / KiCad / 嘉立创 EDA 专业版（DXF 分层图元）
  - Gerbv / CAM350 / 嘉立创下单助手（RS-274X Gerber 边框与工艺参考层）
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path
from typing import Any

from .multi_panel import MultiPanelResult, render_multi_panel_html
from .panel_guide import summary as guide_summary
from .panelize import PackingResult, PanelDfmCheck, PanelSpec
from .yinyang import YinYangResult, render_yin_yang_html


def _tooling_and_fiducials(pw: float, ph: float, rail: float) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """按嘉立创 SMT 工艺边规范生成 4 个 Ø2.0mm NPTH 定位孔与 3 个 L 形防反 Ø1.0mm Mark 点（mm）。"""
    if rail < 3.0 or pw <= 2 * rail or ph <= 2 * rail:
        return [], []
    off = rail * 0.5
    holes = [
        (off, off),
        (pw - off, off),
        (off, ph - off),
        (pw - off, ph - off),
    ]
    # L 形三点防反（左下、左上、右下），严格遵循嘉立创 SMT 规范：光点中心距板边 >= 3.85mm（避开 3mm 导轨）
    f_edge = max(3.85, off) if rail >= 4.5 else off
    m_off = max(f_edge + 5.0, min(rail * 2.0, pw * 0.25))
    fids = [
        (m_off, f_edge),
        (m_off, ph - f_edge),
        (pw - m_off, f_edge),
    ]
    return holes, fids


def _dxf_line(layer: str, x1: float, y1: float, x2: float, y2: float) -> list[str]:
    return [
        "0", "LINE",
        "8", layer,
        "10", f"{x1:.4f}",
        "20", f"{y1:.4f}",
        "30", "0.0000",
        "11", f"{x2:.4f}",
        "21", f"{y2:.4f}",
        "31", "0.0000",
    ]


def _dxf_rect(layer: str, x: float, y: float, w: float, h: float) -> list[str]:
    out: list[str] = []
    out.extend(_dxf_line(layer, x, y, x + w, y))
    out.extend(_dxf_line(layer, x + w, y, x + w, y + h))
    out.extend(_dxf_line(layer, x + w, y + h, x, y + h))
    out.extend(_dxf_line(layer, x, y + h, x, y))
    return out


def _dxf_circle(layer: str, cx: float, cy: float, r: float) -> list[str]:
    return [
        "0", "CIRCLE",
        "8", layer,
        "10", f"{cx:.4f}",
        "20", f"{cy:.4f}",
        "30", "0.0000",
        "40", f"{r:.4f}",
    ]


def _dxf_text(layer: str, x: float, y: float, height: float, text: str) -> list[str]:
    # R12 DXF TEXT 仅保留 ASCII 安全字符，避免部分老旧 CAM 乱码
    safe = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in text)
    return [
        "0", "TEXT",
        "8", layer,
        "10", f"{x:.4f}",
        "20", f"{y:.4f}",
        "30", "0.0000",
        "40", f"{height:.3f}",
        "1", safe,
    ]


def _dxf_header_and_layers(layers_spec: list[tuple[str, int]]) -> list[str]:
    lines: list[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$ACADVER",
        "1", "AC1009",
        "9", "$INSUNITS",
        "70", "4",   # 4 = Millimeters
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "TABLES",
        "0", "TABLE",
        "2", "LAYER",
        "70", str(len(layers_spec)),
    ]
    for lname, color in layers_spec:
        lines.extend([
            "0", "LAYER",
            "2", lname,
            "70", "0",
            "62", str(color),
            "6", "CONTINUOUS",
        ])
    lines.extend([
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
    ])
    return lines


def _g_coord(mm: float) -> str:
    """RS-274X 3.5 格式坐标（10^-5 mm 整数）。"""
    return str(int(round(mm * 100000)))


def _g_line(x1: float, y1: float, x2: float, y2: float) -> list[str]:
    return [
        f"X{_g_coord(x1)}Y{_g_coord(y1)}D02*",
        f"X{_g_coord(x2)}Y{_g_coord(y2)}D01*",
    ]


def _g_rect(x: float, y: float, w: float, h: float) -> list[str]:
    return [
        f"X{_g_coord(x)}Y{_g_coord(y)}D02*",
        f"X{_g_coord(x + w)}Y{_g_coord(y)}D01*",
        f"X{_g_coord(x + w)}Y{_g_coord(y + h)}D01*",
        f"X{_g_coord(x)}Y{_g_coord(y + h)}D01*",
        f"X{_g_coord(x)}Y{_g_coord(y)}D01*",
    ]


def _gerber_preamble(title: str, pw: float, ph: float, rail: float, cut: str) -> list[str]:
    return [
        f"G04 dfm-guard {title} (RS-274X)*",
        f"G04 Panel: {pw:.2f} x {ph:.2f} mm, rail={rail:.2f} mm, cut={cut.upper()}*",
        "%MOMM*%",
        "%FSLAX35Y35*%",
        "%LPD*%",
        "%ADD10C,0.1500*%",   # 轮廓线 0.15mm
        "%ADD11C,0.1000*%",   # V-CUT 参考刀路 0.10mm
        "%ADD12C,2.0000*%",   # 定位孔 Ø2.0mm flash
        "%ADD13C,1.0000*%",   # Mark 点 Ø1.0mm flash
        "G01*",
        "D10*",
        "G04 Panel Outer Outline*",
    ]


def _gerber_append_tooling(lines: list[str], pw: float, ph: float, rail: float) -> None:
    # 定位孔与 Mark 点属于钻孔层（panel.drl）/铜阻焊层，不在 .GKO 机械外框层闪焊以免被 CAM 误铣
    holes, fids = _tooling_and_fiducials(pw, ph, rail)
    if holes:
        coords = ", ".join(f"({hx:.2f},{hy:.2f})" for hx, hy in holes)
        lines.append(f"G04 Tooling Holes 2.0mm (see panel.drl): {coords}*")
    if fids:
        coords = ", ".join(f"({fx:.2f},{fy:.2f})" for fx, fy in fids)
        lines.append(f"G04 L-Shape Fiducials 1.0mm (see copper/mask layer): {coords}*")


def _stamp_mouse_bite_holes(
    rects: list[tuple[float, float, float, float]],
    cut: str,
    spacing: float = 1.6,
) -> list[tuple[float, float]]:
    """按嘉立创官方《邮票孔拼板制作规范》（Ø0.60mm 无铜孔、孔边间距 0.35mm 即中心距 0.95mm、每组 5 孔）生成邮票孔坐标。"""
    if str(cut).lower() != "stamp":
        return []
    holes: list[tuple[float, float]] = []
    seen: set[tuple[int, int]] = set()
    pitch = 0.95  # Ø0.60mm 孔径 + 0.35mm 边到边间隙（官方要求 >=0.30mm）

    def _add(x: float, y: float) -> None:
        key = (int(round(x * 100)), int(round(y * 100)))
        if key not in seen:
            seen.add(key)
            holes.append((round(x, 4), round(y, 4)))

    for x, y, w, h in rects:
        # 水平边中心（上边与下边）放置 5 孔邮票孔簇
        if w >= 8.0:
            cx = x + w * 0.5
            for k in range(-2, 3):
                _add(cx + k * pitch, y)
                _add(cx + k * pitch, y + h)
        # 垂直边中心（左边与右边）放置 5 孔邮票孔簇
        if h >= 8.0:
            cy = y + h * 0.5
            for k in range(-2, 3):
                _add(x, cy + k * pitch)
                _add(x + w, cy + k * pitch)
    return holes


def _render_excellon_drl(
    title: str,
    pw: float,
    ph: float,
    rail: float,
    cut: str,
    rects: list[tuple[float, float, float, float]],
    spacing: float = 0.0,
) -> str:
    """生成标准 Excellon 2 公制 NC 钻孔文件（.DRL）：T01=Ø2.00mm 定位孔，T02=Ø0.60mm 邮票孔（中心距 0.95mm）。"""
    tooling_holes, _ = _tooling_and_fiducials(pw, ph, rail)
    stamp_holes = _stamp_mouse_bite_holes(rects, cut, spacing=spacing)

    lines = [
        "M48",
        f"; dfm-guard {title} Excellon NC Drill",
        f"; Panel: {pw:.2f} x {ph:.2f} mm, rail={rail:.2f} mm, cut={str(cut).upper()}",
        "METRIC,TZ",
        "FMAT,2",
        "T01C2.000",
    ]
    if stamp_holes:
        lines.append("T02C0.600")
    lines.extend(["%", "G90", "G05"])

    if tooling_holes:
        lines.append("T01")
        for hx, hy in tooling_holes:
            lines.append(f"X{hx:.3f}Y{hy:.3f}")
    if stamp_holes:
        lines.append("T02")
        for sx, sy in stamp_holes:
            lines.append(f"X{sx:.3f}Y{sy:.3f}")

    lines.extend(["T00", "M30"])
    return "\n".join(lines) + "\n"


def export_multi_panel_drill_drl(res: MultiPanelResult) -> str:
    if not res.ok or not res.placements or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("混拼结果不可行，无法导出 Excellon .DRL")
    rects = [(p.x, p.y, p.w, p.h) for p in res.placements]
    return _render_excellon_drl("Multi-Panel", res.panel_w, res.panel_h, res.rail, res.recommended_cut, rects, res.spacing)


def write_multi_panel_drill_drl(res: MultiPanelResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_multi_panel_drill_drl(res), encoding="utf-8", newline="\n")
    return p


def export_panel_drill_drl(res: PackingResult, spec: PanelSpec) -> str:
    if not res.ok or not res.rows or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("单板拼板结果不可行，无法导出 Excellon .DRL")
    rects = [(x, y, w, h) for _, x, y, w, h, _ in _expand_single_slots(res, spec)]
    return _render_excellon_drl("Single-Board Panel", res.panel_w, res.panel_h, spec.rail, spec.cut.value, rects, spec.spacing)


def write_panel_drill_drl(res: PackingResult, spec: PanelSpec, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_panel_drill_drl(res, spec), encoding="utf-8", newline="\n")
    return p


def export_yinyang_drill_drl(res: YinYangResult) -> str:
    if not res.ok or not res.slots or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("阴阳拼结果不可行，无法导出 Excellon .DRL")
    rects = [(s.x, s.y, s.w, s.h) for s in res.slots]
    return _render_excellon_drl("Yin-Yang SMT Panel", res.panel_w, res.panel_h, res.rail, res.cut, rects, res.spacing)


def write_yinyang_drill_drl(res: YinYangResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_yinyang_drill_drl(res), encoding="utf-8", newline="\n")
    return p


# ---------------------------------------------------------------------------
# 1. 多板混拼 DXF / Gerber
# ---------------------------------------------------------------------------

def export_multi_panel_dxf(res: MultiPanelResult) -> str:
    """将多板混拼结果导出为标准 AutoCAD R12 ASCII DXF（单位 mm，分层清晰）。"""
    if not res.ok or not res.placements or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("混拼结果不可行，无法导出 DXF")

    pw, ph = res.panel_w, res.panel_h
    layers_spec = [
        ("OUTLINE", 7),        # 白色：整板外框
        ("SUB_BOARDS", 3),     # 绿色：子板轮廓
        ("VCUT_THROUGH", 1),   # 红色：可贯通 V-CUT 刀路
        ("VCUT_BLOCKED", 30),  # 橙色：受阻不可贯通切线
        ("TOOLING", 4),        # 青色：Ø2.0mm 定位孔
        ("FIDUCIAL", 2),       # 黄色：Ø1.0mm L 形 Mark 点
        ("LABELS", 8),         # 灰色：子板编号标注
    ]
    lines = _dxf_header_and_layers(layers_spec)
    lines.extend(_dxf_rect("OUTLINE", 0.0, 0.0, pw, ph))

    for p in res.placements:
        lines.extend(_dxf_rect("SUB_BOARDS", p.x, p.y, p.w, p.h))
        rot_s = " R90" if p.rotated else ""
        lbl = f"{p.name}#{p.instance}{rot_s} {p.w:.0f}x{p.h:.0f}"
        th = max(1.2, min(2.5, min(p.w, p.h) * 0.14))
        lines.extend(_dxf_text("LABELS", p.x + 1.5, p.y + p.h * 0.5, th, lbl))

    if str(res.recommended_cut).lower() == "vcut":
        for c in res.cuts:
            lname = "VCUT_THROUGH" if c.through_panel else "VCUT_BLOCKED"
            if c.orientation == "v":
                lines.extend(_dxf_line(lname, c.position, 0.0, c.position, ph))
            else:
                lines.extend(_dxf_line(lname, 0.0, c.position, pw, c.position))

    holes, fids = _tooling_and_fiducials(pw, ph, res.rail)
    for hx, hy in holes:
        lines.extend(_dxf_circle("TOOLING", hx, hy, 1.0))
    for fx, fy in fids:
        lines.extend(_dxf_circle("FIDUCIAL", fx, fy, 0.5))

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    return "\n".join(lines) + "\n"


def write_multi_panel_dxf(res: MultiPanelResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_multi_panel_dxf(res), encoding="utf-8", newline="\n")
    return p


def export_multi_panel_gerber_gko(res: MultiPanelResult) -> str:
    """将多板混拼结果导出为标准 RS-274X Gerber 边框/机械层（.GKO，单位 mm）。"""
    if not res.ok or not res.placements or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("混拼结果不可行，无法导出 Gerber .GKO")

    pw, ph = res.panel_w, res.panel_h
    lines = _gerber_preamble("Multi-Panel Mechanical Outline", pw, ph, res.rail, res.recommended_cut)
    lines.extend(_g_rect(0.0, 0.0, pw, ph))

    lines.append("G04 Sub-Board Outlines*")
    for p in res.placements:
        lines.extend(_g_rect(p.x, p.y, p.w, p.h))

    if res.cuts and str(res.recommended_cut).lower() == "vcut":
        through_cuts = [c for c in res.cuts if c.through_panel]
        if through_cuts:
            lines.append("D11*")
            lines.append("G04 Internal Cut Lines*")
            for c in through_cuts:
                if c.orientation == "v":
                    lines.extend(_g_line(c.position, 0.0, c.position, ph))
                else:
                    lines.extend(_g_line(0.0, c.position, pw, c.position))

    _gerber_append_tooling(lines, pw, ph, res.rail)
    lines.append("M02*")
    return "\n".join(lines) + "\n"


def write_multi_panel_gerber_gko(res: MultiPanelResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_multi_panel_gerber_gko(res), encoding="utf-8", newline="\n")
    return p


# ---------------------------------------------------------------------------
# 2. 单板精确拼板 DXF / Gerber
# ---------------------------------------------------------------------------

def _single_cut_lines(slots: list[tuple[int, float, float, float, float, bool]], pw: float, ph: float) -> tuple[list[float], list[float]]:
    xs = sorted({round(x, 3) for _, x, _, _, _, _ in slots} | {round(x + w, 3) for _, x, _, w, _, _ in slots})
    ys = sorted({round(y, 3) for _, _, y, _, _, _ in slots} | {round(y + h, 3) for _, _, y, _, h, _ in slots})
    return [x for x in xs if 0.05 < x < pw - 0.05], [y for y in ys if 0.05 < y < ph - 0.05]


def _expand_single_slots(res: PackingResult, spec: PanelSpec) -> list[tuple[int, float, float, float, float, bool]]:
    slots: list[tuple[int, float, float, float, float, bool]] = []
    idx = 0
    y = spec.rail
    for row in res.rows:
        x = spec.rail
        for _ in range(row.count):
            idx += 1
            slots.append((idx, x, y, row.board_w, row.board_h, row.rotated))
            x += row.board_w + spec.spacing
        y += row.board_h + spec.spacing
    return slots


def export_panel_dxf(res: PackingResult, spec: PanelSpec) -> str:
    """将单板拼板结果导出为标准 AutoCAD R12 ASCII DXF（单位 mm）。"""
    if not res.ok or not res.rows or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("单板拼板结果不可行，无法导出 DXF")

    pw, ph = res.panel_w, res.panel_h
    layers_spec = [
        ("OUTLINE", 7),
        ("SUB_BOARDS", 3),
        ("VCUT_LINES", 1),
        ("TOOLING", 4),
        ("FIDUCIAL", 2),
        ("LABELS", 8),
    ]
    lines = _dxf_header_and_layers(layers_spec)
    lines.extend(_dxf_rect("OUTLINE", 0.0, 0.0, pw, ph))

    for idx, x, y, w, h, rot in _expand_single_slots(res, spec):
        lines.extend(_dxf_rect("SUB_BOARDS", x, y, w, h))
        rot_s = " R90" if rot else ""
        th = max(1.2, min(2.5, min(w, h) * 0.14))
        lines.extend(_dxf_text("LABELS", x + 1.5, y + h * 0.5, th, f"U{idx}{rot_s} {w:.0f}x{h:.0f}"))

    slots = _expand_single_slots(res, spec)
    if spec.cut.value.lower() == "vcut":
        vx, hy = _single_cut_lines(slots, pw, ph)
        for x in vx:
            if not any(sx + 0.05 < x < sx + sw - 0.05 for _, sx, _, sw, _, _ in slots):
                lines.extend(_dxf_line("VCUT_LINES", x, 0.0, x, ph))
        for y in hy:
            if not any(sy + 0.05 < y < sy + sh - 0.05 for _, _, sy, _, sh, _ in slots):
                lines.extend(_dxf_line("VCUT_LINES", 0.0, y, pw, y))

    holes, fids = _tooling_and_fiducials(pw, ph, spec.rail)
    for hx, hy in holes:
        lines.extend(_dxf_circle("TOOLING", hx, hy, 1.0))
    for fx, fy in fids:
        lines.extend(_dxf_circle("FIDUCIAL", fx, fy, 0.5))

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    return "\n".join(lines) + "\n"


def write_panel_dxf(res: PackingResult, spec: PanelSpec, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_panel_dxf(res, spec), encoding="utf-8", newline="\n")
    return p


def export_panel_gerber_gko(res: PackingResult, spec: PanelSpec) -> str:
    """将单板拼板结果导出为标准 RS-274X Gerber .GKO 机械边框层（单位 mm）。"""
    if not res.ok or not res.rows or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("单板拼板结果不可行，无法导出 Gerber .GKO")

    pw, ph = res.panel_w, res.panel_h
    lines = _gerber_preamble("Single-Board Panel Mechanical Outline", pw, ph, spec.rail, spec.cut.value)
    lines.extend(_g_rect(0.0, 0.0, pw, ph))

    lines.append("G04 Unit Board Outlines*")
    for _, x, y, w, h, _ in _expand_single_slots(res, spec):
        lines.extend(_g_rect(x, y, w, h))

    slots = _expand_single_slots(res, spec)
    if spec.cut.value.lower() == "vcut":
        vx, hy = _single_cut_lines(slots, pw, ph)
        vx = [x for x in vx if not any(sx + 0.05 < x < sx + sw - 0.05 for _, sx, _, sw, _, _ in slots)]
        hy = [y for y in hy if not any(sy + 0.05 < y < sy + sh - 0.05 for _, _, sy, _, sh, _ in slots)]
        if vx or hy:
            lines.append("D11*")
            lines.append("G04 V-CUT Reference Lines*")
            for x in vx:
                lines.extend(_g_line(x, 0.0, x, ph))
            for y in hy:
                lines.extend(_g_line(0.0, y, pw, y))

    _gerber_append_tooling(lines, pw, ph, spec.rail)
    lines.append("M02*")
    return "\n".join(lines) + "\n"


def write_panel_gerber_gko(res: PackingResult, spec: PanelSpec, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_panel_gerber_gko(res, spec), encoding="utf-8", newline="\n")
    return p


# ---------------------------------------------------------------------------
# 3. 双面 SMT 阴阳拼 DXF / Gerber（含 TOP_BOARDS / BOTTOM_BOARDS 分层）
# ---------------------------------------------------------------------------

def _yinyang_cut_lines(res: YinYangResult) -> tuple[list[float], list[float]]:
    xs = sorted({round(s.x, 3) for s in res.slots} | {round(s.x + s.w, 3) for s in res.slots})
    ys = sorted({round(s.y, 3) for s in res.slots} | {round(s.y + s.h, 3) for s in res.slots})
    vx = [x for x in xs if 0.05 < x < res.panel_w - 0.05]
    hy = [y for y in ys if 0.05 < y < res.panel_h - 0.05]
    return vx, hy


def export_yinyang_dxf(res: YinYangResult) -> str:
    """将双面 SMT 阴阳拼导出为 R12 ASCII DXF（TOP_BOARDS 与 BOTTOM_BOARDS 独立分层）。"""
    if not res.ok or not res.slots or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("阴阳拼结果不可行，无法导出 DXF")

    pw, ph = res.panel_w, res.panel_h
    layers_spec = [
        ("OUTLINE", 7),
        ("TOP_BOARDS", 3),      # 绿色：正面 TOP
        ("BOTTOM_BOARDS", 6),   # 洋红：反面 BOTTOM（180°镜像）
        ("VCUT_LINES", 1),
        ("TOOLING", 4),
        ("FIDUCIAL", 2),
        ("LABELS", 8),
    ]
    lines = _dxf_header_and_layers(layers_spec)
    lines.extend(_dxf_rect("OUTLINE", 0.0, 0.0, pw, ph))

    for s in res.slots:
        lname = "TOP_BOARDS" if s.side == "TOP" else "BOTTOM_BOARDS"
        lines.extend(_dxf_rect(lname, s.x, s.y, s.w, s.h))
        th = max(1.2, min(2.5, min(s.w, s.h) * 0.14))
        lines.extend(_dxf_text("LABELS", s.x + 1.5, s.y + s.h * 0.5, th, f"#{s.index} {s.side} {s.w:.0f}x{s.h:.0f}"))

    if str(res.cut).lower() == "vcut":
        vx, hy = _yinyang_cut_lines(res)
        for x in vx:
            lines.extend(_dxf_line("VCUT_LINES", x, 0.0, x, ph))
        for y in hy:
            lines.extend(_dxf_line("VCUT_LINES", 0.0, y, pw, y))

    holes, fids = _tooling_and_fiducials(pw, ph, res.rail)
    for hx, hy_pos in holes:
        lines.extend(_dxf_circle("TOOLING", hx, hy_pos, 1.0))
    for fx, fy in fids:
        lines.extend(_dxf_circle("FIDUCIAL", fx, fy, 0.5))

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    return "\n".join(lines) + "\n"


def write_yinyang_dxf(res: YinYangResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_yinyang_dxf(res), encoding="utf-8", newline="\n")
    return p


def export_yinyang_gerber_gko(res: YinYangResult) -> str:
    """将双面 SMT 阴阳拼导出为标准 RS-274X Gerber .GKO 机械边框层（单位 mm）。"""
    if not res.ok or not res.slots or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("阴阳拼结果不可行，无法导出 Gerber .GKO")

    pw, ph = res.panel_w, res.panel_h
    lines = _gerber_preamble("Yin-Yang Double-Sided SMT Panel Outline", pw, ph, res.rail, res.cut)
    lines.append(f"G04 Yin-Yang Pairs: {res.pairs} ({res.total_units} units, axis={res.symmetry_axis})*")
    lines.extend(_g_rect(0.0, 0.0, pw, ph))

    for s in res.slots:
        lines.append(f"G04 Unit #{s.index} {s.side} ({s.w:.1f}x{s.h:.1f} mm)*")
        lines.extend(_g_rect(s.x, s.y, s.w, s.h))

    if str(res.cut).lower() == "vcut":
        vx, hy = _yinyang_cut_lines(res)
        if vx or hy:
            lines.append("D11*")
            lines.append("G04 Internal Cut Lines*")
            for x in vx:
                lines.extend(_g_line(x, 0.0, x, ph))
            for y in hy:
                lines.extend(_g_line(0.0, y, pw, y))

    _gerber_append_tooling(lines, pw, ph, res.rail)
    lines.append("M02*")
    return "\n".join(lines) + "\n"


def write_yinyang_gerber_gko(res: YinYangResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_yinyang_gerber_gko(res), encoding="utf-8", newline="\n")
    return p


# ---------------------------------------------------------------------------
# 4. 一键板厂下单工艺包 ZIP（DXF + Gerber .GKO + 交互 HTML + 中英文工艺说明单）
# ---------------------------------------------------------------------------

def render_fab_readme(
    *,
    mode: str,
    panel_w: float,
    panel_h: float,
    rail: float,
    cut: str,
    thickness_mm: float,
    layers: int,
    unit_count: int,
    utilization: float,
    within_100x100: bool,
    warnings: list[str] | None = None,
    extra_notes: list[str] | None = None,
) -> str:
    """生成中英文双语嘉立创下单工艺说明单（FAB_README.txt）。"""
    warns = warnings or []
    extras = extra_notes or []
    lines = [
        "======================================================================",
        "  dfm-guard · 嘉立创拼板工艺参考 / JLCPCB Panel Planning Notes",
        "======================================================================",
        "仅供机械规划和复核。缺少完整铜层、阻焊、丝印等生产文件，不可直接下单。",
        "Planning only. Production Gerbers and manufacturer review are required.",
        "",
        f"拼板模式 / Panel Mode      : {mode}",
        f"整板外框 / Outer Size      : {panel_w:.2f} x {panel_h:.2f} mm",
        f"板材层数 / Layer Count     : {layers}L (FR-4)",
        f"成品板厚 / Thickness       : {thickness_mm:g} mm",
        f"工艺边宽 / Edge Rail       : {rail:.2f} mm (含 4x Ø2.0mm NPTH 定位孔 + 3x Ø1.0mm L形防反 Mark 点)",
        f"分板工艺 / Separation      : {cut.upper()}",
        f"子板数量 / Total Units     : {unit_count} pcs",
        f"材料利用率 / Utilization   : {utilization * 100:.1f}%",
        f"100x100 特价档 / Special   : {'YES (命中 ≤100×100mm 特价框)' if within_100x100 else 'NO (>100×100mm)'}",
        "表面处理建议 / Finish      : 无铅喷锡 (Lead-Free HASL) 或 沉金 (ENIG, 细间距 BGA/QFN 推荐)",
        "",
        "包含文件 / Included Files:",
        "  - panel.dxf       : AutoCAD R12 ASCII 分层工程图（单位 mm）",
        "  - panel.gko       : RS-274X Gerber 机械边框/V-CUT/定位孔参考层（单位 mm）",
        "  - panel.drl       : Excellon 2 公制钻孔文件（Ø2.0mm 定位孔 + STAMP 模式 Ø0.60mm 邮票孔（中心距 0.95mm））",
        "  - panel.html      : 离线交互式 SVG 工艺核对工作台（浏览器直接打开）",
        "  - manifest.json   : 结构化工艺参数与文件摘要",
        "  - FAB_README.txt  : 本工艺说明单",
    ]
    if extras:
        lines.append("")
        lines.append("附加说明 / Additional Notes:")
        for e in extras:
            lines.append(f"  - {e}")
    if warns:
        lines.append("")
        lines.append("工艺提醒与风险项 / Process Warnings:")
        for w in warns:
            lines.append(f"  [!] {w}")
    lines.append("")
    return "\n".join(lines)


def _write_fab_zip(
    zip_path: str | Path,
    *,
    dxf_text: str,
    gerber_text: str,
    drill_text: str,
    html_text: str,
    readme_text: str,
    manifest: dict[str, Any],
) -> Path:
    zp = Path(zip_path)
    zp.parent.mkdir(parents=True, exist_ok=True)
    payloads = {
        "panel.dxf": dxf_text.encode("utf-8"),
        "panel.gko": gerber_text.encode("utf-8"),
        "panel.drl": drill_text.encode("utf-8"),
        "panel.html": html_text.encode("utf-8"),
        "FAB_README.txt": readme_text.encode("utf-8"),
    }
    enriched = dict(manifest)
    enriched.setdefault("pack_type", "craft_reference_pack")
    enriched.setdefault("contains_copper_gerber", False)
    enriched.setdefault(
        "production_notice",
        "工艺参考包（含机械边框 GKO、DXF、钻孔 DRL 与工艺说明，不含铜层/阻焊/丝印 Gerber；实际投板请配合源工程导出全层生产 Gerber）",
    )
    enriched["sha256"] = {
        name: hashlib.sha256(raw).hexdigest() for name, raw in payloads.items()
    }
    with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, raw in payloads.items():
            zf.writestr(name, raw)
        zf.writestr("manifest.json", json.dumps(enriched, ensure_ascii=False, indent=2).encode("utf-8"))
    return zp


def _review_notes(check: PanelDfmCheck | None) -> list[str]:
    if not check or not check.guide:
        return ["未附 18 项复核结果，请另行检查工艺与板边。"]
    notes = [guide_summary(check.guide)]
    if not check.geometry_checked:
        notes.append("没有源板几何数据，未检查板边图元。")
    notes.extend(f"{item['id']} {item['title']} · {item['detail']}"
                 for item in check.guide["items"] if item["status"] not in ("pass", "na"))
    notes.extend(check.size_issues)
    if check.conflicts:
        notes.append(f"板边共 {len(check.conflicts)} 项冲突，详见 panel.html 和 manifest.json。")
    return notes


def export_single_fab_package_zip(
    res: PackingResult,
    spec: PanelSpec,
    board_w: float,
    board_h: float,
    zip_path: str | Path,
    *,
    thickness_mm: float = 1.6,
    layers: int = 2,
    warnings: list[str] | None = None,
    html_text: str | None = None,
    dfm_check: PanelDfmCheck | None = None,
) -> Path:
    """打包单板机械规划文件，并保留生成时的复核结果。"""
    from .reporter import render_panel_html

    dxf_s = export_panel_dxf(res, spec)
    gko_s = export_panel_gerber_gko(res, spec)
    drl_s = export_panel_drill_drl(res, spec)
    html_s = html_text if html_text is not None else render_panel_html(
        board_w, board_h, res, spec, dfm_check=dfm_check,
    )
    within_100 = res.panel_w <= 100.0 + 1e-6 and res.panel_h <= 100.0 + 1e-6
    readme_s = render_fab_readme(
        mode=f"Single-Board Panel ({board_w:.1f}x{board_h:.1f} mm)",
        panel_w=res.panel_w,
        panel_h=res.panel_h,
        rail=spec.rail,
        cut=spec.cut.value,
        thickness_mm=thickness_mm,
        layers=layers,
        unit_count=res.total,
        utilization=res.utilization,
        within_100x100=within_100,
        warnings=warnings,
        extra_notes=_review_notes(dfm_check),
    )
    manifest = {
        "mode": "single",
        "board": {"w": board_w, "h": board_h},
        "panel_w": res.panel_w,
        "panel_h": res.panel_h,
        "rail": spec.rail,
        "spacing": spec.spacing,
        "cut": spec.cut.value,
        "thickness_mm": thickness_mm,
        "layers": layers,
        "total_units": res.total,
        "dfm_check": dfm_check.to_dict() if dfm_check else None,
        "utilization": round(res.utilization, 4),
        "within_100x100": within_100,
        "warnings": list(warnings or []),
    }
    return _write_fab_zip(
        zip_path, dxf_text=dxf_s, gerber_text=gko_s, drill_text=drl_s,
        html_text=html_s, readme_text=readme_s, manifest=manifest,
    )


def export_yinyang_fab_package_zip(
    res: YinYangResult,
    zip_path: str | Path,
    *,
    thickness_mm: float = 1.6,
    layers: int = 2,
) -> Path:
    """打包双面 SMT 阴阳拼机械规划文件。"""
    dxf_s = export_yinyang_dxf(res)
    gko_s = export_yinyang_gerber_gko(res)
    drl_s = export_yinyang_drill_drl(res)
    html_s = render_yin_yang_html(res)
    sv = res.smt_savings
    extras = [
        f"双面阴阳拼配对 / Yin-Yang Pairs: {res.pairs} 对 ({res.total_units} 片, TOP/BOTTOM 严格 1:1 镜像)",
        f"对称翻转轴 / Symmetry Axis: {res.symmetry_axis}",
        *_review_notes(res.dfm_check),
        "请按 manifest.json 中的 mate 和 transform 复核每对翻面、内层映射、定位与器件干涉。",
        f"共用钢网假设 / Potential tooling difference: 少 {sv.get('stencils_saved', 1)} 张钢网 + 1 次换线 (约 ¥{sv.get('saving_cny', 0):.0f})",
    ]
    readme_s = render_fab_readme(
        mode="Yin-Yang Double-Sided SMT Panel (双面阴阳拼)",
        panel_w=res.panel_w,
        panel_h=res.panel_h,
        rail=res.rail,
        cut=res.cut,
        thickness_mm=thickness_mm,
        layers=layers,
        unit_count=res.total_units,
        utilization=res.utilization,
        within_100x100=res.within_100x100,
        warnings=res.warnings,
        extra_notes=extras,
    )
    manifest = {
        "mode": "yinyang",
        "thickness_mm": thickness_mm,
        "layers": layers,
        "result": res.to_dict(),
    }
    return _write_fab_zip(
        zip_path, dxf_text=dxf_s, gerber_text=gko_s, drill_text=drl_s,
        html_text=html_s, readme_text=readme_s, manifest=manifest,
    )


def export_multi_fab_package_zip(
    res: MultiPanelResult,
    zip_path: str | Path,
    *,
    thickness_mm: float = 1.6,
    layers: int = 2,
) -> Path:
    """打包多板混拼机械规划文件。"""
    dxf_s = export_multi_panel_dxf(res)
    gko_s = export_multi_panel_gerber_gko(res)
    drl_s = export_multi_panel_drill_drl(res)
    html_s = render_multi_panel_html(res)
    extras = [
        f"全板贯通 V-CUT 可行性 / Through V-CUT: {'YES' if res.full_vcut_feasible else 'NO (建议邮票孔/铣槽)'}",
        f"子板组成 / Boards: {', '.join(f'{p.name}#{p.instance}({p.w:.0f}x{p.h:.0f})' for p in res.placements)}",
    ]
    readme_s = render_fab_readme(
        mode="Multi-Board Mix-Panel (多板混拼 Guillotine)",
        panel_w=res.panel_w,
        panel_h=res.panel_h,
        rail=res.rail,
        cut=res.recommended_cut,
        thickness_mm=thickness_mm,
        layers=layers,
        unit_count=len(res.placements),
        utilization=res.utilization,
        within_100x100=res.within_100x100,
        warnings=res.warnings,
        extra_notes=extras,
    )
    manifest = {
        "mode": "multi",
        "thickness_mm": thickness_mm,
        "layers": layers,
        "result": res.to_dict(),
    }
    return _write_fab_zip(
        zip_path, dxf_text=dxf_s, gerber_text=gko_s, drill_text=drl_s,
        html_text=html_s, readme_text=readme_s, manifest=manifest,
    )
