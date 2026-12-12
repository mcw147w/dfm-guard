"""静态解析 .epcb2 —— 定位与能力边界（重要）

## 能拿到什么
  - 板框（OUTLINE 层的 POLY）
  - 独立焊盘（PAD 记录，如测试点、定位盘）
  - 过孔（VIA 记录）
  - 走线（LINE 记录）
  - 器件位置与封装名（COMPONENT + attrs.DeviceName）
  - 拼板参数（PANELIZE 记录）
  - 网络名（NET / PAD_NET）

## **拿不到什么（关键）**
  器件焊盘的几何形状。
  .epcb2 里 COMPONENT 只记录「位置 + 角度 + 封装名」，
  焊盘图形定义在封装库（LIB_Footprint）里，不随工程文件走。
  COMPONENT.pinSwapInfo 列出的是 719 个焊盘 ID，但没有尺寸。

  因此：静态模式的焊盘数 ≠ 实际焊盘数。
  官方参考板静态只能解析 133 个独立焊盘，实际有 719 个。

## 为什么要保留静态模式
  CI 环境往往没有 GUI 编辑器。静态模式能在零依赖下检查
  「板框、走线、过孔、独立焊盘」，并**明确报告未覆盖的部分**，
  比假装查全更有价值。

## 如何拿到完整几何
  用 `lceda-pro invoke` + `eda.pcb_PrimitivePad.getAll()`
  （见 scripts/extract_v2.js），由编辑器加载封装库后展开。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

MIL = 0.0254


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
    components: list[dict] = field(default_factory=list)
    panelize: dict | None = None
    nets: dict[str, int] = field(default_factory=dict)
    #: 焊盘总数（来自 pinSwapInfo），静态无法解析其几何
    declared_pad_count: int = 0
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
                f"静态模式：已解析 {self.resolved_pad_count} 个独立焊盘，"
                f"另有约 {self.unresolved_pad_count} 个器件焊盘因封装库未加载而**未纳入检查**。"
                f"需要完整检查请用 --project 模式（需嘉立创EDA运行中）。"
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


def _copper_layer_ids(recs) -> tuple[int, int]:
    """返回 (top_id, bottom_id)。找不到时退回 (1, 2)。"""
    top = bottom = None
    for h, b in recs:
        if h.get("type") != "LAYER" or not isinstance(b, dict):
            continue
        lt = b.get("layerType")
        lid = b.get("layerId")
        if not isinstance(lid, int):
            continue
        if lt == "TOP":
            top = lid
        elif lt == "BOTTOM":
            bottom = lid
    return (top if top is not None else 1,
            bottom if bottom is not None else 2)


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

    # 格式 1：矩形
    if path_data[0] == "R":
        try:
            x, y, w, h = (float(v) for v in path_data[1:5])
        except (TypeError, ValueError):
            return None
        return (x, y, w, h)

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


def _outline_polygon_from_path(path_data: list) -> list[tuple[float, float]] | None:
    """若板框 path 为非矩形折线多边形，提取其顶点序列（单位 mil）。"""
    if not isinstance(path_data, list) or len(path_data) < 6 or path_data[0] == "R":
        return None
    nums: list[float] = [float(tok) for tok in path_data if isinstance(tok, (int, float))]
    pts = [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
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


def parse_epcb2(path: str | Path) -> StaticResult:
    """静态解析一个 .epcb2。"""
    p = Path(path)
    all_recs = _parse_lines(p.read_text(encoding="utf-8", errors="replace"))
    recs = _main_pcb_records(all_recs)

    oids = _outline_layer_ids(recs)
    top_id, bottom_id = _copper_layer_ids(recs)

    res = StaticResult(board_ok=False)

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
        is_r = isinstance(path_raw, list) and len(path_raw) >= 5 and path_raw[0] == "R"
        cands.append((x * MIL, y * MIL, w * MIL, hh * MIL, poly_mil, is_r))
    if cands:
        x0, y0, w, hh, poly_mil, is_r = max(cands, key=lambda c: c[2] * c[3])
        # EasyEDA Pro 真实 .epcb2 的 ["R", x, y, w, h] 在 Y 向上坐标系下常以左上角为 (x, y)，
        # 即实体 Y 落在 [y - h, y] 而非 [y, y + h]；用主 PCB 走线/过孔/焊盘自动判定方向。
        if is_r and hh > 0:
            sample_ys: list[float] = []
            for h_r, b_r in recs:
                t_r = h_r.get("type")
                if not isinstance(b_r, dict):
                    continue
                if t_r == "LINE" and b_r.get("startY") is not None:
                    sample_ys.append(mil(b_r["startY"]))
                elif t_r in ("VIA", "PAD") and b_r.get("centerY") is not None:
                    sample_ys.append(mil(b_r["centerY"]))
                if len(sample_ys) >= 200:
                    break
            if sample_ys:
                in_up = sum(1 for sy in sample_ys if y0 - 1.0 <= sy <= y0 + hh + 1.0)
                in_down = sum(1 for sy in sample_ys if y0 - hh - 1.0 <= sy <= y0 + 1.0)
                if in_down > in_up:
                    y0 = y0 - hh
        res.board_ok = True
        res.width_mm, res.height_mm = round(w, 4), round(hh, 4)
        res.x0_mm, res.y0_mm = round(x0, 4), round(y0, 4)
        if poly_mil:
            res.outline_mm = [
                [round(px * MIL - x0, 4), round(py * MIL - y0, 4)]
                for px, py in poly_mil
            ]

    def to_world(cx: float, cy: float) -> tuple[float, float]:
        return (mil(cx) - res.x0_mm, mil(cy) - res.y0_mm)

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
        is_tht = isinstance(b.get("hole"), dict) and b.get("hole")
        lid = b.get("layerId")
        res.pads.append({
            "id": str(h.get("id")),
            "net": b.get("netName") or "",
            "x": round(mil(cx) - res.x0_mm, 4),
            "y": round(mil(cy) - res.y0_mm, 4),
            "w": round(mil(w), 4),
            "h": round(mil(hh), 4),
            "shape": "rect",
            "rot": float(b.get("padAngle") or 0),
            "layer": "top" if lid == top_id else "bottom",
            "is_smd": not is_tht,
            "paste": not is_tht,
        })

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
            "net": b.get("netName") or "",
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
        res.tracks.append({
            "id": str(h.get("id")),
            "net": b.get("netName") or "",
            "width": round(mil(w), 4),
            "pts": [[round(mil(x1) - res.x0_mm, 4), round(mil(y1) - res.y0_mm, 4)],
                    [round(mil(x2) - res.x0_mm, 4), round(mil(y2) - res.y0_mm, 4)]],
            "layer": "top" if lid == top_id else "bottom",
        })

    # ---- 器件 + 声明焊盘数 ----
    declared = 0
    for h, b in recs:
        if h.get("type") != "COMPONENT" or not isinstance(b, dict):
            continue
        psi = b.get("pinSwapInfo") or {}
        declared += len(psi)
        dev = ""
        attrs = b.get("attrs") or {}
        raw = attrs.get("DeviceName")
        if isinstance(raw, str):
            try:
                dev = json.loads(raw).get("name", "")
            except json.JSONDecodeError:
                dev = ""
        res.components.append({
            "id": str(h.get("id")),
            "x": round(mil(b.get("x") or 0) - res.x0_mm, 4),
            "y": round(mil(b.get("y") or 0) - res.y0_mm, 4),
            "angle": float(b.get("angle") or 0),
            "device": dev,
            "pads": len(psi),
        })
    res.declared_pad_count = declared

    # ---- 拼板 ----
    for h, b in recs:
        if h.get("type") == "PANELIZE" and isinstance(b, dict):
            res.panelize = b
            break

    # ---- 网络 ----
    for h, b in recs:
        if h.get("type") == "PAD_NET" and isinstance(b, dict):
            net = b.get("padNet")
            if net:
                res.nets[net] = res.nets.get(net, 0) + 1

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
    if stamp_on or min_sp > 1e-6:
        return {
            "is_panel": True,
            "unit_spacing": min_sp,
            "vcut_enabled": False,
        }

    # 无邮票孔、零间距且多行/多列 -> V-CUT 拼板，自动推导单板边缘 V-CUT 切割线
    if rows > 1 or cols > 1:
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
        if isinstance(p.get("vcutTabWidths"), list):
            out["vcut_tab_widths"] = [round(mil(v), 4) for v in p["vcutTabWidths"]]
        return out

    return {"is_panel": True, "vcut_enabled": False}


def to_geometry_dict(res: StaticResult) -> dict:
    """转成 dfm_agent 能吃的 extracted.json 结构。"""
    layers = ["L1", "L2"]
    board_dict = {
        "width": res.width_mm,
        "height": res.height_mm,
        "layer_stack": layers,
        **_extract_panel_board_fields(res),
        **({"outline": res.outline_mm} if res.outline_mm else {}),
    }
    return {
        "_comment": "静态解析（未加载封装库，器件焊盘未包含）",
        "board": board_dict,
        "pads": res.pads,
        "vias": res.vias,
        "tracks": res.tracks,
        "silks": [],
        "nets": res.nets,
    }
