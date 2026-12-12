"""零依赖 CAD/CAM 拼板工程图导出器（AutoCAD R12 ASCII DXF + RS-274X Gerber .GKO）。

输出坐标原点统一为拼板左下角 (0, 0)，单位毫米（mm），可直接导入：
  - AutoCAD / LibreCAD / KiCad / 嘉立创 EDA 专业版（DXF 分层图元）
  - Gerbv / CAM350 / 嘉立创下单助手（RS-274X Gerber 边框与工艺参考层）
"""

from __future__ import annotations

from pathlib import Path

from .multi_panel import MultiPanelResult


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
    # L 形三点防反（左下、左上、右下），距边沿偏移避免压轨道
    m_off = min(rail * 1.2, pw * 0.25)
    fids = [
        (m_off, off),
        (m_off, ph - off),
        (pw - m_off, off),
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

    # 1. 整板外框
    lines.extend(_dxf_rect("OUTLINE", 0.0, 0.0, pw, ph))

    # 2. 子板矩形 + 中心编号
    for p in res.placements:
        lines.extend(_dxf_rect("SUB_BOARDS", p.x, p.y, p.w, p.h))
        rot_s = " R90" if p.rotated else ""
        lbl = f"{p.name}#{p.instance}{rot_s} {p.w:.0f}x{p.h:.0f}"
        th = max(1.2, min(2.5, min(p.w, p.h) * 0.14))
        lines.extend(_dxf_text("LABELS", p.x + 1.5, p.y + p.h * 0.5, th, lbl))

    # 3. 内部切线（区分贯通 vs 受阻）
    for c in res.cuts:
        lname = "VCUT_THROUGH" if c.through_panel else "VCUT_BLOCKED"
        if c.orientation == "v":
            lines.extend(_dxf_line(lname, c.position, 0.0, c.position, ph))
        else:
            lines.extend(_dxf_line(lname, 0.0, c.position, pw, c.position))

    # 4. 工艺边定位孔（Ø2.0mm）与 L 形 Mark 点（Ø1.0mm）
    holes, fids = _tooling_and_fiducials(pw, ph, res.rail)
    for hx, hy in holes:
        lines.extend(_dxf_circle("TOOLING", hx, hy, 1.0))
    for fx, fy in fids:
        lines.extend(_dxf_circle("FIDUCIAL", fx, fy, 0.5))

    lines.extend([
        "0", "ENDSEC",
        "0", "EOF",
    ])
    return "\n".join(lines) + "\n"


def write_multi_panel_dxf(res: MultiPanelResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_multi_panel_dxf(res), encoding="utf-8", newline="\n")
    return p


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


def export_multi_panel_gerber_gko(res: MultiPanelResult) -> str:
    """将多板混拼结果导出为标准 RS-274X Gerber 边框/机械层（.GKO，单位 mm）。"""
    if not res.ok or not res.placements or res.panel_w <= 0 or res.panel_h <= 0:
        raise ValueError("混拼结果不可行，无法导出 Gerber .GKO")

    pw, ph = res.panel_w, res.panel_h
    lines: list[str] = [
        "G04 dfm-guard Multi-Panel Mechanical Outline (RS-274X)*",
        f"G04 Panel: {pw:.2f} x {ph:.2f} mm, rail={res.rail:.2f} mm, cut={res.recommended_cut.upper()}*",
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
    lines.extend(_g_rect(0.0, 0.0, pw, ph))

    lines.append("G04 Sub-Board Outlines*")
    for p in res.placements:
        lines.extend(_g_rect(p.x, p.y, p.w, p.h))

    if res.cuts:
        lines.append("D11*")
        lines.append("G04 Internal Cut Lines*")
        for c in res.cuts:
            if c.orientation == "v":
                lines.extend(_g_line(c.position, 0.0, c.position, ph))
            else:
                lines.extend(_g_line(0.0, c.position, pw, c.position))

    holes, fids = _tooling_and_fiducials(pw, ph, res.rail)
    if holes:
        lines.append("D12*")
        lines.append("G04 Tooling Holes 2.0mm*")
        for hx, hy in holes:
            lines.append(f"X{_g_coord(hx)}Y{_g_coord(hy)}D03*")
    if fids:
        lines.append("D13*")
        lines.append("G04 L-Shape Fiducials 1.0mm*")
        for fx, fy in fids:
            lines.append(f"X{_g_coord(fx)}Y{_g_coord(fy)}D03*")

    lines.append("M02*")
    return "\n".join(lines) + "\n"


def write_multi_panel_gerber_gko(res: MultiPanelResult, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(export_multi_panel_gerber_gko(res), encoding="utf-8", newline="\n")
    return p
