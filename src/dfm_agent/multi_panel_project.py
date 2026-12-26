"""多板混拼实体工程合并器（copy-first 合并多块真实 .eprj3 -> 单个可打开的混拼 .eprj3）。

## 原理（基于实测 .epcb2 分段文档格式）

`.epcb2` 由若干 `DOCHEAD` 子文档顺序拼接组成：
  1. 前段为内嵌库文档（`SYMBOL` / `FOOTPRINT` / `DEVICE`），合并时按 `(docType, uuid)` 去重保留，
     确保合并后所有子板器件均能找到原始封装与器件定义；
  2. 末段为 `docType == "PCB"` 的主板文档，合并时对每块已落位子板执行：
     - 精确 2D 刚体坐标变换（归零 → 可选 90° 旋转 → 平移到 Guillotine 混拼落位坐标）
     - ID 与网络名命名空间隔离（防止不同子板 ID 冲突与电源网络误短接）
     - 在 `OUTLINE` 层写入整板混拼外框（含四周工艺边），并关闭原单板 `PANELIZE` 开关
     - 严格纯 LF (`\\n`) 写回，并可由官方 `lceda-pro format validate` 直接验收
"""

from __future__ import annotations

import copy
import json
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .epcb2 import _outline_from_path, _outline_layer_ids, parse_epcb2, to_geometry_dict
from .extractor import _epcb2_candidates, from_dict
from .multi_panel import BoardItem, MultiPanelResult, PlacedBoard, solve_multi_board
from .panel_project import _split_record
from .panelize import CutType, PanelSpec, check_panel_dfm, require_panel_rail

MIL_PER_MM = 1.0 / 0.0254


class MultiPanelGenError(RuntimeError):
    pass


@dataclass
class SourceBoardProject:
    """一块待混拼的真实 .eprj3 工程输入。"""

    name: str
    project_path: Path
    epcb2_path: Path
    width_mm: float
    height_mm: float
    qty: int = 1
    allow_rotate: bool = True


@dataclass
class MultiPanelGenResult:
    """多板混拼工程合并结果。"""

    project_path: Path
    epcb2_path: Path
    packing: MultiPanelResult
    merged_boards: int
    embedded_docs_count: int
    records_written: int
    tooling_holes_added: int = 0
    fiducial_marks_added: int = 0
    stamp_holes_added: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_path": str(self.project_path),
            "epcb2_path": str(self.epcb2_path),
            "merged_boards": self.merged_boards,
            "embedded_docs_count": self.embedded_docs_count,
            "records_written": self.records_written,
            "tooling_holes_added": self.tooling_holes_added,
            "fiducial_marks_added": self.fiducial_marks_added,
            "stamp_holes_added": self.stamp_holes_added,
            "packing": self.packing.to_dict(),
        }


def _split_sections(epcb2_path: Path) -> tuple[list[tuple[str, str, list[str]]], list[tuple[dict, dict, str]]]:
    """把 .epcb2 拆成 (非PCB内嵌文档段列表, PCB主文档解析记录列表)。"""
    text = epcb2_path.read_text(encoding="utf-8", errors="replace")
    raw_lines = [ln for ln in text.split("\n") if ln.strip()]

    sections: list[tuple[str, str, list[str]]] = []
    cur_type = ""
    cur_uuid = ""
    cur_lines: list[str] = []

    for ln in raw_lines:
        parsed = _split_record(ln)
        if parsed and parsed[1]["head"].get("type") == "DOCHEAD":
            if cur_lines:
                sections.append((cur_type, cur_uuid, cur_lines))
            b = parsed[1]["body"] if isinstance(parsed[1]["body"], dict) else {}
            cur_type = str(b.get("docType") or "")
            cur_uuid = str(b.get("uuid") or "")
            cur_lines = [ln]
        else:
            cur_lines.append(ln)
    if cur_lines:
        sections.append((cur_type, cur_uuid, cur_lines))

    embedded: list[tuple[str, str, list[str]]] = []
    pcb_raw_lines: list[str] = []
    for dtype, uid, lns in sections:
        if dtype == "PCB":
            pcb_raw_lines = lns
        else:
            embedded.append((dtype, uid, lns))

    pcb_recs: list[tuple[dict, dict, str]] = []
    for ln in pcb_raw_lines:
        parsed = _split_record(ln)
        if parsed is None:
            continue
        pcb_recs.append((parsed[1]["head"], parsed[1]["body"], parsed[1]["body_raw"]))
    return embedded, pcb_recs


