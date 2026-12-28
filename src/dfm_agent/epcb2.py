"""静态解析 .epcb2 —— 支持内嵌封装库离线焊盘展开

## 能拿到什么
  - 板框（OUTLINE 层的 POLY，支持矩形与多边形及 Y 向上坐标系自动校准）
  - 独立焊盘（主 PCB 的 PAD 记录，如测试点、定位盘）
  - **器件焊盘（内嵌 FOOTPRINT/DEVICE 库离线实例化）**：自动解析
    `COMPONENT -> ATTR(Footprint / Device) -> DOCHEAD(FOOTPRINT) -> PAD`，
    按精确 2D 仿射变换（底层 Y 轴镜像 + 逆时针旋转 + 平移）展开至全局板框坐标，
    并通过 `PAD_NET` 恢复完整网络归属与 SMD/THT 属性
  - 过孔（VIA 记录）、走线（LINE 记录）、器件（COMPONENT）、拼板参数（PANELIZE）、网络（PAD_NET）

## 能力边界（透明自述）
  - 若源 `.epcb2` 未内嵌 `FOOTPRINT` 段落（例如精简导出或外部封装库未随工程打包），
    系统会保留独立焊盘检查，并通过 `unresolved_pad_count` 与 `limitations` 明确告知未覆盖数量，
    绝不静默漏检；此时可切换 `--project` 模式由嘉立创EDA专业版客户端展开。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

MIL = 0.0254
MM_PER_MIL = MIL
# POURED.pourFill.path 存的是 EasyEDA 画布像素：1 px = 10 mil = 0.254 mm。
EASYEDA_PIXEL_MM = 0.254


@dataclass
class StaticResult:
    """静态解析结果，含覆盖度自述。"""

    board_ok: bool
    width_mm: float = 0.0
    height_mm: float = 0.0
    x0_mm: float = 0.0
    y0_mm: float = 0.0
    outline_mm: list[list[float]] | None = None
    pads: list[dict] = field(default_factory=list)
    vias: list[dict] = field(default_factory=list)
    tracks: list[dict] = field(default_factory=list)
    zones: list[dict] = field(default_factory=list)
    silks: list[dict] = field(default_factory=list)
    layer_stack: list[str] = field(default_factory=lambda: ["L1", "L2"])
    components: list[dict] = field(default_factory=list)
    panelize: dict | None = None
    nets: dict[str, int] = field(default_factory=dict)
    #: 焊盘总数（来自 pinSwapInfo 或已展开封装）
    declared_pad_count: int = 0
    #: 通过内嵌 FOOTPRINT 封装库离线展开得到的器件焊盘数
    instantiated_pad_count: int = 0
    #: 按铜几何 bbox 与板框归位时的平移量 [dx, dy]（mm）
    origin_shift_mm: list[float] | None = None
    #: 自述限制
    limitations: list[str] = field(default_factory=list)

    @property
    def resolved_pad_count(self) -> int:
        return len(self.pads)

    @property
    def unresolved_pad_count(self) -> int:
        return max(0, self.declared_pad_count - self.resolved_pad_count)

    def coverage_note(self) -> str:
        if self.unresolved_pad_count:
            return (
                f"静态模式：已解析 {self.resolved_pad_count} 个焊盘"
                f"（含 {self.instantiated_pad_count} 个内嵌封装展开焊盘），"
                f"另有约 {self.unresolved_pad_count} 个器件焊盘因封装库未内嵌而**未纳入检查**。"
                f"需要完整检查请用 --project 模式（需嘉立创EDA运行中）。"
            )
        if self.instantiated_pad_count > 0:
            return (
                f"静态模式（离线内嵌封装全展开）：已完整解析 {self.resolved_pad_count} 个焊盘"
                f"（其中 {self.instantiated_pad_count} 个由内嵌 FOOTPRINT 库展开）。"
            )
        return "静态模式：焊盘已全部解析。"


def _parse_lines(text: str) -> list[tuple[dict, dict]]:
    recs = []
    for ln in text.split("\n"):
        ln = ln.strip()
        if not ln:
            continue
        if ln.endswith("|"):
            ln = ln[:-1]
        if "||" not in ln:
            continue
        head, body = ln.split("||", 1)
        try:
            h = json.loads(head)
        except json.JSONDecodeError:
            continue
        try:
            b = json.loads(body) if body.strip() else {}
        except json.JSONDecodeError:
            b = {}
        recs.append((h, b))
    return recs


def _outline_layer_ids(recs) -> set[int]:
    ids = set()
    for h, b in recs:
        if h.get("type") == "LAYER" and isinstance(b, dict):
            if b.get("layerType") == "OUTLINE":
                lid = b.get("layerId")
                if isinstance(lid, int):
                    ids.add(lid)
    # 嘉立创EDA专业版部分真实 .epcb2 的 LAYER 记录省略 layerId 字段，板框层标准 ID 固定为 11
    return ids or {11}


def _record_layer_id(h: dict, b: dict) -> int | None:
    lid = b.get("layerId")
    if isinstance(lid, int):
        return lid
    raw_id = h.get("id")
    if isinstance(raw_id, str) and raw_id.startswith("["):
        try:
            parts = json.loads(raw_id)
            if isinstance(parts, list) and len(parts) >= 2 and isinstance(parts[1], int):
                return parts[1]
        except json.JSONDecodeError:
            pass
    return None


def _copper_layer_ids(recs) -> tuple[int, int]:
    """返回 (top_id, bottom_id)。找不到时退回 (1, 2)。"""
    top = bottom = None
    for h, b in recs:
        if h.get("type") != "LAYER" or not isinstance(b, dict):
            continue
        lt = b.get("layerType")
        lid = _record_layer_id(h, b)
        if not isinstance(lid, int):
            continue
        if lt == "TOP":
            top = lid
        elif lt == "BOTTOM":
            bottom = lid
    return (top if top is not None else 1,
            bottom if bottom is not None else 2)


def _copper_layer_names(recs, top_id: int, bottom_id: int) -> dict[int, str]:
    """构建全铜层映射（顶层/底层/内电层），防止 4/6 层板内层走线误落到底层。

    EasyEDA Pro 的 LAYER 表会完整列出 Inner1..InnerN 并带 ``use`` 标志；
    仅 ``use != false`` 的内层才是真实叠层，否则双面板会被误判成 34 层。
    """
    names: dict[int, str] = {top_id: "top", bottom_id: "bottom"}
    for h, b in recs:
        if h.get("type") != "LAYER" or not isinstance(b, dict):
            continue
        lid = _record_layer_id(h, b)
        if not isinstance(lid, int) or lid in names:
            continue
        if b.get("use") is False:
            continue
        lt = str(b.get("layerType") or "").upper()
        if lt in ("SIGNAL", "PLANE", "INNER"):
            names[lid] = f"inner_{lid}"
    return names


def _silk_layer_names(recs) -> dict[int, str]:
    """构建丝印层映射（顶层丝印 / 底层丝印），支持真实 .epcb2 丝印提取。"""
    names: dict[int, str] = {}
    for h, b in recs:
        if h.get("type") != "LAYER" or not isinstance(b, dict):
            continue
        lid = _record_layer_id(h, b)
        if not isinstance(lid, int):
            continue
        lt = str(b.get("layerType") or "").upper()
        if lt in ("TOP_SILK", "TOPSILK", "SILK_TOP", "TOP_SILKSCREEN"):
            names[lid] = "top_silk"
        elif lt in ("BOT_SILK", "BOTTOM_SILK", "BOTTOMSILK", "SILK_BOTTOM", "BOTTOM_SILKSCREEN"):
            names[lid] = "bottom_silk"
    if not names:
        # EasyEDA Pro 标准默认丝印层 ID：3=顶层丝印，4=底层丝印
        names = {3: "top_silk", 4: "bottom_silk"}
    return names


def _extract_pad_hole_angle(pb: dict) -> float:
    """提取 epcb2 槽孔相对焊盘的旋转角（度，如 relativeAngle=90）。"""
    hole = pb.get("hole")
    if not isinstance(hole, dict) or not hole:
        return 0.0
    ang = hole.get("relativeAngle")
    if ang is None:
        ang = hole.get("angle")
    try:
        return float(ang) if ang is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _extract_pad_hole_mm(pb: dict) -> tuple[float | None, float | None]:
    """从 epcb2 PAD 记录的 hole 字段提取 (hole_diameter_mm, hole_length_mm)。"""
    hole = pb.get("hole")
    if not isinstance(hole, dict) or not hole:
        return (None, None)
    raw_d = hole.get("diameter") or hole.get("width") or hole.get("holeDiameter")
    raw_l = hole.get("length") or hole.get("height") or hole.get("holeLength")
    hd = round(float(raw_d) * MM_PER_MIL, 4) if isinstance(raw_d, (int, float)) and float(raw_d) > 0 else None
    hl = round(float(raw_l) * MM_PER_MIL, 4) if isinstance(raw_l, (int, float)) and float(raw_l) > 0 else None
    if hd is not None and hl is not None and hl < hd:
        hd, hl = hl, hd
    return (hd, hl)


def _pad_expansion_mm(pb: dict, key: str) -> float | None:
    """焊盘阻焊/钢网开窗外扩（mil -> mm）；m03/m14 仅此项不同。"""
    raw = pb.get(key)
    if isinstance(raw, (int, float)):
        return round(float(raw) * MM_PER_MIL, 4)
    return None


def _outline_from_path(path_data: list) -> tuple[float, float, float, float] | None:
    """从板框 path 提取包围盒 (x0, y0, w, h)，单位 mil。

    epcb2 里板框 path 有两种格式（实测）：
      1) 矩形:  ["R", x, y, w, h, ...]
      2) 折线:  [x0, y0, "L", x1, y1, x2, y2, ...]
                首两个数字是起点，之后 "L" 表示后续两两成点。
    统一按「取所有顶点包围盒」处理，比只认矩形更通用。
    """
    if not isinstance(path_data, list) or len(path_data) < 4:
        return None

    if path_data[0] == "CIRCLE" and len(path_data) >= 4:
        try:
            cx, cy, r = float(path_data[1]), float(path_data[2]), float(path_data[3])
            return (cx - r, cy - r, 2.0 * r, 2.0 * r)
        except (TypeError, ValueError):
            return None

    # 格式 1：矩形
    if path_data[0] == "R":
        try:
            x, y, w, h = (float(v) for v in path_data[1:5])
        except (TypeError, ValueError):
            return None
        return (min(x, x + w), min(y, y + h), abs(w), abs(h))

    # 格式 2：折线/多边形 —— 提取所有数值对
    coords: list[tuple[float, float]] = []
    nums: list[float] = []
    for tok in path_data:
        if isinstance(tok, (int, float)):
            nums.append(float(tok))
        elif isinstance(tok, str):
            # 命令符（L/M/Z 等）不参与坐标，但已累积的偶数个数值成对
            continue
    # 两两成点
    for i in range(0, len(nums) - 1, 2):
        coords.append((nums[i], nums[i + 1]))
    if len(coords) < 2:
        return None
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _discretize_arc(
    p0: tuple[float, float],
    p1: tuple[float, float],
    angle_deg: float,
    segments: int = 12,
) -> list[tuple[float, float]]:
    """按起点 p0、终点 p1 与圆心角 angle_deg（度，正为逆时针）离散化弧段，返回不含 p0 含 p1 的点列。"""
    if abs(angle_deg) < 1e-4 or math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 1e-9:
        return [p1]
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    chord = math.hypot(dx, dy)
    theta = math.radians(angle_deg)
    half = theta / 2.0
    if abs(math.sin(half)) < 1e-9:
        return [p1]
    r = chord / (2.0 * abs(math.sin(half)))
    mx, my = (p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0
    # 法向量（左法向）
    nx, ny = -dy / chord, dx / chord
    h = r * math.cos(half)
    sign = 1.0 if theta > 0 else -1.0
    cx, cy = mx + sign * h * nx, my + sign * h * ny
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    steps = max(4, min(segments, int(math.ceil(abs(angle_deg) / 10.0))))
    pts: list[tuple[float, float]] = []
    for k in range(1, steps + 1):
        a = a0 + theta * (k / steps)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _outline_polygon_from_path(path_data: list) -> list[tuple[float, float]] | None:
    """从板框 path 提取非矩形多边形顶点序列（单位 mil）。

    支持：
      1) 圆形板框：["CIRCLE", cx, cy, r]（32 边离散）
      2) 圆角矩形：["R", x, y, w, h, radius]（radius > 0 时离散 4 个圆角）
      3) 折线/含圆弧异形板框：[x0, y0, "L", x1, y1, "ARC", angle, x2, y2, ...]
    """
    if not isinstance(path_data, list) or len(path_data) < 4:
        return None
    head = path_data[0]
    if head == "CIRCLE" and len(path_data) >= 4:
        try:
            cx, cy, r = float(path_data[1]), float(path_data[2]), float(path_data[3])
        except (TypeError, ValueError):
            return None
        if r <= 0:
            return None
        return [
            (cx + r * math.cos(2 * math.pi * k / 32), cy + r * math.sin(2 * math.pi * k / 32))
            for k in range(32)
        ]

    if head == "R":
        if len(path_data) >= 6:
            try:
                x, y, w, h, rad = (float(v) for v in path_data[1:6])
            except (TypeError, ValueError):
                return None
            if rad > 1e-4:
                r = min(rad, abs(w) / 2.0, abs(h) / 2.0)
                x0, y0 = min(x, x + w), min(y, y + h)
                x1, y1 = max(x, x + w), max(y, y + h)
                corners = [
                    (x1 - r, y0 + r, -90.0, 0.0),
                    (x1 - r, y1 - r, 0.0, 90.0),
                    (x0 + r, y1 - r, 90.0, 180.0),
                    (x0 + r, y0 + r, 180.0, 270.0),
                ]
                pts: list[tuple[float, float]] = []
                for ccx, ccy, a_start, a_end in corners:
                    for k in range(6):
                        a = math.radians(a_start + (a_end - a_start) * (k / 5.0))
                        pts.append((ccx + r * math.cos(a), ccy + r * math.sin(a)))
                return pts
        return None

    if len(path_data) < 6:
        return None

    # 折线 + ARC/CARC 混合路径解析
    pts = []
    i = 0
    n = len(path_data)
    if isinstance(path_data[0], (int, float)) and isinstance(path_data[1], (int, float)):
        pts.append((float(path_data[0]), float(path_data[1])))
        i = 2
    mode = "L"
    while i < n:
        tok = path_data[i]
        if isinstance(tok, str):
            mode = tok.upper()
            i += 1
            continue
        if mode in ("ARC", "CARC") and i + 2 < n and all(isinstance(path_data[i + k], (int, float)) for k in range(3)):
            ang = float(path_data[i])
            ex, ey = float(path_data[i + 1]), float(path_data[i + 2])
            if pts:
                pts.extend(_discretize_arc(pts[-1], (ex, ey), ang))
            else:
                pts.append((ex, ey))
            i += 3
        elif i + 1 < n and isinstance(path_data[i], (int, float)) and isinstance(path_data[i + 1], (int, float)):
            pts.append((float(path_data[i]), float(path_data[i + 1])))
            i += 2
        else:
            i += 1
    return pts if len(pts) >= 3 else None


def _main_pcb_records(recs: list[tuple[dict, dict]]) -> list[tuple[dict, dict]]:
    """仅保留主 PCB 文档区段记录，排除内嵌 FOOTPRINT/SYMBOL 封装库的局部 (0,0) 坐标图元。"""
    out: list[tuple[dict, dict]] = []
    in_pcb = True
    seen_pcb_doc = False
    for h, b in recs:
        if h.get("type") == "DOCHEAD" and isinstance(b, dict):
            dt = str(b.get("docType") or "").upper()
            if dt in ("PCB", "PANEL", ""):
                in_pcb = True
                seen_pcb_doc = True
            else:
                in_pcb = False
            continue
        if in_pcb:
            out.append((h, b))
    return out if seen_pcb_doc else recs


def _extract_embedded_libraries(
    all_recs: list[tuple[dict, dict]],
) -> tuple[dict[str, dict], dict[str, str]]:
    """提取内嵌 FOOTPRINT 焊盘定义与 DEVICE -> FOOTPRINT UUID 映射表。"""
    footprints: dict[str, dict] = {}
    device_to_fp: dict[str, str] = {}

    cur_type = ""
    cur_uuid = ""
    cur_origin = (0.0, 0.0)
    cur_pads: list[tuple[dict, dict]] = []

    def _flush() -> None:
        if cur_type == "FOOTPRINT" and cur_uuid:
            footprints[cur_uuid] = {"origin": cur_origin, "pads": cur_pads}

    for h, b in all_recs:
        t = h.get("type")
        if t == "DOCHEAD" and isinstance(b, dict):
            _flush()
            cur_type = str(b.get("docType") or "").upper()
            cur_uuid = str(b.get("uuid") or "")
            cur_origin = (0.0, 0.0)
            cur_pads = []
            continue
        if not isinstance(b, dict):
            continue
        if cur_type == "FOOTPRINT":
            if t == "CANVAS":
                cur_origin = (float(b.get("originX") or 0.0), float(b.get("originY") or 0.0))
            elif t == "PAD":
                cur_pads.append((h, b))
        elif cur_type == "DEVICE" and cur_uuid and t == "META":
            attrs = b.get("attributes")
            if isinstance(attrs, dict) and isinstance(attrs.get("Footprint"), str) and attrs["Footprint"]:
                device_to_fp[cur_uuid] = attrs["Footprint"]

    _flush()
    return footprints, device_to_fp


def _pad_shape_from_epcb2(pad_type_raw: object, w: float, h: float) -> str:
    pt = str(pad_type_raw or "RECT").upper()
    if pt == "ELLIPSE":
        return "circle" if abs(w - h) <= 1e-3 else "oval"
    if pt == "OVAL":
        return "oval"
    return "rect"


def _copper_bbox_mm(res: StaticResult) -> tuple[float, float, float, float] | None:
    """解析完成后的相对坐标铜几何包围盒（mm），含焊盘/过孔外扩。"""
    xs: list[float] = []
    ys: list[float] = []
    for p in res.pads:
        try:
            x, y = float(p["x"]), float(p["y"])
            w, h = float(p.get("w", 0.0)), float(p.get("h", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        xs.extend((x - w / 2.0, x + w / 2.0))
        ys.extend((y - h / 2.0, y + h / 2.0))
    for v in res.vias:
        try:
            x, y = float(v["x"]), float(v["y"])
            pad = float(v.get("pad", 0.0))
        except (KeyError, TypeError, ValueError):
            continue
        xs.extend((x - pad / 2.0, x + pad / 2.0))
        ys.extend((y - pad / 2.0, y + pad / 2.0))
    for t in [*res.tracks, *res.zones]:
        for pt in t.get("pts") or []:
            try:
                xs.append(float(pt[0]))
                ys.append(float(pt[1]))
            except (TypeError, IndexError, ValueError):
                continue
    if not xs or not ys:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _axis_origin_shift(lo: float, hi: float, size: float) -> float:
    """把整体落在板框外的坐标轴平移回 [0, size]；板边半孔/小幅伸出（<=2mm）与超板几何不动，避免掩盖真违例。"""
    eps = 1e-6
    if size <= 0 or hi - lo > size + eps:
        return 0.0
    # 若铜几何已基本落在 [0, size] 内（仅板边半孔/越界焊盘伸出 <= 2.0mm），不得强行平移掩盖板边特征
    overhang_tol = min(2.0, size * 0.05)
    if lo >= -overhang_tol and hi <= size + overhang_tol:
        return 0.0
    if hi <= eps and lo >= -size - eps:
        return size
    if lo < -eps and hi <= size + eps:
        return -lo
    if hi > size + eps and lo >= -eps:
        return size - hi
    return size / 2.0 - (lo + hi) / 2.0


def _normalize_origin(res: StaticResult) -> None:
    """按铜几何 bbox 与板框范围归位原点，矩形与折线板框统一处理。

    EasyEDA Pro 部分导出把板框 ``R``/折线起点放在板顶（Y 向下）或让铜几何
    整体落在负坐标；此前仅矩形板框会做采样翻转，折线板框与“封装焊盘全在
    内嵌库”的板子会漏判。这里在全部几何展开后统一平移，平移量可审计。
    """
    if not res.board_ok or res.width_mm <= 0 or res.height_mm <= 0:
        return
    bbox = _copper_bbox_mm(res)
    if bbox is None:
        return
    lo_x, lo_y, hi_x, hi_y = bbox
    dx = _axis_origin_shift(lo_x, hi_x, res.width_mm)
    dy = _axis_origin_shift(lo_y, hi_y, res.height_mm)
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return

    def _move_pt(pt):
        return [round(float(pt[0]) + dx, 4), round(float(pt[1]) + dy, 4)]

    for p in res.pads:
        p["x"] = round(float(p.get("x", 0.0)) + dx, 4)
        p["y"] = round(float(p.get("y", 0.0)) + dy, 4)
        if p.get("points"):
            p["points"] = [_move_pt(pt) for pt in p["points"]]
    for v in res.vias:
        v["x"] = round(float(v.get("x", 0.0)) + dx, 4)
        v["y"] = round(float(v.get("y", 0.0)) + dy, 4)
    for t in res.tracks:
        t["pts"] = [_move_pt(pt) for pt in t.get("pts") or []]
    for z in res.zones:
        z["pts"] = [_move_pt(pt) for pt in z.get("pts") or []]
        if z.get("holes"):
            z["holes"] = [
                [_move_pt(pt) for pt in hole] for hole in z["holes"]
            ]
    for s in res.silks:
        s["x"] = round(float(s.get("x", 0.0)) + dx, 4)
        s["y"] = round(float(s.get("y", 0.0)) + dy, 4)
        if s.get("pts"):
            s["pts"] = [_move_pt(pt) for pt in s["pts"]]
    res.origin_shift_mm = [round(dx, 4), round(dy, 4)]


def parse_epcb2(path: str | Path) -> StaticResult:
    """静态解析一个 .epcb2（自动离线展开内嵌封装库器件焊盘）。"""
    p = Path(path)
    all_recs = _parse_lines(p.read_text(encoding="utf-8", errors="replace"))
    footprints, device_to_fp = _extract_embedded_libraries(all_recs)
    recs = _main_pcb_records(all_recs)

    oids = _outline_layer_ids(recs)
    top_id, bottom_id = _copper_layer_ids(recs)
    copper_names = _copper_layer_names(recs, top_id, bottom_id)
    silk_names = _silk_layer_names(recs)

    res = StaticResult(
        board_ok=False,
        layer_stack=[f"L{i}" for i in range(1, max(2, len(copper_names)) + 1)],
    )

    # ---- 板框 ----
    cands = []
    for h, b in recs:
        if h.get("type") != "POLY" or not isinstance(b, dict):
            continue
        if b.get("layerId") not in oids:
            continue
        path_raw = b.get("path") or []
        rect = _outline_from_path(path_raw)
        if rect is None:
            continue
        x, y, w, hh = rect
        poly_mil = _outline_polygon_from_path(path_raw)
        cands.append((x * MIL, y * MIL, w * MIL, hh * MIL, poly_mil))
    if cands:
        x0, y0, w, hh, poly_mil = max(cands, key=lambda c: c[2] * c[3])
        # 板框原点方向不在此处猜测：待焊盘/过孔/走线/铺铜全部展开后，
        # 由 _normalize_origin 统一按铜几何 bbox 归位（矩形与折线板框同一口径）。
        res.board_ok = True
        res.width_mm, res.height_mm = round(w, 4), round(hh, 4)
        res.x0_mm, res.y0_mm = round(x0, 4), round(y0, 4)
        if poly_mil:
            res.outline_mm = [
                [round(px * MIL - x0, 4), round(py * MIL - y0, 4)]
                for px, py in poly_mil
            ]

    # ---- 独立焊盘 ----
    for h, b in recs:
        if h.get("type") != "PAD" or not isinstance(b, dict):
            continue
        dp = b.get("defaultPad")
        if not isinstance(dp, dict):
            continue
        w, hh = dp.get("width"), dp.get("height")
        cx, cy = b.get("centerX"), b.get("centerY")
        if None in (w, hh, cx, cy):
            continue
        lid = b.get("layerId")
        hole_d, hole_l = _extract_pad_hole_mm(b)
        is_tht = (hole_d is not None and hole_d > 0) or (lid == 12)
        is_plated = (
            b.get("plated") is not False
            and str(b.get("padType") or "").upper() != "NPTH"
            and str(dp.get("padType") or "").upper() != "NPTH"
        )
        w_mm = round(mil(w), 4)
        h_mm = round(mil(hh), 4)
        paste_exp = _pad_expansion_mm(b, "topPasteExpansion")
        has_paste = (not is_tht) and not (
            paste_exp is not None and paste_exp <= -min(w_mm, h_mm) * 0.5 + 1e-4
        )
        pad_layer = "through" if is_tht else ("top" if lid == top_id else "bottom")
        pad_rec = {
            "id": str(h.get("id")),
            "net": str(b.get("netName") or b.get("net") or ""),
            "x": round(mil(cx) - res.x0_mm, 4),
            "y": round(mil(cy) - res.y0_mm, 4),
            "w": w_mm,
            "h": h_mm,
            "shape": _pad_shape_from_epcb2(dp.get("padType"), w_mm, h_mm),
            "rot": float(b.get("padAngle") or 0),
            "layer": pad_layer,
            "is_smd": not is_tht,
            "paste": has_paste,
            "hole_diameter": hole_d,
            "hole_length": hole_l,
            "hole_angle": _extract_pad_hole_angle(b),
            "plated": is_plated,
            "solder_expansion_mm": _pad_expansion_mm(b, "topSolderExpansion"),
            "paste_expansion_mm": paste_exp,
        }
        if not has_paste:
            pad_rec["paste_ratio"] = 0.0
        res.pads.append(pad_rec)

    # ---- 过孔 ----
    # 字段名实际是 centerX/centerY + holeDiameter + viaDiameter（不是 x/y/diameter）
    for h, b in recs:
        if h.get("type") != "VIA" or not isinstance(b, dict):
            continue
        drill = b.get("holeDiameter")
        dia = b.get("viaDiameter") or b.get("diameter")
        cx = b.get("centerX", b.get("x"))
        cy = b.get("centerY", b.get("y"))
        if None in (drill, dia, cx, cy):
            continue
        res.vias.append({
            "id": str(h.get("id")),
            "net": str(b.get("netName") or b.get("net") or ""),
            "x": round(mil(cx) - res.x0_mm, 4),
            "y": round(mil(cy) - res.y0_mm, 4),
            "drill": round(mil(drill), 4),
            "pad": round(mil(dia), 4),
        })

    # ---- 走线 ----
    for h, b in recs:
        if h.get("type") != "LINE" or not isinstance(b, dict):
            continue
        x1 = b.get("startX")
        y1 = b.get("startY")
        x2 = b.get("endX")
        y2 = b.get("endY")
        w = b.get("width")
        if None in (x1, y1, x2, y2, w):
            continue
        lid = b.get("layerId")
        if lid not in copper_names:
            continue
        res.tracks.append({
            "id": str(h.get("id")),
            "net": str(b.get("netName") or b.get("net") or ""),
            "width": round(mil(w), 4),
            "pts": [[round(mil(x1) - res.x0_mm, 4), round(mil(y1) - res.y0_mm, 4)],
                    [round(mil(x2) - res.x0_mm, 4), round(mil(y2) - res.y0_mm, 4)]],
            "layer": copper_names.get(lid, "bottom" if lid == bottom_id else f"inner_{lid}"),
        })

    # ---- 器件属性索引 & 网络映射 ----
    comp_fp_map: dict[str, str] = {}
    comp_dev_map: dict[str, str] = {}
    comp_des_map: dict[str, str] = {}
    pad_net_by_id: dict[tuple[str, str], str] = {}
    pad_net_by_num: dict[tuple[str, str], str] = {}

    for h, b in recs:
        t = h.get("type")
        if t == "ATTR" and isinstance(b, dict):
            pid = b.get("parentId")
            key = b.get("key")
            val = b.get("value")
            if isinstance(pid, str) and isinstance(val, str) and val:
                if key == "Footprint":
                    comp_fp_map[pid] = val
                elif key == "Device":
                    comp_dev_map[pid] = val
                elif key == "Designator":
                    comp_des_map[pid] = val
        elif t == "PAD_NET" and isinstance(b, dict):
            net = b.get("padNet")
            if net:
                res.nets[net] = res.nets.get(net, 0) + 1
                raw_id = h.get("id")
                if isinstance(raw_id, str) and raw_id.startswith("["):
                    try:
                        parts = json.loads(raw_id)
                        if isinstance(parts, list) and len(parts) >= 4:
                            pad_net_by_id[(str(parts[1]), str(parts[3]))] = net
                            pad_net_by_num[(str(parts[1]), str(parts[2]))] = net
                    except json.JSONDecodeError:
                        pass

    # ---- 器件 + 内嵌封装焊盘离线实例化 ----
    declared = 0
    instantiated = 0
    seen_pad_ids: set[str] = {p["id"] for p in res.pads}

    for h, b in recs:
        if h.get("type") != "COMPONENT" or not isinstance(b, dict):
            continue
        cid = str(h.get("id"))
        psi = b.get("pinSwapInfo") or {}
        attrs = b.get("attrs") or {}
        dev = ""
        raw = attrs.get("DeviceName")
        if isinstance(raw, str):
            try:
                dev = json.loads(raw).get("name", "")
            except json.JSONDecodeError:
                dev = ""

        # 查找封装 UUID（直接 Footprint ATTR -> Device ATTR -> COMPONENT.attrs 回退）
        fp_uuid = comp_fp_map.get(cid)
        if not fp_uuid:
            dev_uuid = comp_dev_map.get(cid) or (attrs.get("Device") if isinstance(attrs.get("Device"), str) else "")
            if dev_uuid:
                fp_uuid = device_to_fp.get(dev_uuid)
        if not fp_uuid and isinstance(attrs.get("Footprint"), str):
            fp_uuid = attrs["Footprint"]

        fp_def = footprints.get(fp_uuid) if fp_uuid else None
        comp_pad_count = len(psi)

        if fp_def and fp_def["pads"]:
            ox, oy = fp_def["origin"]
            cx_mil = float(b.get("x") or 0.0)
            cy_mil = float(b.get("y") or 0.0)
            ang = float(b.get("angle") or 0.0)
            rad = math.radians(ang)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            is_bot = (b.get("layerId") == bottom_id)
            des = comp_des_map.get(cid) or cid
            fp_valid_pads = 0

            for ph, pb in fp_def["pads"]:
                dp = pb.get("defaultPad")
                if not isinstance(dp, dict):
                    continue
                pw, ph_h = dp.get("width"), dp.get("height")
                pcx, pcy = pb.get("centerX"), pb.get("centerY")
                if None in (pw, ph_h, pcx, pcy):
                    continue

                lx = float(pcx) - ox
                ly = float(pcy) - oy
                if is_bot:
                    # 嘉立创EDA专业版底层器件在局部坐标系沿 Y 轴镜像后再逆时针旋转 angle
                    ly = -ly
                rx = lx * cos_a - ly * sin_a
                ry = lx * sin_a + ly * cos_a
                wx_mil = cx_mil + rx
                wy_mil = cy_mil + ry

                hole_d, hole_l = _extract_pad_hole_mm(pb)
                plid = pb.get("layerId")
                is_tht = (hole_d is not None and hole_d > 0) or (plid == 12)
                if is_tht:
                    pad_layer = "through"
                elif plid not in (1, 2):
                    pad_layer = "bottom" if is_bot else "top"
                elif is_bot:
                    pad_layer = "bottom" if plid == 1 else "top"
                else:
                    pad_layer = "top" if plid == 1 else "bottom"

                p_ang = float(pb.get("padAngle") or 0.0)
                total_rot = ((ang - p_ang) if is_bot else (ang + p_ang)) % 360.0

                pid_local = str(ph.get("id") or "")
                pnum = str(pb.get("num") or "")
                net = (
                    pad_net_by_id.get((cid, pid_local))
                    or pad_net_by_num.get((cid, pnum))
                    or pb.get("netName")
                    or ""
                )
                base_id = f"{des}.{pnum}" if pnum else f"{des}:{pid_local}"
                pad_id = base_id if base_id not in seen_pad_ids else f"{base_id}:{cid}_{pid_local}"
                seen_pad_ids.add(pad_id)

                w_mm = round(mil(pw), 4)
                h_mm = round(mil(ph_h), 4)
                is_plated = (
                    pb.get("plated") is not False
                    and str(pb.get("padType") or "").upper() != "NPTH"
                    and str(dp.get("padType") or "").upper() != "NPTH"
                )
                res.pads.append({
                    "id": pad_id,
                    "net": net,
                    "x": round(mil(wx_mil) - res.x0_mm, 4),
                    "y": round(mil(wy_mil) - res.y0_mm, 4),
                    "w": w_mm,
                    "h": h_mm,
                    "shape": _pad_shape_from_epcb2(dp.get("padType"), w_mm, h_mm),
                    "rot": round(total_rot, 3),
                    "layer": pad_layer,
                    "is_smd": not is_tht,
                    "paste": not is_tht,
                    "hole_diameter": _extract_pad_hole_mm(pb)[0],
                    "hole_length": _extract_pad_hole_mm(pb)[1],
                    "hole_angle": _extract_pad_hole_angle(pb),
                    "plated": is_plated,
                    "component": des or cid,
                    "solder_expansion_mm": _pad_expansion_mm(pb, "topSolderExpansion"),
                    "paste_expansion_mm": _pad_expansion_mm(pb, "topPasteExpansion"),
                })
                fp_valid_pads += 1
                instantiated += 1

            comp_pad_count = max(comp_pad_count, fp_valid_pads)

        declared += comp_pad_count
        res.components.append({
            "id": cid,
            "designator": comp_des_map.get(cid) or "",
            "x": round(mil(b.get("x") or 0) - res.x0_mm, 4),
            "y": round(mil(b.get("y") or 0) - res.y0_mm, 4),
            "angle": float(b.get("angle") or 0),
            "device": dev,
            "pads": comp_pad_count,
        })

    res.declared_pad_count = declared
    res.instantiated_pad_count = instantiated

    # ---- 铺铜 / 填充区域（POUR / POURED / FILL / COPPERAREA） ----
    # POUR 是铺铜轮廓，POURED 才是扣除安全间距后的真实填充（m02/m06 只差这一层）。
    pours = {
        str(h.get("id")): b
        for h, b in recs
        if h.get("type") == "POUR" and isinstance(b, dict)
    }
    poured_fills: dict[str, list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]]] = {}
    poured_seen: set[str] = set()
    for h, b in recs:
        if h.get("type") != "POURED" or not isinstance(b, dict):
            continue
        raw_id = h.get("id")
        ref = None
        if isinstance(raw_id, str) and raw_id.startswith("["):
            try:
                parts = json.loads(raw_id)
                if isinstance(parts, list) and len(parts) >= 2:
                    ref = str(parts[1])
            except json.JSONDecodeError:
                pass
        if not ref or ref not in pours:
            continue
        poured_seen.add(ref)
        polys: list[tuple[list[tuple[float, float]], list[list[tuple[float, float]]]]] = []
        for fill in b.get("pourFill") or []:
            if not isinstance(fill, dict):
                continue
            path = fill.get("path")
            batches = path if isinstance(path, list) and path and isinstance(path[0], list) else [path]
            outer = None
            holes: list[list[tuple[float, float]]] = []
            for idx, batch in enumerate(batches):
                poly = _outline_polygon_from_path(batch or [])
                if not poly or len(poly) < 3:
                    continue
                if idx == 0:
                    outer = poly
                else:
                    holes.append(poly)
            if outer:
                polys.append((outer, holes))
        if polys:
            poured_fills[ref] = polys

    for h, b in recs:
        if h.get("type") not in ("POUR", "FILL", "COPPERAREA") or not isinstance(b, dict):
            continue
        lid = b.get("layerId")
        if lid not in copper_names:
            continue
        pid = str(h.get("id"))
        if h.get("type") == "POUR" and pid in poured_seen:
            for idx, (poly, holes) in enumerate(poured_fills.get(pid, [])):
                res.zones.append({
                    "id": f"{pid}_fill{idx}",
                    "net": str(b.get("netName") or b.get("net") or ""),
                    "layer": copper_names[lid],
                    "pts": [
                        [round(px * EASYEDA_PIXEL_MM - res.x0_mm, 4),
                         round(py * EASYEDA_PIXEL_MM - res.y0_mm, 4)]
                        for px, py in poly
                    ],
                    "holes": [
                        [
                            [round(px * EASYEDA_PIXEL_MM - res.x0_mm, 4),
                             round(py * EASYEDA_PIXEL_MM - res.y0_mm, 4)]
                            for px, py in hole
                        ]
                        for hole in holes
                    ],
                })
            # POURED 存在但 pourFill 为空 = 尚未重铺/无实际铜，不能拿 POUR 轮廓冒充铺铜。
            continue
        # 若本文件已存在 POURED 真实铺铜记录，则无对应 POURED 的 POUR 仅是未灌铜轮廓，不可冒充实心铜
        if h.get("type") == "POUR" and poured_seen:
            continue
        path_raw = b.get("path") or b.get("outline") or []
        if isinstance(path_raw, list) and path_raw and isinstance(path_raw[0], list):
            path_raw = path_raw[0]  # POUR 的 path 是多批次嵌套
        poly_mil = _outline_polygon_from_path(path_raw)
        if not poly_mil:
            rect = _outline_from_path(path_raw)
            if rect is not None:
                rx, ry, rw, rh = rect
                poly_mil = [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)]
        if not poly_mil or len(poly_mil) < 3:
            continue
        pts_mm = [
            [round(px * MIL - res.x0_mm, 4), round(py * MIL - res.y0_mm, 4)]
            for px, py in poly_mil
        ]
        res.zones.append({
            "id": str(h.get("id") or f"ZONE_{len(res.zones) + 1}"),
            "net": str(b.get("netName") or b.get("net") or ""),
            "layer": copper_names[lid],
            "pts": pts_mm,
        })

    # ---- 丝印（STRING / TEXT / ATTR 位号 / 丝印层 POLY） ----
    for h, b in recs:
        rt = h.get("type")
        if rt not in ("STRING", "TEXT", "ATTR", "POLY") or not isinstance(b, dict):
            continue
        lid = b.get("layerId")
        if lid not in silk_names:
            continue
        slayer = silk_names[lid]
        if rt == "POLY":
            rect = _outline_from_path(b.get("path") or [])
            if rect is None:
                continue
            rx, ry, rw, rh = rect
            w_mm = round(mil(abs(rw)), 4)
            h_mm = round(mil(abs(rh)), 4)
            cx_mm = round(mil(rx + rw / 2.0) - res.x0_mm, 4)
            cy_mm = round(mil(ry + rh / 2.0) - res.y0_mm, 4)
        elif rt == "ATTR":
            value_text = str(b.get("value") or "")
            key_text = str(b.get("key") or "")
            if b.get("valueVisible") is not False and value_text:
                text_val = value_text
            elif b.get("keyVisible") is True and key_text:
                text_val = key_text
            else:
                continue
            raw_x = b.get("x")
            raw_y = b.get("y")
            if raw_x is None or raw_y is None:
                continue
            font_mil = float(b.get("fontSize") or 40.0)
            h0 = max(0.30, mil(font_mil))
            w0 = max(0.30, h0 * 0.65 * max(1, len(text_val)))
            origin = str(b.get("origin") or "").upper()
            ax0 = w0 / 2.0 if "LEFT" in origin else (-w0 / 2.0 if "RIGHT" in origin else 0.0)
            ay0 = h0 / 2.0 if "BOTTOM" in origin else (-h0 / 2.0 if "TOP" in origin else 0.0)
            rad = math.radians(float(b.get("angle") or 0.0))
            cos_t, sin_t = math.cos(rad), math.sin(rad)
            cx_mm = round(mil(raw_x) - res.x0_mm + ax0 * cos_t - ay0 * sin_t, 4)
            cy_mm = round(mil(raw_y) - res.y0_mm + ax0 * sin_t + ay0 * cos_t, 4)
            w_mm = round(abs(w0 * cos_t) + abs(h0 * sin_t), 4)
            h_mm = round(abs(w0 * sin_t) + abs(h0 * cos_t), 4)
        else:
            raw_x = b.get("x") if b.get("x") is not None else b.get("centerX")
            raw_y = b.get("y") if b.get("y") is not None else b.get("centerY")
            if raw_x is None or raw_y is None:
                continue
            text_val = str(b.get("text") or b.get("value") or "T")
            font_mil = float(b.get("fontSize") or b.get("height") or 40.0)
            h_mm = round(max(0.30, mil(font_mil)), 4)
            w_mm = round(max(0.30, h_mm * 0.65 * max(1, len(text_val))), 4)
            cx_mm = round(mil(raw_x) - res.x0_mm, 4)
            cy_mm = round(mil(raw_y) - res.y0_mm, 4)
        res.silks.append({
            "id": str(h.get("id") or f"SILK_{len(res.silks) + 1}"),
            "x": round(cx_mm - w_mm / 2.0, 4),
            "y": round(cy_mm - h_mm / 2.0, 4),
            "w": w_mm,
            "h": h_mm,
            "layer": slayer,
            "is_text": rt in ("STRING", "TEXT", "ATTR"),
        })

    # ---- 拼板 ----
    for h, b in recs:
        if h.get("type") == "PANELIZE" and isinstance(b, dict):
            res.panelize = b
            break

    # ---- 原点归位（矩形/折线板框统一按铜几何 bbox 校正） ----
    _normalize_origin(res)

    # ---- 限制自述 ----
    if res.unresolved_pad_count > 0:
        res.limitations.append(
            f"{res.unresolved_pad_count} 个器件焊盘的几何在封装库中，"
            f"静态模式无法解析（需 --project 模式）"
        )
    if not res.board_ok:
        res.limitations.append("未找到板框（OUTLINE 层无矩形 POLY）")

    return res


def mil(v) -> float:
    return float(v) * MIL


def _extract_panel_board_fields(res: StaticResult) -> dict:
    """从 .epcb2 的 PANELIZE 记录提取拼板间距与 V-CUT 字段，打通 panel_spacing / vcut_margin 规则。"""
    p = res.panelize
    if not isinstance(p, dict) or not p.get("on"):
        return {"is_panel": False, "vcut_enabled": False}

    rows = int(p.get("row") or 1)
    cols = int(p.get("column") or 1)
    row_sp = mil(p["rowSpacing"]) if p.get("rowSpacing") is not None else 0.0
    col_sp = mil(p["columnSpacing"]) if p.get("columnSpacing") is not None else 0.0

    h_stamp = isinstance(p.get("horizontalStamp"), dict) and bool(p["horizontalStamp"].get("on"))
    v_stamp = isinstance(p.get("verticalStamp"), dict) and bool(p["verticalStamp"].get("on"))
    stamp_on = h_stamp or v_stamp

    spacings: list[float] = []
    if rows > 1 or row_sp > 1e-6:
        spacings.append(row_sp)
    if cols > 1 or col_sp > 1e-6:
        spacings.append(col_sp)
    min_sp = round(min(spacings), 4) if spacings else 0.0

    # 邮票孔或带明确单元间距的铣槽拼板 -> 填充 unit_spacing 供 panel_spacing 规则检查
    if stamp_on or any(sp > 1e-6 for sp in spacings):
        return {
            "is_panel": True,
            "unit_spacing": min_sp,
            "vcut_enabled": False,
        }

    # 无邮票孔、零间距且多行/多列 -> V-CUT 拼板，自动推导单板边缘 V-CUT 切割线
    if rows > 1 or cols > 1:
        # 夹持尺寸取整个零间距阵列。切割线及铜图元坐标仍在单元板局部坐标系。
        def rail(key: str) -> float:
            block = p.get(key)
            if not isinstance(block, dict) or not block.get("on"):
                return 0.0
            if type(block.get("sideHeight")) not in (int, float):
                raise ValueError(f"缺少有效的 PANELIZE 工艺边 {key}.sideHeight")
            value = mil(block["sideHeight"])
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"无效的 PANELIZE 工艺边 {key}")
            return value

        vcut_lines: list[list] = []
        if cols > 1 and res.width_mm > 0:
            vcut_lines.append(["v", 0.0])
            vcut_lines.append(["v", round(res.width_mm, 4)])
        if rows > 1 and res.height_mm > 0:
            vcut_lines.append(["h", 0.0])
            vcut_lines.append(["h", round(res.height_mm, 4)])
        out: dict = {
            "is_panel": True,
            "vcut_enabled": True,
            "vcut_lines": vcut_lines,
        }
        if res.board_ok and rows > 0 and cols > 0:
            out["vcut_panel_mm"] = [
                round(cols * res.width_mm + 2 * rail("verticalSize"), 4),
                round(rows * res.height_mm + 2 * rail("horizontalSize"), 4),
            ]
        if isinstance(p.get("vcutTabWidths"), list):
            out["vcut_tab_widths"] = [round(mil(v), 4) for v in p["vcutTabWidths"]]
        return out

    return {"is_panel": True, "vcut_enabled": False}


def to_geometry_dict(res: StaticResult) -> dict:
    """转成 dfm_agent 能吃的 extracted.json 结构。"""
    layers = list(res.layer_stack) if res.layer_stack else ["L1", "L2"]
    board_dict = {
        "width": res.width_mm,
        "height": res.height_mm,
        "layer_stack": layers,
        **_extract_panel_board_fields(res),
        **({"outline": res.outline_mm} if res.outline_mm else {}),
    }
    comment = (
        f"静态解析（已离线展开 {res.instantiated_pad_count} 个内嵌封装焊盘）"
        if res.instantiated_pad_count > 0
        else "静态解析（未加载封装库，器件焊盘未包含）"
    )
    out = {
        "_comment": comment,
        "board": board_dict,
        "pads": res.pads,
        "vias": res.vias,
        "tracks": res.tracks,
        "zones": res.zones,
        "silks": res.silks,
        "nets": res.nets,
    }
    if res.origin_shift_mm:
        out["_origin_shift_mm"] = res.origin_shift_mm
        out["_origin_normalized"] = True
    return out
