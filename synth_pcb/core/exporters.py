"""多格式导出器：RS-274X Gerber + Excellon、Native IR、dfm-guard JSON、立创 .epcb2/.eprj3、SVG 核验图与真值。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List
import zipfile

from shapely.geometry import Point, Polygon

from core.ir import BoardIR

MM_TO_MIL = 1.0 / 0.0254
MM_TO_EASYEDA_PX = 1.0 / 0.254  # 1 px = 10 mil = 0.254 mm


def _fmt_coord(val_mm: float) -> str:
    """RS-274X FSLAX44Y44 格式（单位 mm，4 位小数乘 10000）。"""
    return str(int(round(val_mm * 10000)))


def _poly_to_gerber_region(poly: Polygon) -> List[str]:
    """将带可选内孔的 Shapely 多边形转为 RS-274X G36/G37 区域填充指令。"""
    lines = ["%LPD*%", "G36*"]
    coords = list(poly.exterior.coords)
    lines.append(f"X{_fmt_coord(coords[0][0])}Y{_fmt_coord(coords[0][1])}D02*")
    for x, y in coords[1:]:
        lines.append(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}D01*")
    lines.append("G37*")

    for interior in poly.interiors:
        ic = list(interior.coords)
        lines.extend(["%LPC*%", "G36*"])
        lines.append(f"X{_fmt_coord(ic[0][0])}Y{_fmt_coord(ic[0][1])}D02*")
        for x, y in ic[1:]:
            lines.append(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}D01*")
        lines.extend(["G37*", "%LPD*%"])
    return lines


def export_gerber_and_drill(board: BoardIR, out_dir: Path) -> None:
    """导出标准 Gerber（顶/底层铜、阻焊、钢网、板框）及 Excellon 钻孔文件。"""
    gdir = out_dir / "gerber"
    gdir.mkdir(parents=True, exist_ok=True)
    header = ["%FSLAX44Y44*%", "%MOMM*%", "%ADD10C,0.0500*%", "D10*"]

    # 1) 铜层（GTL / GBL）
    for layer, ext in [("TOP", "GTL"), ("BOTTOM", "GBL")]:
        lines = list(header)
        for pour in board.pours:
            if pour.layer == layer:
                lines.extend(_poly_to_gerber_region(pour.poly))
        for pad in board.pads:
            if pad.layer in (layer, "MULTI"):
                lines.extend(_poly_to_gerber_region(pad.poly))
        for tr in board.tracks:
            if tr.layer == layer and len(tr.points) >= 2:
                from shapely.geometry import LineString
                tpoly = LineString(tr.points).buffer(tr.width_mm / 2.0, resolution=16)
                lines.extend(_poly_to_gerber_region(tpoly))
        for via in board.vias:
            vpoly = Point(*via.center).buffer(via.pad_mm / 2.0, resolution=32)
            lines.extend(_poly_to_gerber_region(vpoly))
        lines.append("M02*")
        (gdir / f"{board.case_id}.{ext}").write_text("\n".join(lines), encoding="utf-8")

    # 2) 阻焊开窗层（GTS / GBS）与钢网层（GTP / GBP）
    for layer, m_ext, p_ext in [("TOP", "GTS", "GTP"), ("BOTTOM", "GBS", "GBP")]:
        m_lines, p_lines = list(header), list(header)
        for pad in board.pads:
            if pad.layer in (layer, "MULTI"):
                if pad.mask_poly is not None:
                    m_lines.extend(_poly_to_gerber_region(pad.mask_poly))
                for ppoly in pad.paste_polys:
                    p_lines.extend(_poly_to_gerber_region(ppoly))
        m_lines.append("M02*")
        p_lines.append("M02*")
        (gdir / f"{board.case_id}.{m_ext}").write_text("\n".join(m_lines), encoding="utf-8")
        (gdir / f"{board.case_id}.{p_ext}").write_text("\n".join(p_lines), encoding="utf-8")

    # 3) 外框层（GKO）
    ko_lines = list(header)
    outline_pts = list(board.outline.exterior.coords)
    ko_lines.append(f"X{_fmt_coord(outline_pts[0][0])}Y{_fmt_coord(outline_pts[0][1])}D02*")
    for x, y in outline_pts[1:]:
        ko_lines.append(f"X{_fmt_coord(x)}Y{_fmt_coord(y)}D01*")
    ko_lines.append("M02*")
    (gdir / f"{board.case_id}.GKO").write_text("\n".join(ko_lines), encoding="utf-8")

    # 4) Excellon 钻孔文件（PTH.DRL & NPTH.DRL）
    for plated_flag, suffix in [(True, "PTH"), (False, "NPTH")]:
        tools: Dict[float, str] = {}
        hits: Dict[str, List[tuple]] = {}
        all_drills = (
            [(v.drill_mm, v.center) for v in board.vias] if plated_flag else []
        ) + [
            (p.drill_mm, p.center) for p in board.pads if p.drill_mm > 0 and p.is_plated == plated_flag
        ]
        if not all_drills:
            continue
        for d_mm, xy in all_drills:
            d_key = round(d_mm, 3)
            if d_key not in tools:
                tcode = f"T{len(tools) + 1:02d}"
                tools[d_key] = tcode
                hits[tcode] = []
            hits[tools[d_key]].append(xy)

        drl = ["M48", "METRIC,TZ"]
        for d_key, tcode in tools.items():
            drl.append(f"{tcode}C{d_key:.3f}")
        drl.append("%")
        for tcode, coords in hits.items():
            drl.append(tcode)
            for x, y in coords:
                drl.append(f"X{x:.4f}Y{y:.4f}")
        drl.append("M30")
        (gdir / f"{board.case_id}_{suffix}.DRL").write_text("\n".join(drl), encoding="utf-8")


def export_native_ir_json(board: BoardIR, out_dir: Path) -> None:
    """导出带完整网络与封装元数据的标准原生 JSON。"""
    payload = {
        "case_id": board.case_id,
        "profile": board.profile,
        "layers": board.layers,
        "outline": list(board.outline.exterior.coords),
        "pads": [
            {
                "id": p.id, "layer": p.layer, "net_id": p.net_id,
                "center": list(p.center), "w_mm": p.w_mm, "h_mm": p.h_mm,
                "shape": p.shape, "angle_deg": p.angle_deg,
                "drill_mm": p.drill_mm, "is_plated": p.is_plated,
                "component_ref": p.component_ref,
                "polygon": list(p.poly.exterior.coords),
                "mask_polygon": list(p.mask_poly.exterior.coords) if p.mask_poly else None,
                "paste_polygons": [list(pp.exterior.coords) for pp in p.paste_polys],
            }
            for p in board.pads
        ],
        "vias": [
            {"id": v.id, "net_id": v.net_id, "center": list(v.center),
             "drill_mm": v.drill_mm, "pad_mm": v.pad_mm}
            for v in board.vias
        ],
        "tracks": [
            {"id": t.id, "layer": t.layer, "net_id": t.net_id,
             "points": [list(pt) for pt in t.points], "width_mm": t.width_mm}
            for t in board.tracks
        ],
        "pours": [
            {
                "id": pr.id, "layer": pr.layer, "net_id": pr.net_id,
                "exterior": list(pr.poly.exterior.coords),
                "interiors": [list(ring.coords) for ring in pr.poly.interiors],
            }
            for pr in board.pours
        ],
    }
    (out_dir / "board_native.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _norm_dfm_layer(layer: str) -> str:
    lu = layer.upper()
    if lu == "TOP":
        return "top"
    if lu == "BOTTOM":
        return "bottom"
    if lu == "MULTI":
        return "through"
    return layer.lower()


def export_dfm_guard_geometry(board: BoardIR, out_dir: Path) -> Path:
    """薄适配层：导出 dfm-guard --geometry 直接可消费的 extracted.json。"""
    layer_stack = ["L1", "L2", "L3", "L4"] if board.layers >= 4 else ["L1", "L2"]
    pads_out = []
    for p in board.pads:
        is_through = p.layer.upper() == "MULTI" or p.drill_mm > 0
        item = {
            "id": p.id,
            "net": p.net_id or "",
            "x": round(p.center[0], 6),
            "y": round(p.center[1], 6),
            "w": round(p.w_mm, 6),
            "h": round(p.h_mm, 6),
            "shape": p.shape,
            "rot": round(p.angle_deg, 4),
            "layer": _norm_dfm_layer(p.layer),
            "is_smd": not is_through,
            "paste": bool(p.has_paste),
            "plated": bool(p.is_plated),
            "component": p.component_ref or "",
        }
        if not p.has_paste:
            item["paste_ratio"] = 0.0
        if p.drill_mm > 0:
            item["hole_diameter"] = round(p.drill_mm, 4)
        if p.shape == "polygon":
            item["points"] = [[round(x, 6), round(y, 6)] for x, y in list(p.poly.exterior.coords)[:-1]]
        pads_out.append(item)

    vias_out = [
        {
            "id": v.id,
            "net": v.net_id or "",
            "x": round(v.center[0], 6),
            "y": round(v.center[1], 6),
            "drill": round(v.drill_mm, 4),
            "pad": round(v.pad_mm, 4),
        }
        for v in board.vias
    ]

    tracks_out = [
        {
            "id": t.id,
            "net": t.net_id or "",
            "width": round(t.width_mm, 4),
            "layer": _norm_dfm_layer(t.layer),
            "pts": [[round(x, 6), round(y, 6)] for x, y in t.points],
        }
        for t in board.tracks
    ]

    zones_out = [
        {
            "id": pr.id,
            "net": pr.net_id or "",
            "layer": _norm_dfm_layer(pr.layer),
            "pts": [[round(x, 6), round(y, 6)] for x, y in list(pr.poly.exterior.coords)[:-1]],
            "holes": [
                [[round(x, 6), round(y, 6)] for x, y in list(ring.coords)[:-1]]
                for ring in pr.poly.interiors
            ],
        }
        for pr in board.pours
    ]

    payload = {
        "board": {
            "width": board.width_mm,
            "height": board.height_mm,
            "layer_stack": layer_stack,
            **({"is_panel": True} if board.is_panel else {}),
            **({"vcut_enabled": True} if board.vcut_enabled else {}),
            **({"vcut_lines": board.vcut_lines} if board.vcut_lines else {}),
        },
        "pads": pads_out,
        "vias": vias_out,
        "tracks": tracks_out,
        "silks": [],
        "zones": zones_out,
    }
    out_path = out_dir / "extracted.json"
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path


def _coords_to_epcb2_path(coords: List[tuple], scale: float) -> list:
    pts = list(coords)
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    out: list = [round(pts[0][0] * scale, 4), round(pts[0][1] * scale, 4)]
    for x, y in pts[1:]:
        out.extend(["L", round(x * scale, 4), round(y * scale, 4)])
    return out


def export_lceda_epcb2(board: BoardIR, out_dir: Path) -> Path:
    """薄适配层：将 BoardIR 导出为立创 EDA Pro 离线可解析的 .epcb2 与 .eprj3 工程包。"""
    lines: List[str] = []

    def _emit(head: dict, body: dict) -> None:
        lines.append(f"{json.dumps(head, separators=(',', ':'))}||{json.dumps(body, separators=(',', ':'))}|")

    # 1) LAYER 定义表
    _emit({"type": "LAYER", "id": "L1"}, {"layerId": 1, "layerType": "TOP", "use": True})
    _emit({"type": "LAYER", "id": "L2"}, {"layerId": 2, "layerType": "BOTTOM", "use": True})
    if board.layers >= 4:
        _emit({"type": "LAYER", "id": "L15"}, {"layerId": 15, "layerType": "INNER", "use": True})
        _emit({"type": "LAYER", "id": "L16"}, {"layerId": 16, "layerType": "INNER", "use": True})
    if board.layers >= 6:
        _emit({"type": "LAYER", "id": "L17"}, {"layerId": 17, "layerType": "INNER", "use": True})
        _emit({"type": "LAYER", "id": "L18"}, {"layerId": 18, "layerType": "INNER", "use": True})
    _emit({"type": "LAYER", "id": "L11"}, {"layerId": 11, "layerType": "OUTLINE", "use": True})
    _emit({"type": "LAYER", "id": "L12"}, {"layerId": 12, "layerType": "MULTI", "use": True})

    # 2) 板框 OUTLINE (layer 11, mil)
    out_path = _coords_to_epcb2_path(list(board.outline.exterior.coords), MM_TO_MIL)
    _emit({"type": "POLY", "id": "OUTLINE_1"}, {"layerId": 11, "path": out_path})

    # 3) 焊盘 PAD (mil) — 严格对齐真实 .epcb2 独立焊盘字段（centerX/centerY/defaultPad）
    layer_id_map = {"TOP": 1, "BOTTOM": 2, "MULTI": 12, "INNER1": 15, "INNER2": 16, "INNER3": 17, "INNER4": 18, "IN1": 15, "IN2": 16, "IN3": 17, "IN4": 18}
    for p in board.pads:
        lid = layer_id_map.get(p.layer.upper(), 1)
        ptype = "ELLIPSE" if p.shape == "circle" else "RECT"
        body: dict = {
            "layerId": lid,
            "centerX": round(p.center[0] * MM_TO_MIL, 4),
            "centerY": round(p.center[1] * MM_TO_MIL, 4),
            "padAngle": round(p.angle_deg, 4),
            "netName": p.net_id or "",
            "plated": bool(p.is_plated),
            "defaultPad": {
                "padType": ptype,
                "width": round(p.w_mm * MM_TO_MIL, 4),
                "height": round(p.h_mm * MM_TO_MIL, 4),
            },
        }
        if not p.has_paste:
            body["topPasteExpansion"] = -round(max(p.w_mm, p.h_mm) * MM_TO_MIL, 2)
        if p.drill_mm > 0:
            body["hole"] = {"diameter": round(p.drill_mm * MM_TO_MIL, 4)}
            body["padType"] = "PTH" if p.is_plated else "NPTH"
        _emit({"type": "PAD", "id": p.id}, body)

    # 4) 过孔 VIA (mil) — 严格对齐 centerX/centerY/holeDiameter/viaDiameter
    for v in board.vias:
        _emit(
            {"type": "VIA", "id": v.id},
            {
                "centerX": round(v.center[0] * MM_TO_MIL, 4),
                "centerY": round(v.center[1] * MM_TO_MIL, 4),
                "holeDiameter": round(v.drill_mm * MM_TO_MIL, 4),
                "viaDiameter": round(v.pad_mm * MM_TO_MIL, 4),
                "netName": v.net_id or "",
            },
        )

    # 5) 走线 LINE (mil) — 严格对齐 width 字段
    for t in board.tracks:
        lid = layer_id_map.get(t.layer.upper(), 1)
        for i in range(len(t.points) - 1):
            x1, y1 = t.points[i]
            x2, y2 = t.points[i + 1]
            _emit(
                {"type": "LINE", "id": f"{t.id}_{i}"},
                {
                    "layerId": lid,
                    "startX": round(x1 * MM_TO_MIL, 4),
                    "startY": round(y1 * MM_TO_MIL, 4),
                    "endX": round(x2 * MM_TO_MIL, 4),
                    "endY": round(y2 * MM_TO_MIL, 4),
                    "width": round(t.width_mm * MM_TO_MIL, 4),
                    "netName": t.net_id or "",
                },
            )

    # 6) 铺铜 POUR + POURED（支持带内孔挖空，POURED 坐标单位为 EasyEDA pixel = 0.254mm）
    for pr in board.pours:
        lid = layer_id_map.get(pr.layer.upper(), 1)
        ext_mil = _coords_to_epcb2_path(list(pr.poly.exterior.coords), MM_TO_MIL)
        _emit(
            {"type": "POUR", "id": pr.id},
            {"layerId": lid, "netName": pr.net_id or "", "path": [ext_mil]},
        )
        batches = [_coords_to_epcb2_path(list(pr.poly.exterior.coords), MM_TO_EASYEDA_PX)]
        for ring in pr.poly.interiors:
            batches.append(_coords_to_epcb2_path(list(ring.coords), MM_TO_EASYEDA_PX))
        _emit(
            {"type": "POURED", "id": json.dumps(["POURED", pr.id])},
            {"pourFill": [{"path": batches}]},
        )

    epcb2_text = "\n".join(lines) + "\n"
    epcb2_path = out_dir / f"{board.case_id}.epcb2"
    epcb2_path.write_text(epcb2_text, encoding="utf-8")

    eprj3_path = out_dir / f"{board.case_id}.eprj3"
    with zipfile.ZipFile(eprj3_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"PCB/{board.case_id}.epcb2", epcb2_text)
    return eprj3_path


def export_preview_svg(board: BoardIR, out_dir: Path) -> Path:
    """导出轻量可视化核验图（黑线外框、红铜皮、绿阻焊、蓝虚线圆标注 GT 违例、橙框标注禁止误报区）。"""
    pad = 4.0
    w, h = board.width_mm, board.height_mm
    vb_x, vb_y = -pad, -pad
    vb_w, vb_h = w + 2 * pad, h + 2 * pad

    def _pts_str(coords) -> str:
        return " ".join(f"{x:.3f},{h - y:.3f}" for x, y in coords)

    def _poly_path_d(poly: Polygon) -> str:
        def _ring(coords):
            pts = list(coords)
            seg = f"M {pts[0][0]:.3f},{h - pts[0][1]:.3f} "
            seg += " ".join(f"L {x:.3f},{h - y:.3f}" for x, y in pts[1:]) + " Z"
            return seg
        parts = [_ring(poly.exterior.coords)]
        for hole in poly.interiors:
            parts.append(_ring(hole.coords))
        return " ".join(parts)

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{vb_x:.2f} {vb_y:.2f} {vb_w:.2f} {vb_h:.2f}" '
        f'width="1000" height="{int(1000 * vb_h / vb_w)}" style="background:#f8fafc">',
        f'<title>{board.case_id}</title>',
    ]

    # 1) 外框（黑线）
    svg.append(
        f'<polygon points="{_pts_str(board.outline.exterior.coords)}" '
        f'fill="#ffffff" stroke="#111827" stroke-width="0.35"/>'
    )

    # 2) 铺铜（半透明红，evenodd 保留挖空）
    for pr in board.pours:
        svg.append(
            f'<path d="{_poly_path_d(pr.poly)}" fill="#ef4444" fill-opacity="0.32" '
            f'fill-rule="evenodd" stroke="#b91c1c" stroke-width="0.12"/>'
        )

    # 3) 阻焊（半透明绿）
    for p in board.pads:
        if p.mask_poly is not None:
            svg.append(
                f'<path d="{_poly_path_d(p.mask_poly)}" fill="#22c55e" fill-opacity="0.22" '
                f'stroke="#15803d" stroke-width="0.06"/>'
            )

    # 4) 焊盘与走线（红色）
    for p in board.pads:
        svg.append(
            f'<path d="{_poly_path_d(p.poly)}" fill="#dc2626" fill-opacity="0.78" '
            f'stroke="#7f1d1d" stroke-width="0.06"/>'
        )
        if p.drill_mm > 0:
            svg.append(
                f'<circle cx="{p.center[0]:.3f}" cy="{h - p.center[1]:.3f}" r="{p.drill_mm / 2:.3f}" '
                f'fill="#ffffff" stroke="#111827" stroke-width="0.06"/>'
            )

    for tr in board.tracks:
        if len(tr.points) >= 2:
            svg.append(
                f'<polyline points="{_pts_str(tr.points)}" fill="none" stroke="#dc2626" '
                f'stroke-width="{tr.width_mm:.3f}" stroke-linecap="round" stroke-linejoin="round"/>'
            )

    for v in board.vias:
        svg.append(
            f'<circle cx="{v.center[0]:.3f}" cy="{h - v.center[1]:.3f}" r="{v.pad_mm / 2:.3f}" '
            f'fill="#dc2626" stroke="#7f1d1d" stroke-width="0.05"/>'
        )
        svg.append(
            f'<circle cx="{v.center[0]:.3f}" cy="{h - v.center[1]:.3f}" r="{v.drill_mm / 2:.3f}" '
            f'fill="#ffffff" stroke="#111827" stroke-width="0.04"/>'
        )

    # 5) 禁止误报区（橙色虚线框）
    for fb in board.gt.forbidden_false_positives:
        x0, y0, x1, y1 = fb["region_bbox_mm"]
        svg.append(
            f'<rect x="{x0:.3f}" y="{h - y1:.3f}" width="{x1 - x0:.3f}" height="{y1 - y0:.3f}" '
            f'fill="none" stroke="#f59e0b" stroke-width="0.18" stroke-dasharray="0.6,0.4"/>'
        )

    # 6) 真值违例坐标（蓝色虚线圆）
    for ev in board.gt.expected_violations:
        gx, gy = ev["location_mm"]
        r = max(float(ev.get("match_radius_mm", 0.6)), 0.8)
        svg.append(
            f'<circle cx="{gx:.3f}" cy="{h - gy:.3f}" r="{r:.3f}" '
            f'fill="none" stroke="#2563eb" stroke-width="0.22" stroke-dasharray="0.5,0.35"/>'
        )

    svg.append("</svg>")
    out_path = out_dir / "preview.svg"
    out_path.write_text("\n".join(svg), encoding="utf-8")
    return out_path


def export_ground_truth(board: BoardIR, out_dir: Path) -> None:
    gt_doc = {
        "case_id": board.case_id,
        "profile": board.profile,
        "inputs": {
            "native": "board_native.json",
            "dfm_guard_geometry": "extracted.json",
            "lceda_project": f"{board.case_id}.eprj3",
            "gerber_dir": "gerber/",
            "preview_svg": "preview.svg",
        },
        "expected_features": board.gt.expected_features,
        "expected_violations": board.gt.expected_violations,
        "forbidden_false_positives": board.gt.forbidden_false_positives,
    }
    (out_dir / "ground_truth.json").write_text(
        json.dumps(gt_doc, indent=2, ensure_ascii=False), encoding="utf-8"
    )