def _pcb_origin_bounds_mil(pcb_recs: list[tuple[dict, dict, str]]) -> tuple[float, float, float, float]:
    """获取 PCB 主段板框在原始坐标系下的 (min_x_mil, min_y_mil, w_mil, h_mil)。"""
    pairs = [(h, b) for h, b, _ in pcb_recs]
    oids = _outline_layer_ids(pairs)
    cands: list[tuple[float, float, float, float]] = []
    for h, b, _ in pcb_recs:
        if h.get("type") != "POLY" or not isinstance(b, dict):
            continue
        if b.get("layerId") not in oids:
            continue
        path = b.get("path") or []
        if not path:
            continue
        if path[0] == "R" and len(path) >= 5:
            # 嘉立创 .epcb2 矩形 ["R", x, y, w, h, ...] 的 y 为上边，向下延伸 h -> [y - h, y]
            rx, ry, rw, rh = (float(v) for v in path[1:5])
            cands.append((rx, ry - rh, rw, rh))
        else:
            rect = _outline_from_path(path)
            if rect:
                cands.append(rect)
    if cands:
        return max(cands, key=lambda c: c[2] * c[3])
    return (0.0, 0.0, 0.0, 0.0)


def _transform_point(
    px: float,
    py: float,
    ox: float,
    oy: float,
    h_mil: float,
    rotated: bool,
    tx: float,
    ty: float,
) -> tuple[float, float]:
    """把子板局部坐标 (px, py) 经归零、可选 90° 旋转、平移到混拼坐标 (tx, ty)。"""
    lx = px - ox
    ly = py - oy
    if rotated:
        rx = h_mil - ly
        ry = lx
    else:
        rx = lx
        ry = ly
    return (round(tx + rx, 4), round(ty + ry, 4))


def _transform_path(
    path: list,
    ox: float,
    oy: float,
    h_mil: float,
    rotated: bool,
    tx: float,
    ty: float,
) -> list:
    """变换 POLY/POUR 的 path 坐标数组（支持 ['R', x, y, w, h, ...] 与折线顶点）。"""
    if not isinstance(path, list) or len(path) < 4:
        return copy.deepcopy(path)
    if path[0] == "R" and len(path) >= 5:
        rx, ry, rw, rh = (float(v) for v in path[1:5])
        # 原矩形四顶点左下 (rx, ry-rh)，右上 (rx+rw, ry)
        p1 = _transform_point(rx, ry - rh, ox, oy, h_mil, rotated, tx, ty)
        p2 = _transform_point(rx + rw, ry, ox, oy, h_mil, rotated, tx, ty)
        nx0, ny0 = min(p1[0], p2[0]), min(p1[1], p2[1])
        nx1, ny1 = max(p1[0], p2[0]), max(p1[1], p2[1])
        rest = list(path[5:])
        # 矩形格式 ["R", left, top, w, h, ...]
        return ["R", round(nx0, 4), round(ny1, 4), round(nx1 - nx0, 4), round(ny1 - ny0, 4), *rest]

    # 折线/多边形路径：成对变换数值坐标
    out = []
    i = 0
    while i < len(path):
        tok = path[i]
        if isinstance(tok, (int, float)) and i + 1 < len(path) and isinstance(path[i + 1], (int, float)):
            nx, ny = _transform_point(float(tok), float(path[i + 1]), ox, oy, h_mil, rotated, tx, ty)
            out.append(nx)
            out.append(ny)
            i += 2
        else:
            out.append(tok)
            i += 1
    return out


def _make_pad_body(
    layer_id: int,
    cx_mm: float,
    cy_mm: float,
    dia_mm: float,
    hole_dia_mm: float | None = None,
    plated: bool = False,
    solder_exp_mm: float | None = None,
    num: str = "",
) -> dict[str, Any]:
    """构造严格符合官方 .epcb2 Schema 的圆形 PAD 记录（定位孔/Mark点/邮票孔）。"""
    dia_mil = round(dia_mm * MIL_PER_MM, 4)
    hole_obj = None
    if hole_dia_mm is not None and hole_dia_mm > 0:
        h_mil = round(hole_dia_mm * MIL_PER_MM, 4)
        hole_obj = {"holeType": "ROUND", "width": h_mil, "height": h_mil}
    solder_exp = round(solder_exp_mm * MIL_PER_MM, 4) if solder_exp_mm is not None else None
    return {
        "groupId": 0,
        "netName": "",
        "layerId": layer_id,
        "num": num,
        "centerX": round(cx_mm * MIL_PER_MM, 4),
        "centerY": round(cy_mm * MIL_PER_MM, 4),
        "padAngle": 0,
        "hole": hole_obj,
        "defaultPad": {"padType": "ELLIPSE", "width": dia_mil, "height": dia_mil, "radius": 0},
        "specialPad": [],
        "padOffsetX": 0,
        "padOffsetY": 0,
        "relativeAngle": 0,
        "plated": plated,
        "padType": "NORMAL",
        "topSolderExpansion": solder_exp,
        "bottomSolderExpansion": solder_exp if hole_obj else None,
        "topPasteExpansion": None,
        "bottomPasteExpansion": None,
        "locked": False,
        "zIndex": 0,
        "connectMode": None,
        "spokeSpace": None,
        "spokeWidth": None,
        "spokeAngle": None,
        "padLen": 0,
    }


def _find_layer_id(pcb_recs: list[tuple[dict, dict, str]], layer_type: str, default: int) -> int:
    for h, b, _ in pcb_recs:
        if h.get("type") == "LAYER" and isinstance(b, dict):
            if b.get("layerType") == layer_type and isinstance(b.get("layerId"), int):
                return int(b["layerId"])
    return default


def _stamp_hole_positions(placements: list[PlacedBoard], spacing: float) -> list[tuple[float, float]]:
    """计算邮票孔模式下的桥接孔坐标（Ø0.55mm，孔心距 0.95mm，孔边距 0.40mm，符合嘉立创规范）。"""
    if spacing < 1.6 - 1e-6 or len(placements) <= 1:
        return []
    pts: list[tuple[float, float]] = []
    eps = 0.25
    pitch = 0.95  # 孔径 0.55mm + 孔边距 0.40mm = 0.95mm
    for i in range(len(placements)):
        a = placements[i]
        for j in range(i + 1, len(placements)):
            b = placements[j]
            # 水平相邻（a 在左，b 在右，或反之）
            if abs((a.x + a.w + spacing) - b.x) <= eps or abs((b.x + b.w + spacing) - a.x) <= eps:
                y0 = max(a.y, b.y)
                y1 = min(a.y + a.h, b.y + b.h)
                if y1 - y0 >= 6.0:
                    gx = (a.x + a.w + spacing / 2.0) if a.x < b.x else (b.x + b.w + spacing / 2.0)
                    cy = (y0 + y1) / 2.0
                    for k in (-2, -1, 0, 1, 2):
                        pts.append((gx, cy + k * pitch))
            # 垂直相邻（a 在下，b 在上，或反之）
            elif abs((a.y + a.h + spacing) - b.y) <= eps or abs((b.y + b.h + spacing) - a.y) <= eps:
                x0 = max(a.x, b.x)
                x1 = min(a.x + a.w, b.x + b.w)
                if x1 - x0 >= 6.0:
                    gy = (a.y + a.h + spacing / 2.0) if a.y < b.y else (b.y + b.h + spacing / 2.0)
                    cx = (x0 + x1) / 2.0
                    for k in (-2, -1, 0, 1, 2):
                        pts.append((cx + k * pitch, gy))
    return pts


def _fmt_record(head: dict, body: dict, *, empty: bool = False) -> str:
    # 空载荷与显式 {} 含义不同。分隔符 "|" 由文件写入处统一添加。
    return (
        json.dumps(head, ensure_ascii=False, separators=(",", ":"))
        + "||"
        + ("" if empty else json.dumps(body, ensure_ascii=False, separators=(",", ":")))
    )


def load_source_board(project_path: str | Path, name: str | None = None, qty: int = 1) -> SourceBoardProject:
    """加载一块源 .eprj3 工程并解析其真实板框尺寸。"""
    p = Path(project_path)
    if not p.exists():
        raise MultiPanelGenError(f"源工程不存在: {p}")
    epcb2s = _epcb2_candidates(p)
    if not epcb2s:
        raise MultiPanelGenError(f"工程中未找到 .epcb2: {p}")
    for epcb in epcb2s:
        try:
            parsed = parse_epcb2(epcb)
        except (OSError, ValueError, TypeError):
            continue
        if parsed.board_ok and parsed.width_mm > 0 and parsed.height_mm > 0:
            break
    else:
        raise MultiPanelGenError(f"无法解析源工程板框尺寸: {p}")
    label = name or p.stem
    if p.is_file() and p.suffix.lower() == ".epcb2" and p.parent.name.lower() == "pcb":
        if any(p.parent.parent.glob("*.eprj3")):
            p = p.parent.parent
    return SourceBoardProject(
        name=label,
        project_path=p,
        epcb2_path=epcb,
        width_mm=parsed.width_mm,
        height_mm=parsed.height_mm,
        qty=qty,
    )


def attach_multi_panel_edge_dfm(
    packing: MultiPanelResult,
    sources: list[SourceBoardProject],
    vcut_clearance: float = 0.40,
    route_clearance: float = 0.20,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """扫描各真实 .eprj3 子板的边缘铜皮/焊盘距边距离，将 <0.40mm 冲突映射标红到混拼结果。"""
    if not packing.ok or not packing.placements:
        return []

    by_name = {s.name: s for s in sources}
    per_board_conflicts: dict[str, list[dict[str, Any]]] = {}
    dummy_spec = PanelSpec(max_w=packing.panel_w, max_h=packing.panel_h, rail=packing.rail)

    for name, src in by_name.items():
        parsed = parse_epcb2(src.epcb2_path)
        geo = from_dict(to_geometry_dict(parsed))
        chk = check_panel_dfm(
            src.width_mm, src.height_mm, dummy_spec,
            result=None, geo=geo,
            vcut_clearance=vcut_clearance, route_clearance=route_clearance, cfg=cfg,
        )
        if chk.conflicts:
            per_board_conflicts[name] = [c.to_dict() for c in chk.conflicts]

    rot_map = {"bottom": "right", "right": "top", "top": "left", "left": "bottom"}
    mapped_all: list[dict[str, Any]] = []
    for pl in packing.placements:
        for c in per_board_conflicts.get(pl.name, []):
            orig_e = str(c["edge"])
            mapped_e = rot_map.get(orig_e, orig_e) if pl.rotated else orig_e
            mapped_all.append({
                "board_name": pl.name,
                "instance": pl.instance,
                "object_id": c["object_id"],
                "kind": c["kind"],
                "orig_edge": orig_e,
                "mapped_edge": mapped_e,
                "distance_mm": c["distance_mm"],
                "limit_mm": c["limit_mm"],
                "conflict_type": c["conflict_type"],
            })

    if mapped_all:
        packing.edge_conflicts = mapped_all
        has_route = any(e["conflict_type"] == "route_margin" for e in mapped_all)
        worst = min(mapped_all, key=lambda e: e["distance_mm"])
        if has_route:
            packing.recommended_cut = "fix_board_first"
            packing.warnings.append(
                f"子板边沿 DFM 联动：检出 {len(mapped_all)} 处铜皮/焊盘距边 <0.20mm"
                f"（最窄 {worst['board_name']}#{worst['instance']} {worst['object_id']} 仅 {worst['distance_mm']:.3f}mm），"
                "有铣边露铜风险，请先内移器件/铜皮"
            )
        else:
            if packing.recommended_cut == "vcut":
                packing.recommended_cut = "stamp"
            packing.warnings.append(
                f"子板边沿 DFM 联动：检出 {len(mapped_all)} 处铜皮/焊盘距边 <0.40mm"
                f"（最窄 {worst['board_name']}#{worst['instance']} {worst['object_id']} 为 {worst['distance_mm']:.3f}mm），"
                "V-CUT 会切伤边缘，已在混拼 SVG 中标橙并推荐切换邮票孔（STAMP）"
            )
    return mapped_all


def generate_multi_panel_project(
    sources: list[SourceBoardProject],
    out_dir: str | Path,
    max_w: float = 200.0,
    max_h: float = 200.0,
    rail: float = 5.0,
    spacing: float = 0.0,
    cut: CutType = CutType.VCUT,
    thickness_mm: float = 1.6,
    price_per_m2: float = 410.0,
    overwrite: bool = False,
    cfg: dict[str, Any] | None = None,
) -> MultiPanelGenResult:
    """将多块真实 .eprj3 工程按 Guillotine 混拼排布实体合并为一个全新的 .eprj3 工程副本。"""
    if not sources:
        raise MultiPanelGenError("至少需要 1 块源工程")
    try:
        require_panel_rail(rail, cfg)
    except ValueError as exc:
        raise MultiPanelGenError(str(exc)) from exc

    items = [
        BoardItem(name=s.name, w=s.width_mm, h=s.height_mm, qty=s.qty, allow_rotate=s.allow_rotate)
        for s in sources
    ]
    packing = solve_multi_board(
        items, max_w=max_w, max_h=max_h, rail=rail, cfg=cfg,
        spacing=spacing, cut=cut, thickness_mm=thickness_mm, price_per_m2=price_per_m2,
    )
    if not packing.ok:
        raise MultiPanelGenError(f"多板混拼求解不可行: {packing.reason}")
    attach_multi_panel_edge_dfm(packing, sources, cfg=cfg)

    # Copy-first：以第 1 块源工程为宿主骨架复制目录，绝不改动任何源工程
    host = sources[0]
    host_root = host.project_path.parent if host.project_path.is_file() else host.project_path
    out = Path(out_dir)
    dest = out.resolve()
    for source in sources:
        src = source.project_path
        root = (src.parent if src.is_file() else src).resolve()
        if root.is_relative_to(dest) or dest.is_relative_to(root):
            raise MultiPanelGenError("输出目录与源工程目录不能重叠")
    if len({s.name for s in sources}) != len(sources):
        raise MultiPanelGenError("源板名称重复，请为不同子板指定唯一名称")
    if out.exists():
        if not overwrite:
            raise MultiPanelGenError(f"输出目录已存在: {out}（传 overwrite=True 允许覆盖）")
        shutil.rmtree(out)
    shutil.copytree(host_root, out)

    out_epcb = out / host.epcb2_path.relative_to(host_root)
    by_name = {s.name: s for s in sources}

    # 1. 收集并去重所有源工程的内嵌 SYMBOL/FOOTPRINT/DEVICE 段
    seen_embedded: set[tuple[str, str]] = set()
    merged_embedded_lines: list[str] = []
    parsed_cache: dict[str, tuple[list[tuple[dict, dict, str]], tuple[float, float, float, float], set[int]]] = {}

    for s in sources:
        emb, pcb_recs = _split_sections(s.epcb2_path)
        for dtype, uid, lns in emb:
            key = (dtype, uid)
            if uid and key in seen_embedded:
                continue
            seen_embedded.add(key)
            # 仅剥离行尾单个记录分隔符 '|'，完整保留空载荷记录的 '||'
            merged_embedded_lines.extend(
                (ln[:-1] if ln.endswith("|") else ln) for ln in lns
            )
        bounds = _pcb_origin_bounds_mil(pcb_recs)
        oids = _outline_layer_ids([(h, b) for h, b, _ in pcb_recs])
        parsed_cache[s.name] = (pcb_recs, bounds, oids)

    # 2. 从宿主 PCB 主段保留系统配置记录（DOCHEAD/META/CANVAS/LAYER/RULE/PREFERENCE 等）
    host_pcb_recs, _, host_oids = parsed_cache[host.name]
    outline_layer_id = min(host_oids) if host_oids else 11
    system_types = {
        "DOCHEAD", "META", "CANVAS", "LAYER", "ACTIVE_LAYER", "LAYER_PHYS",
        "RULE_TEMPLATE", "RULE", "RULE_SELECTOR", "SILK_OPTS", "D3_ATTRIBUTE",
        "PREFERENCE", "PANELIZE", "PRIMITIVE",
    }

    pcb_out_lines: list[str] = []
    ticket = 1
    for h, b, raw_body in host_pcb_recs:
        tp = h.get("type")
        if tp not in system_types:
            continue
        nh = dict(h)
        nb = copy.deepcopy(b)
        if "ticket" in nh:
            nh["ticket"] = ticket
            ticket += 1
        if tp == "PANELIZE" and raw_body.strip() and isinstance(nb, dict):
            # 实体混拼已完成阵列合并，关闭编辑器二次阵列开关
            nb["on"] = False
            nb["row"] = 1
            nb["column"] = 1
        pcb_out_lines.append(_fmt_record(nh, nb, empty=not raw_body.strip()))

    # 3. 写入整板混拼外框（含工艺边 rail）到 OUTLINE 层，以及 SMT 工艺边定位孔 / L形Mark点 / 邮票孔
    top_layer_id = _find_layer_id(host_pcb_recs, "TOP", 1)
    multi_layer_id = _find_layer_id(host_pcb_recs, "MULTI", 12)
    pw_mil = round(packing.panel_w * MIL_PER_MM, 4)
    ph_mil = round(packing.panel_h * MIL_PER_MM, 4)
    panel_outline_head = {"type": "POLY", "ticket": ticket, "id": "mp_panel_outline"}
    ticket += 1
    panel_outline_body = {
        "groupId": 0,
        "netName": "",
        "layerId": outline_layer_id,
        "width": 10,
        "path": ["R", 0.0, ph_mil, pw_mil, ph_mil, 0, 0],
        "locked": False,
        "zIndex": 0,
        "polyType": "OUTLINE",
    }
    pcb_out_lines.append(_fmt_record(panel_outline_head, panel_outline_body))

    tooling_holes_added = 0
    fiducial_marks_added = 0
    stamp_holes_added = 0

    if rail >= 3.0:
        # 4 个 Ø2.0mm 无铜机械定位孔（NPTH），位于四角工艺边中心
        r_mid = rail / 2.0
        for h_idx, (hx, hy) in enumerate([
            (r_mid, r_mid),
            (packing.panel_w - r_mid, r_mid),
            (r_mid, packing.panel_h - r_mid),
            (packing.panel_w - r_mid, packing.panel_h - r_mid),
        ], 1):
            pcb_out_lines.append(_fmt_record(
                {"type": "PAD", "ticket": ticket, "id": f"mp_tooling_hole_{h_idx}"},
                _make_pad_body(multi_layer_id, hx, hy, dia_mm=2.0, hole_dia_mm=2.0, plated=False),
            ))
            ticket += 1
            tooling_holes_added += 1

        # 3 个 L 形不对称光学 Mark 点（Ø1.0mm 铜点 + Ø2.0mm 阻焊开窗，距外边满足 SMT 导轨规范）
        m_edge = min(3.85, max(r_mid, rail - 1.05))
        m_along = min(packing.panel_w / 3.0, rail + 5.0)
        for m_idx, (mx, my) in enumerate([
            (m_along, m_edge),
            (m_along, packing.panel_h - m_edge),
            (packing.panel_w - m_along, m_edge),
        ], 1):
            pcb_out_lines.append(_fmt_record(
                {"type": "PAD", "ticket": ticket, "id": f"mp_fiducial_mark_{m_idx}"},
                _make_pad_body(top_layer_id, mx, my, dia_mm=1.0, hole_dia_mm=None, plated=True, solder_exp_mm=0.5),
            ))
            ticket += 1
            fiducial_marks_added += 1

    if cut == CutType.STAMP and spacing >= 1.6 - 1e-6:
        for s_idx, (sx, sy) in enumerate(_stamp_hole_positions(packing.placements, spacing), 1):
            pcb_out_lines.append(_fmt_record(
                {"type": "PAD", "ticket": ticket, "id": f"mp_stamp_hole_{s_idx}"},
                _make_pad_body(multi_layer_id, sx, sy, dia_mm=0.55, hole_dia_mm=0.55, plated=False),
            ))
            ticket += 1
            stamp_holes_added += 1

    # 4. 逐块变换并合并每块已落位子板的实体图元（ID 与网络名按板序号隔离）
    entity_types = {"COMPONENT", "ATTR", "LINE", "VIA", "PAD", "POLY", "STRING", "NET", "PAD_NET"}
    default_net_written = False
    for b_idx, pl in enumerate(packing.placements, 1):
        pcb_recs, (ox, oy, _, h_mil), oids = parsed_cache[pl.name]
        prefix = f"mp{b_idx}_"
        net_prefix = f"B{b_idx}_"
        tx = pl.x * MIL_PER_MM
        ty = pl.y * MIL_PER_MM

        id_map: dict[str, str] = {}
        for h, _, _ in pcb_recs:
            tp_h = h.get("type")
            if tp_h in entity_types and tp_h != "PAD_NET" and h.get("id"):
                oid = str(h["id"])
                id_map[oid] = prefix + oid

        def _remap_net(net_val: Any) -> Any:
            if isinstance(net_val, str) and net_val:
                return net_prefix + net_val
            return net_val

        for h, b, raw_body in pcb_recs:
            tp = h.get("type")
            if tp not in entity_types or not isinstance(b, dict):
                continue

            nh = dict(h)
            nb = copy.deepcopy(b)
            if "ticket" in nh:
                nh["ticket"] = ticket
                ticket += 1

            if tp == "PAD_NET":
                # 官方格式要求 PAD_NET 的 id 为 JSON 数组串 ["PAD_NET", 元件id, ...]
                raw_id = nh.get("id")
                if isinstance(raw_id, str):
                    try:
                        arr = json.loads(raw_id)
                        if isinstance(arr, list) and len(arr) >= 2 and isinstance(arr[1], str):
                            arr[1] = id_map.get(arr[1], prefix + arr[1])
                            nh["id"] = json.dumps(arr, ensure_ascii=False, separators=(",", ":"))
                    except json.JSONDecodeError:
                        nh["id"] = prefix + raw_id
                if "padNet" in nb:
                    nb["padNet"] = _remap_net(nb["padNet"])
                if "padId" in nb and isinstance(nb["padId"], str):
                    nb["padId"] = id_map.get(nb["padId"], prefix + nb["padId"])
                if "componentId" in nb and isinstance(nb["componentId"], str):
                    nb["componentId"] = id_map.get(nb["componentId"], prefix + nb["componentId"])
                pcb_out_lines.append(_fmt_record(nh, nb, empty=not raw_body.strip()))
                continue

            if tp == "NET" and isinstance(nh.get("id"), str):
                # NET 的键本身就是网络引用，不能在序列化数组外加 mpN_。
                try:
                    key = json.loads(nh["id"])
                except json.JSONDecodeError:
                    key = None
                if (isinstance(key, list) and len(key) == 2 and key[0] == "NET"
                        and isinstance(key[1], str)):
                    if not key[1]:
                        # 各子板共用唯一的无网络项，和空 padNet 一致。
                        if default_net_written:
                            continue
                        default_net_written = True
                    key[1] = _remap_net(key[1])
                    nh["id"] = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
                else:
                    nh["id"] = prefix + nh["id"]
            elif nh.get("id"):
                nh["id"] = id_map.get(str(nh["id"]), prefix + str(nh["id"]))

            # 重置 groupId 避免跨板组引用悬空
            if "groupId" in nb:
                nb["groupId"] = 0

            if tp == "NET":
                if "netName" in nb:
                    nb["netName"] = _remap_net(nb["netName"])
                if "name" in nb:
                    nb["name"] = _remap_net(nb["name"])

            elif tp == "ATTR":
                if "parentId" in nb and isinstance(nb["parentId"], str) and nb["parentId"]:
                    nb["parentId"] = id_map.get(nb["parentId"], prefix + nb["parentId"])
                if isinstance(nb.get("x"), (int, float)) and isinstance(nb.get("y"), (int, float)):
                    nx, ny = _transform_point(float(nb["x"]), float(nb["y"]), ox, oy, h_mil, pl.rotated, tx, ty)
                    nb["x"], nb["y"] = nx, ny
                if pl.rotated and isinstance(nb.get("angle"), (int, float)):
                    nb["angle"] = round((float(nb["angle"]) + 90.0) % 360.0, 3)

            elif tp == "COMPONENT":
                cx = float(nb.get("x") or 0.0)
                cy = float(nb.get("y") or 0.0)
                nx, ny = _transform_point(cx, cy, ox, oy, h_mil, pl.rotated, tx, ty)
                nb["x"], nb["y"] = nx, ny
                if pl.rotated:
                    nb["angle"] = round((float(nb.get("angle") or 0.0) + 90.0) % 360.0, 3)

            elif tp == "LINE":
                x1, y1 = float(nb.get("startX") or 0.0), float(nb.get("startY") or 0.0)
                x2, y2 = float(nb.get("endX") or 0.0), float(nb.get("endY") or 0.0)
                nb["startX"], nb["startY"] = _transform_point(x1, y1, ox, oy, h_mil, pl.rotated, tx, ty)
                nb["endX"], nb["endY"] = _transform_point(x2, y2, ox, oy, h_mil, pl.rotated, tx, ty)
                if "netName" in nb:
                    nb["netName"] = _remap_net(nb["netName"])

            elif tp == "VIA":
                kx = "centerX" if "centerX" in nb else "x"
                ky = "centerY" if "centerY" in nb else "y"
                vx, vy = float(nb.get(kx) or 0.0), float(nb.get(ky) or 0.0)
                nx, ny = _transform_point(vx, vy, ox, oy, h_mil, pl.rotated, tx, ty)
                nb[kx], nb[ky] = nx, ny
                if "x" in nb and kx != "x":
                    nb["x"] = nx
                if "y" in nb and ky != "y":
                    nb["y"] = ny
                if "netName" in nb:
                    nb["netName"] = _remap_net(nb["netName"])

            elif tp == "PAD":
                px, py = float(nb.get("centerX") or 0.0), float(nb.get("centerY") or 0.0)
                nb["centerX"], nb["centerY"] = _transform_point(px, py, ox, oy, h_mil, pl.rotated, tx, ty)
                if pl.rotated and "padAngle" in nb:
                    nb["padAngle"] = round((float(nb.get("padAngle") or 0.0) + 90.0) % 360.0, 3)
                if "netName" in nb:
                    nb["netName"] = _remap_net(nb["netName"])

            elif tp == "STRING":
                sx, sy = float(nb.get("x") or 0.0), float(nb.get("y") or 0.0)
                nb["x"], nb["y"] = _transform_point(sx, sy, ox, oy, h_mil, pl.rotated, tx, ty)
                if pl.rotated:
                    nb["angle"] = round((float(nb.get("angle") or 0.0) + 90.0) % 360.0, 3)

            elif tp == "POLY":
                if nb.get("layerId") in oids:
                    # 保留子板分板边界（映射到宿主 OUTLINE 层）
                    nb["layerId"] = outline_layer_id
                if isinstance(nb.get("path"), list):
                    nb["path"] = _transform_path(nb["path"], ox, oy, h_mil, pl.rotated, tx, ty)
                if "netName" in nb:
                    nb["netName"] = _remap_net(nb["netName"])

            pcb_out_lines.append(_fmt_record(nh, nb, empty=not raw_body.strip()))

    final_lines = merged_embedded_lines + pcb_out_lines
    with out_epcb.open("w", encoding="utf-8", newline="\n") as f:
        f.write("|\n".join(final_lines))
        if final_lines[-1].endswith("||"):
            f.write("|")

    eprj_files = list(out.glob("*.eprj3"))
    proj_entry = eprj_files[0] if eprj_files else out
    return MultiPanelGenResult(
        project_path=proj_entry,
        epcb2_path=out_epcb,
        packing=packing,
        merged_boards=len(packing.placements),
        embedded_docs_count=len(seen_embedded),
        records_written=len(final_lines),
        tooling_holes_added=tooling_holes_added,
        fiducial_marks_added=fiducial_marks_added,
        stamp_holes_added=stamp_holes_added,
    )
