"""几何提取器：.eprj3 工程 -> Geometry。

两级策略（对应方案中的风险兜底）：
  Level 1  lceda-pro CLI 的 Source API（需要装了嘉立创EDA专业版桌面客户端）
  Level 2  离线 JSON 快照（extracted.json）—— 单测、CI、无客户端环境可用

两级的产物完全一致，规则引擎不关心数据从哪来。
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .models import Board, Geometry, Pad, Point, Silkscreen, Track, Via, Zone, is_copper_layer


class ExtractError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# Level 1: lceda-pro CLI
# --------------------------------------------------------------------------
class LcedaCli:
    """嘉立创EDA专业版 CLI 的薄封装。

    命令发现策略：一切以本机 `--help` 为准，不假设命令名。
    见 https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md
    """

    CANDIDATES = ("lceda-pro", "easyeda-pro")

    def __init__(self, exe: str | None = None, timeout: int = 120) -> None:
        self.exe = exe or self._detect()
        self.timeout = timeout

    @classmethod
    def _detect(cls) -> str:
        for name in cls.CANDIDATES:
            path = shutil.which(name)
            if path:
                return path
        raise ExtractError(
            "未找到 lceda-pro / easyeda-pro。\n"
            "请安装嘉立创EDA专业版桌面客户端 v4.1.118+（浏览器版没有 CLI）：\n"
            "  https://lceda.cn/page/download\n"
            "或使用离线快照：--geometry path/to/extracted.json"
        )

    def available(self) -> bool:
        try:
            self._detect()
            return True
        except ExtractError:
            return False

    def run(self, *args: str) -> dict[str, Any]:
        cmd = [self.exe, *args]
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=self.timeout, encoding="utf-8", errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise ExtractError(f"CLI 超时（{self.timeout}s）: {' '.join(cmd)}") from exc
        except OSError as exc:
            raise ExtractError(f"CLI 无法执行: {exc}") from exc

        if proc.returncode != 0:
            raise ExtractError(
                f"CLI 返回 {proc.returncode}: {' '.join(cmd)}\n"
                f"stderr: {proc.stderr.strip()[:800]}"
            )
        out = proc.stdout.strip()
        if not out:
            return {"ok": True, "raw": ""}
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"ok": True, "raw": out}

    def doctor(self) -> dict[str, Any]:
        return _unwrap(self.run("doctor"))

    def open_project(self, project: Path) -> str:
        """打开工程，返回 session id。"""
        payload = _unwrap(self.run("open", "--path", str(project)))
        sid = _find_session_id(payload)
        if sid is None:
            raise ExtractError(f"open 未返回 session id: {str(payload)[:400]}")
        return sid

    def invoke(self, session: str, code: str, timeout_ms: int = 120_000) -> Any:
        """在编辑器内执行 JS，返回 value。"""
        payload = self.run(
            "invoke", "--session", str(session), "--code", code,
            "--ext-uuid", "eda", "--timeout", str(timeout_ms),
        )
        return _unwrap(payload)

    def wait_for_project(self, session: str, timeout_s: float = 30.0) -> dict[str, Any]:
        """等待工程树加载到至少有一个带 PCB 的 Board。"""
        deadline = time.time() + timeout_s
        last: Any = None
        while time.time() < deadline:
            last = self.invoke(
                session,
                "const p = await eda.dmt_Project.getCurrentProjectInfo(); "
                "return p ? {name: p.name, data: p.data || []} : null;",
                timeout_ms=15_000,
            )
            if isinstance(last, dict):
                for d in last.get("data") or []:
                    if d.get("itemType") == "Board" and d.get("pcb"):
                        return last
            time.sleep(0.5)
        raise ExtractError(
            f"工程加载超时（{timeout_s:.0f}s）：未找到带 PCB 的 Board。"
            f"最后状态: {str(last)[:400]}"
        )

    def close_session(self, session: str | None = None) -> dict[str, Any]:
        args = ["session", "close"]
        if session:
            args += ["--session", str(session)]
        args.append("--destroy")
        return _unwrap(self.run(*args))


# --------------------------------------------------------------------------
# 归一化：把各种来源的 dict 转成 Geometry
# --------------------------------------------------------------------------
def from_dict(data: dict[str, Any]) -> Geometry:
    """从归一化 JSON 构造 Geometry。

    接受的最小结构：
    {
      "board": {"width":..,"height":..,"layer_stack":[..],"is_panel":..,"vcut_enabled":..},
      "pads":  [{"id","net","x","y","w","h","shape","rot","layer","is_smd","paste"}],
      "vias":  [{"id","net","x","y","drill","pad"}],
      "tracks":[{"id","net","width","pts":[[x,y],..],"layer"}],
      "silks": [{"id","x","y","w","h","layer"}],
      "nets":  {"GND": 12, ...}
    }
    """
    b = data.get("board") or {}
    try:
        board = Board(
            width=float(b["width"]),
            height=float(b["height"]),
            layer_stack=list(b.get("layer_stack") or ["L1", "L4"]),
            is_panel=bool(b.get("is_panel", False)),
            vcut_enabled=bool(b.get("vcut_enabled", False)),
            outline=[Point(float(pt[0]), float(pt[1])) for pt in b["outline"]]
            if b.get("outline") else None,
        )
    except KeyError as exc:
        raise ExtractError(f"board 缺少必需字段: {exc}") from exc

    # 可选扩展（拼板 / V-CUT 规则用）
    for attr in ("unit_spacing", "vcut_lines", "vcut_tab_widths"):
        if attr in b:
            setattr(board, attr, b[attr])
    if "vcut_panel_mm" in b:
        size = b["vcut_panel_mm"]
        if (not isinstance(size, (list, tuple)) or len(size) != 2
                or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0
                       for v in size)
                or size[0] < board.width or size[1] < board.height):
            raise ExtractError("vcut_panel_mm 必须为不小于单板的有效拼板宽高")
        board.vcut_panel_mm = tuple(size)

    pads = [
        Pad(
            id=str(p["id"]), net=str(p.get("net", "")),
            x=float(p["x"]), y=float(p["y"]),
            w=float(p["w"]), h=float(p["h"]),
            shape=str(p.get("shape", "rect")),
            rot=float(p.get("rot", 0.0)),
            layer=str(p.get("layer", "top")),
            is_smd=bool(p.get("is_smd", True)),
            paste=bool(p.get("paste", True)),
            points=[Point(float(pt[0]), float(pt[1])) for pt in p["points"]]
            if p.get("points") else None,
            paste_ratio=float(p["paste_ratio"]) if "paste_ratio" in p else None,
            hole_diameter=float(p["hole_diameter"]) if p.get("hole_diameter") is not None else None,
            hole_length=float(p["hole_length"]) if p.get("hole_length") is not None else None,
            hole_angle=float(p.get("hole_angle") or 0.0),
            plated=bool(p.get("plated", True)),
            plating_unknown=bool(p.get("plating_unknown", False)),
            component=str(p.get("component") or ""),
        )
        for p in (data.get("pads") or [])
    ]

    vias = [
        Via(
            id=str(v["id"]), net=str(v.get("net", "")),
            x=float(v["x"]), y=float(v["y"]),
            drill=float(v["drill"]), pad=float(v["pad"]),
        )
        for v in (data.get("vias") or [])
    ]

    tracks = [
        Track(
            id=str(t["id"]), net=str(t.get("net", "")),
            width=float(t["width"]),
            pts=[Point(float(pt[0]), float(pt[1])) for pt in t["pts"]],
            layer=str(t.get("layer", "top")),
        )
        for t in (data.get("tracks") or [])
    ]

    zones = [
        Zone(
            id=str(z["id"]),
            net=str(z.get("net") or ""),
            layer=str(z.get("layer") or "top"),
            pts=[Point(float(pt[0]), float(pt[1])) for pt in z.get("pts", [])],
            holes=[
                [Point(float(pt[0]), float(pt[1])) for pt in hole]
                for hole in (z.get("holes") or [])
                if len(hole) >= 3
            ],
            is_pour=bool(z.get("is_pour", True)),
        )
        for z in data.get("zones", [])
        if len(z.get("pts") or []) >= 3
    ]
    silks = [
        Silkscreen(
            id=str(s["id"]),
            x=float(s["x"]), y=float(s["y"]),
            w=float(s["w"]), h=float(s["h"]),
            layer=str(s.get("layer", "top_silk")),
            pts=[Point(float(pt[0]), float(pt[1])) for pt in s["pts"]]
            if s.get("pts") else None,
            stroke=float(s.get("stroke", 0.20)),
            is_text=bool(s.get("is_text", False)),
        )
        for s in (data.get("silks") or [])
    ]

    nets = {str(k): int(v) for k, v in (data.get("nets") or {}).items()}

    return Geometry(board=board, pads=pads, vias=vias,
                    tracks=tracks, silks=silks, zones=zones, nets=nets)


def from_json_file(path: str | Path) -> Geometry:
    p = Path(path)
    if not p.exists():
        raise ExtractError(f"几何快照不存在: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ExtractError(f"几何快照不是合法 JSON: {p}\n{exc}") from exc
    return from_dict(data)


# 真实提取脚本：在编辑器内执行，返回原始 mil 数据。
_EXTRACT_JS = r"""
const project = await eda.dmt_Project.getCurrentProjectInfo();
const boardItem = (project.data || []).find(d => d.itemType === 'Board');
const pcbUuid = boardItem && boardItem.pcb && boardItem.pcb.uuid;
if (!pcbUuid) throw new Error('当前工程没有 PCB 文档');
await eda.dmt_EditorControl.openDocument(pcbUuid);
const waitAll = async (fn, tries = 120, delay = 500) => {
  for (let i = 0; i < tries; i++) {
    try {
      const v = await fn();
      if (v && v.length) return v;
    } catch (e) { /* 文档尚未就绪，继续等 */ }
    await new Promise(r => setTimeout(r, delay));
  }
  try { return await fn(); } catch (e) { return null; }
};
const pads = await waitAll(() => eda.pcb_PrimitivePad.getAll());
const vias = await waitAll(() => eda.pcb_PrimitiveVia.getAll());
const lines = await waitAll(() => eda.pcb_PrimitiveLine.getAll());
if (!pads || !vias || !lines) throw new Error('PCB 图元未就绪');
const boardInfo = await eda.dmt_Board.getCurrentBoardInfo();

// 权威网络映射：Pad.getState_Net() 对 SMT 焊盘常返回 undefined（官方 DFM 扩展注释），
// 走 pcb_Net.getAllNetsName + getAllPrimitivesByNet 建 primitiveId -> netName。
const netById = new Map();
try {
  const netNames = await eda.pcb_Net.getAllNetsName();
  const settled = await Promise.allSettled(
    netNames.map(name => eda.pcb_Net.getAllPrimitivesByNet(name).then(prims => ({ name, prims })))
  );
  for (const r of settled) {
    if (r.status !== 'fulfilled' || !r.value || !Array.isArray(r.value.prims)) continue;
    for (const prim of r.value.prims) {
      const id = (prim && prim.getState_PrimitiveId && prim.getState_PrimitiveId()) || (prim && prim.primitiveId) || '';
      if (id) netById.set(id, r.value.name);
    }
  }
} catch (e) { /* 退化为 getState_Net */ }
const netOf = (o) => {
  const id = (o.getState_PrimitiveId && o.getState_PrimitiveId()) || '';
  return netById.get(id) || (o.getState_Net && o.getState_Net()) || '';
};

// 板框：取所有折线里 bbox 最大的一条（通常是板框层）
const polys = await eda.pcb_PrimitivePolyline.getAll();
let outline = null;
for (const p of polys) {
  const id = p.getState_PrimitiveId();
  const b = await eda.pcb_Primitive.getPrimitivesBBox([id]);
  if (!b) continue;
  const area = (b.maxX - b.minX) * (b.maxY - b.minY);
  if (!outline || area > outline.area) {
    outline = {area, bbox: b, poly: p.getState_Polygon(), width: p.getState_LineWidth(), layer: p.getState_Layer()};
  }
}

const safe = (fn, fallback = null) => {
  try { return fn(); } catch (e) { return fallback; }
};
return {
  unit: "mil",
  board: boardInfo,
  outline: outline,
  pads: pads.map(p => ({
    id: safe(() => p.getState_PrimitiveId()),
    net: netOf(p),
    x: safe(() => p.getState_X()),
    y: safe(() => p.getState_Y()),
    rot: safe(() => p.getState_Rotation()),
    pad: safe(() => p.getState_Pad()),
    layer: safe(() => p.getState_Layer()),
    hole: safe(() => p.getState_Hole()),
    plated: safe(() => p.getState_Plated()),
    component: safe(() => p.getState_ComponentPrimitiveId() || ""),
    padNumber: safe(() => p.getState_PadNumber()),
  })),
  vias: vias.map(v => ({
    id: safe(() => v.getState_PrimitiveId()),
    net: netOf(v),
    x: safe(() => v.getState_X()),
    y: safe(() => v.getState_Y()),
    drill: safe(() => v.getState_HoleDiameter()),
    pad: safe(() => v.getState_Diameter()),
  })),
  lines: lines.map(l => ({
    id: safe(() => l.getState_PrimitiveId()),
    net: netOf(l),
    layer: safe(() => l.getState_Layer()),
    x1: safe(() => l.getState_StartX()),
    y1: safe(() => l.getState_StartY()),
    x2: safe(() => l.getState_EndX()),
    y2: safe(() => l.getState_EndY()),
    width: safe(() => l.getState_LineWidth()),
  })),
};
"""


def _unwrap(payload: Any) -> Any:
    if isinstance(payload, dict) and "value" in payload:
        return payload["value"]
    return payload


def _find_session_id(payload: Any) -> str | None:
    if isinstance(payload, (str, int)):
        return str(payload)
    if isinstance(payload, dict):
        for key in ("sessionId", "session_id", "session", "id"):
            if key in payload and payload[key] is not None:
                return str(payload[key])
        for v in payload.values():
            sid = _find_session_id(v)
            if sid is not None:
                return sid
    return None


def _pick_number(d: Any, keys: tuple[str, ...], default: float = 0.0) -> float:
    if not isinstance(d, dict):
        return default
    for k in keys:
        if k in d and isinstance(d[k], (int, float)):
            return float(d[k])
    return default


def _bbox_of_raw(data: dict[str, Any]) -> tuple[float, float]:
    """板框兜底：用焊盘/过孔/走线的包围盒 + 2mm 边距。"""
    xs: list[float] = []
    ys: list[float] = []
    mil = 0.0254
    for p in data.get("pads", []):
        if isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float)):
            xs.append(float(p["x"]) * mil)
            ys.append(float(p["y"]) * mil)
    for v in data.get("vias", []):
        if isinstance(v.get("x"), (int, float)) and isinstance(v.get("y"), (int, float)):
            xs.append(float(v["x"]) * mil)
            ys.append(float(v["y"]) * mil)
    for l in data.get("lines", []):
        for kx, ky in (("x1", "y1"), ("x2", "y2")):
            if isinstance(l.get(kx), (int, float)) and isinstance(l.get(ky), (int, float)):
                xs.append(float(l[kx]) * mil)
                ys.append(float(l[ky]) * mil)
    if not xs or not ys:
        return 50.0, 40.0
    return max(xs) + 2.0, max(ys) + 2.0


KNOWN_PAD_SHAPES = {
    "rect", "rectangle", "square", "circle", "ellipse",
    "oval", "obround", "capsule", "polygon",
}


def _parse_pad_shape(raw: Any) -> tuple[str, float, float, list[Point] | None, bool]:
    """把 getState_Pad() 的返回值转成 (shape, w, h, points, unknown)。单位 mil。

    EasyEDA Pro 的 tag 实测有 RECT / OVAL / ELLIPSE / POLYGON；OVAL 是
    长圆形（obround），必须走胶囊分支，否则会被当成兜底方块，导致相邻
    细长焊盘假性重叠。未知 tag 保留 24×24 mil 兜底尺寸以防崩溃，但把
    unknown 标记出来，由 Geometry 统计进 geometry_stats["unknown_pad_shapes"]。
    """
    if isinstance(raw, dict):
        shape = str(raw.get("shape") or raw.get("type") or "rect").lower()
        unknown = shape not in KNOWN_PAD_SHAPES
        w = _pick_number(raw, ("w", "width", "x", "diameter"), 24.0)
        h = _pick_number(raw, ("h", "height", "y", "diameter"), 24.0)
        pts = raw.get("points")
        points = [Point(float(p[0]), float(p[1])) for p in pts] if pts else None
        if shape in ("oval", "obround", "capsule"):
            return ("circle" if abs(w - h) < 1e-6 else "obround", w, h, None, False)
        return (
            "circle" if shape in ("ellipse", "circle") and abs(w - h) < 1e-6 else shape,
            w, h, points, unknown,
        )
    if isinstance(raw, (list, tuple)) and raw:
        tag = str(raw[0]).upper()
        if tag in ("ELLIPSE", "CIRCLE", "OVAL", "OBROUND", "ROUND", "CAPSULE") and len(raw) >= 3:
            w, h = float(raw[1]), float(raw[2])
            return ("circle" if abs(w - h) < 1e-6 else "obround", w, h, None, False)
        if tag in ("RECT", "RECTANGLE", "SQUARE") and len(raw) >= 3:
            return ("rect", float(raw[1]), float(raw[2]), None, False)
        if tag in ("POLYGON",) and len(raw) >= 2 and isinstance(raw[1], (list, tuple)):
            pts = [Point(float(p[0]), float(p[1])) for p in raw[1]]
            xs, ys = [p.x for p in pts], [p.y for p in pts]
            return ("polygon", max(xs) - min(xs), max(ys) - min(ys), pts, False)
    return ("rect", 24.0, 24.0, None, True)


def _outline_mm(data: dict[str, Any]) -> tuple[float, float, float, float]:
    """返回 (board_w, board_h, origin_x, origin_y)，单位 mm。

    outline.bbox 是含线宽的包围盒；outline.poly 是 getState_Polygon() 的原始值。
    对 "R" 矩形板框，用 poly 的 w/h 作为精确板尺寸，用 bbox + 线宽/2 作为原点。
    """
    mil = 0.0254
    board_raw = data.get("board") or {}
    bw = _pick_number(board_raw, ("width", "boardWidth", "w", "x")) * mil
    bh = _pick_number(board_raw, ("height", "boardHeight", "h", "y")) * mil
    if bw > 0 and bh > 0:
        return bw, bh, 0.0, 0.0

    outline = data.get("outline")
    if isinstance(outline, dict):
        b = outline.get("bbox") or {}
        poly = (outline.get("poly") or {}).get("polygon")
        lw = float(outline.get("width") or 0.0)
        if isinstance(poly, (list, tuple)) and len(poly) >= 5 and str(poly[0]).upper() == "R":
            bw = float(poly[3]) * mil
            bh = float(poly[4]) * mil
            ox = (float(b.get("minX", 0.0)) + lw / 2.0) * mil
            oy = (float(b.get("minY", 0.0)) + lw / 2.0) * mil
            return bw, bh, ox, oy
        if b:
            x0, y0 = float(b.get("minX", 0.0)), float(b.get("minY", 0.0))
            x1, y1 = float(b.get("maxX", 0.0)), float(b.get("maxY", 0.0))
            return (x1 - x0) * mil, (y1 - y0) * mil, x0 * mil, y0 * mil

    # 兜底：焊盘/过孔/走线包围盒 + 2mm 边距
    bw, bh = _bbox_of_raw(data)
    return bw, bh, 0.0, 0.0




def _build_layer_map(raw_layers: Any) -> dict[str, str]:
    """优先从显式 LAYER 定义表构建 id/name -> 语义层名映射，避免猜测数字层号。"""
    lmap: dict[str, str] = {}
    if not isinstance(raw_layers, list):
        return lmap
    for item in raw_layers:
        if not isinstance(item, dict):
            continue
        lid = item.get("id") if item.get("id") is not None else item.get("layerId")
        ltype = str(item.get("type") or item.get("layerType") or item.get("name") or "").strip().upper()
        if lid is None or not ltype:
            continue
        key = str(lid).strip().lower()
        if ltype in ("TOP", "TOP_LAYER", "TOPLAYER"):
            lmap[key] = "top"
        elif ltype in ("BOTTOM", "BOTTOM_LAYER", "BOTTOMLAYER"):
            lmap[key] = "bottom"
        elif ltype in ("MULTI", "MULTI_LAYER", "MULTILAYER"):
            lmap[key] = "through"
        elif ltype in ("TOP_SILK", "TOPSILK", "TOP_SILKSCREEN"):
            lmap[key] = "top_silk"
        elif ltype in ("BOTTOM_SILK", "BOTTOMSILK", "BOTTOM_SILKSCREEN"):
            lmap[key] = "bottom_silk"
        elif ltype in ("OUTLINE", "BOARD_OUTLINE"):
            lmap[key] = "outline"
        elif ltype in ("SUBSTRATE",):
            lmap[key] = "substrate"
        elif ltype in ("SIGNAL", "PLANE", "INNER"):
            lmap[key] = f"inner_{lid}"
        else:
            lmap[key] = f"non_copper_{ltype.lower()}"
    return lmap


def _normalize_lceda_layer(
    raw_layer: Any,
    *,
    has_hole: bool = False,
    layer_map: dict[str, str] | None = None,
) -> str:
    """将 EasyEDA Pro 层号/官方别名归一化为标准层名（优先查 LAYER 定义表，再按官方别名/标准号回退）。"""
    if raw_layer is None:
        return "through" if has_hole else "top"
    s = str(raw_layer).strip().lower()
    if layer_map and s in layer_map:
        return layer_map[s]
    c = "".join(ch for ch in s if ch.isalnum())
    if c in ("0", "1", "top", "toplayer", "l1"):
        return "top"
    if c in ("2", "bottom", "bottomlayer", "l2"):
        return "bottom"
    if c in ("3", "topsilk", "topsilkscreen"):
        return "top_silk"
    if c in ("4", "bottomsilk", "bottomsilkscreen"):
        return "bottom_silk"
    if c in ("5", "topsoldermask"):
        return "top_solder_mask"
    if c in ("6", "bottomsoldermask"):
        return "bottom_solder_mask"
    if c in ("7", "toppastemask"):
        return "top_paste_mask"
    if c in ("8", "bottompastemask"):
        return "bottom_paste_mask"
    if c in ("9", "topassembly"):
        return "top_assembly"
    if c in ("10", "bottomassembly"):
        return "bottom_assembly"
    if c in ("11", "outline", "boardoutline"):
        return "outline"
    if c in ("12", "99", "multi", "multilayer", "through", "all", "pth"):
        return "through"
    if c in ("13", "document", "doc"):
        return "document"
    if c in ("14", "mechanical", "mech"):
        return "mechanical"
    if c in ("50", "substrate"):
        return "substrate"
    if c.isdigit():
        n = int(c)
        if 15 <= n <= 46:
            return f"inner_{n}"
        return f"non_copper_{n}"
    return s


def _parse_lceda_hole_mm(raw_hole: Any, mil: float = 0.0254) -> tuple[float | None, float | None]:
    """解析 getState_Hole() 返回的孔/槽孔尺寸（mil -> mm）。"""
    if not raw_hole:
        return (None, None)
    if isinstance(raw_hole, (int, float)) and float(raw_hole) > 0:
        return (round(float(raw_hole) * mil, 4), None)
    if isinstance(raw_hole, dict):
        d = raw_hole.get("diameter") or raw_hole.get("width") or raw_hole.get("holeDiameter")
        l = raw_hole.get("length") or raw_hole.get("height") or raw_hole.get("holeLength")
        hd = round(float(d) * mil, 4) if isinstance(d, (int, float)) and float(d) > 0 else None
        hl = round(float(l) * mil, 4) if isinstance(l, (int, float)) and float(l) > 0 else None
        if hd is not None and hl is not None and hl < hd:
            hd, hl = hl, hd
        return (hd, hl)
    if isinstance(raw_hole, (list, tuple)):
        nums = [float(x) for x in raw_hole if isinstance(x, (int, float)) and float(x) > 0]
        if len(nums) == 1:
            return (round(nums[0] * mil, 4), None)
        if len(nums) >= 2:
            d_mm, l_mm = round(min(nums[0], nums[1]) * mil, 4), round(max(nums[0], nums[1]) * mil, 4)
            return (d_mm, l_mm if l_mm > d_mm + 1e-4 else None)
    return (None, None)


def from_lceda_payload(data: dict[str, Any]) -> Geometry:
    """把 `_EXTRACT_JS` 的原始 mil 输出转成 mm Geometry（含层号归一化与插件孔/槽孔提取）。"""
    mil = 0.0254
    bw, bh, ox, oy = _outline_mm(data)
    layer_map = _build_layer_map(data.get("layers"))

    pads: list[Pad] = []
    unknown_shapes = 0
    for raw in data.get("pads", []):
        shape, w, h, pts, unknown = _parse_pad_shape(raw.get("pad"))
        if unknown:
            unknown_shapes += 1
        hole_d, hole_l = _parse_lceda_hole_mm(raw.get("hole"), mil=mil)
        raw_hole = raw.get("hole")
        raw_plated = raw.get("plated")
        pad_type_u = str(raw.get("padType") or "").upper()
        hole_plated = raw_hole.get("plated") if isinstance(raw_hole, dict) else None
        if raw_plated is False or pad_type_u == "NPTH" or hole_plated is False:
            is_plated = False
            plating_unknown = False
        elif raw_plated is True or pad_type_u == "PTH" or hole_plated is True:
            is_plated = True
            plating_unknown = False
        elif hole_d is not None:
            is_plated = True
            plating_unknown = True
        else:
            is_plated = True
            plating_unknown = False
        norm_layer = _normalize_lceda_layer(raw.get("layer"), has_hole=(hole_d is not None), layer_map=layer_map)
        is_through = (norm_layer == "through") or (hole_d is not None)
        pads.append(Pad(
            id=str(raw.get("id") or f"P{len(pads)}"),
            net=str(raw.get("net") or ""),
            x=float(raw.get("x") or 0.0) * mil - ox,
            y=float(raw.get("y") or 0.0) * mil - oy,
            w=w * mil, h=h * mil,
            shape=shape, rot=float(raw.get("rot") or 0.0),
            layer=norm_layer,
            is_smd=not is_through,
            paste=not is_through,
            hole_diameter=hole_d,
            hole_length=hole_l,
            plated=is_plated,
            plating_unknown=plating_unknown,
            component=str(raw.get("component") or ""),
            points=[Point(p.x * mil - ox, p.y * mil - oy) for p in pts] if pts else None,
        ))

    vias: list[Via] = []
    for raw in data.get("vias", []):
        vias.append(Via(
            id=str(raw.get("id") or f"V{len(vias)}"),
            net=str(raw.get("net") or ""),
            x=float(raw.get("x") or 0.0) * mil - ox,
            y=float(raw.get("y") or 0.0) * mil - oy,
            drill=float(raw.get("drill") or 0.0) * mil,
            pad=float(raw.get("pad") or 0.0) * mil,
        ))

    tracks: list[Track] = []
    silks: list[Silkscreen] = []
    for raw in data.get("lines", []):
        x1 = float(raw.get("x1") or 0.0) * mil - ox
        y1 = float(raw.get("y1") or 0.0) * mil - oy
        x2 = float(raw.get("x2") or 0.0) * mil - ox
        y2 = float(raw.get("y2") or 0.0) * mil - oy
        if abs(x1 - x2) < 1e-9 and abs(y1 - y2) < 1e-9:
            continue
        norm_layer = _normalize_lceda_layer(raw.get("layer"), layer_map=layer_map)
        lw_mm = float(raw.get("width") or 0.0) * mil
        if norm_layer in ("top_silk", "bottom_silk"):
            silks.append(Silkscreen(
                id=str(raw.get("id") or f"S{len(silks)}"),
                x=min(x1, x2),
                y=min(y1, y2),
                w=abs(x2 - x1),
                h=abs(y2 - y1),
                layer=norm_layer,
                pts=[Point(x1, y1), Point(x2, y2)],
                stroke=lw_mm if lw_mm > 0 else 0.15,
            ))
            continue
        if not is_copper_layer(norm_layer):
            continue  # 板框层(11)/机械层(14)/文档层(13)/阻焊/钢网不进入铜走线
        tracks.append(Track(
            id=str(raw.get("id") or f"T{len(tracks)}"),
            net=str(raw.get("net") or ""),
            width=lw_mm,
            pts=[Point(x1, y1), Point(x2, y2)],
            layer=norm_layer,
        ))

    for raw in data.get("silks", []):
        slayer = _normalize_lceda_layer(raw.get("layer") or "top_silk")
        if slayer not in ("top_silk", "bottom_silk"):
            slayer = "top_silk"
        silks.append(Silkscreen(
            id=str(raw.get("id") or f"S{len(silks)}"),
            x=float(raw.get("x") or 0.0) * mil - ox,
            y=float(raw.get("y") or 0.0) * mil - oy,
            w=float(raw.get("w") or 0.0) * mil,
            h=float(raw.get("h") or 0.0) * mil,
            layer=slayer,
            pts=[Point(float(pt[0]) * mil - ox, float(pt[1]) * mil - oy) for pt in raw["pts"]]
            if raw.get("pts") else None,
            stroke=float(raw.get("stroke") or 0.0) * mil or 0.15,
        ))

    # 动态推导真实层栈，避免 4/6 层板被硬编码成 2 层
    board_raw = data.get("board") or {}
    raw_stack = board_raw.get("layer_stack") if isinstance(board_raw, dict) else None
    if isinstance(raw_stack, list) and len(raw_stack) >= 2:
        layer_stack = [str(x) for x in raw_stack]
    else:
        inner_layers = sorted(
            {obj.layer for obj in (*pads, *tracks) if obj.layer.startswith("inner_")},
            key=lambda name: (int(name.split("_", 1)[1]) if name.split("_", 1)[1].isdigit() else 999, name),
        )
        total_layers = 2 + len(inner_layers)
        layer_stack = [f"L{i}" for i in range(1, total_layers + 1)]

    nets: dict[str, int] = {}
    for obj in (*pads, *vias, *tracks):
        net_name = (obj.net or "").strip()
        if net_name:
            nets[net_name] = nets.get(net_name, 0) + 1

    return Geometry(
        board=Board(width=bw, height=bh, layer_stack=layer_stack),
        pads=pads, vias=vias, tracks=tracks, silks=silks, nets=nets,
        unknown_pad_shapes=unknown_shapes,
        canvas_origin_mil=(ox / mil, oy / mil),
    )


def from_project(project: str | Path, cli: LcedaCli | None = None) -> Geometry:
    """从 .eprj3 工程提取几何（Level 1：lceda-pro invoke + eda.* API）。"""
    p = Path(project)
    if not p.exists():
        raise ExtractError(f"工程路径不存在: {p}")

    cli = cli or LcedaCli()
    try:
        doctor = cli.doctor()
    except ExtractError as exc:
        raise ExtractError(
            f"CLI 自检失败，无法连接编辑器。\n{exc}\n"
            "请先打开嘉立创EDA专业版，或运行 `lceda-pro open`。"
        ) from exc

    connected = doctor.get("connected") if isinstance(doctor, dict) else None
    if connected is False:
        raise ExtractError(
            "CLI 报告 connected:false。请先打开嘉立创EDA专业版客户端后重试。"
        )

    sid = cli.open_project(p)
    try:
        cli.wait_for_project(sid)
        payload = cli.invoke(sid, _EXTRACT_JS)
    finally:
        try:
            cli.close_session(sid)
        except ExtractError:
            pass

    if not isinstance(payload, dict) or "pads" not in payload:
        raise ExtractError(f"CLI 返回结构不含 pads 字段: {str(payload)[:400]}")
    return from_lceda_payload(payload)


def _epcb2_candidates(p: Path) -> list[Path]:
    """显式指定子板时只读该文件。工程优先选 pcb/ 中按路径排序的子板。"""
    if not p.exists():
        return []
    if p.is_file() and p.suffix.lower() == ".epcb2":
        return [p]
    root = p.parent if p.is_file() else p
    pcb_dir = root / "pcb"
    return sorted(root.rglob("*.epcb2"), key=lambda f: (pcb_dir not in f.parents, f))


def load_board_size(
    project: str | Path | None = None,
    snapshot: str | Path | None = None,
    exe: str | None = None,
) -> tuple[float, float, str]:
    """只要板框尺寸时的快速路径。

    优先静态解析 .epcb2（毫秒级，不需要编辑器），
    失败再退回 CLI（慢但完整）。

    Returns:
        (width_mm, height_mm, source)  source 为 "static" / "cli" / "snapshot"
    """
    if snapshot:
        sp = Path(snapshot)
        if sp.is_dir() or sp.suffix.lower() in (".epcb2", ".eprj3"):
            project = snapshot
        else:
            geo = from_json_file(snapshot)
            return geo.board.width, geo.board.height, "snapshot"

    if project:
        from .epcb2 import parse_epcb2

        p = Path(project)
        for f in _epcb2_candidates(p):
            try:
                res = parse_epcb2(f)
            except Exception:
                continue
            if res.board_ok and res.width_mm > 0 and res.height_mm > 0:
                return res.width_mm, res.height_mm, "static"

        # 静态失败 -> CLI
        geo = from_project(project, LcedaCli(exe=exe) if exe else None)
        return geo.board.width, geo.board.height, "cli"

    raise ExtractError("必须提供 --project 或 --geometry 之一")


def _load_geometry_offline_epcb2(project: str | Path) -> tuple[Geometry, Path] | None:
    """无客户端时自动从 .epcb2 或 .eprj3 工程目录离线解析完整几何。"""
    from .epcb2 import MM_PER_MIL, parse_epcb2, to_geometry_dict

    fallback_geo: tuple[Geometry, Path] | None = None
    for f in _epcb2_candidates(Path(project)):
        try:
            res = parse_epcb2(f)
            geo = from_dict(to_geometry_dict(res))
            geo.source_epcb2 = f
        except Exception:
            continue
        if res.board_ok and res.width_mm > 0 and res.height_mm > 0:
            dx, dy = res.origin_shift_mm or (0.0, 0.0)
            geo.canvas_origin_mil = ((res.x0_mm - dx) / MM_PER_MIL, (res.y0_mm - dy) / MM_PER_MIL)
            return geo, f
        if fallback_geo is None:
            fallback_geo = (geo, f)
    return fallback_geo


def require_scan_input(geo: Geometry) -> None:
    """拒绝将解析兜底或空快照报告为零违例，按外形求解的入口不受影响。"""
    if not all(math.isfinite(d) and d > 0 for d in (geo.board.width, geo.board.height)):
        raise ExtractError("无法识别有效板框，请核对工程并指定已保存的目标 .epcb2 或几何快照")
    if not any((geo.pads, geo.vias, geo.tracks, geo.zones, geo.silks,
                geo.board.vcut_enabled, getattr(geo.board, "unit_spacing", None) is not None)):
        raise ExtractError("未读到可检查的图元或拼板信息，请核对所选子板及导出内容")


def load_geometry(
    project: str | Path | None = None,
    snapshot: str | Path | None = None,
    exe: str | None = None,
) -> Geometry:
    """统一入口：优先离线快照（自动兼容 .json / .epcb2 / .eprj3）；--project 在无客户端时自动降级离线解析 .epcb2。"""
    if snapshot:
        sp = Path(snapshot)
        if sp.is_dir() or sp.suffix.lower() in (".epcb2", ".eprj3"):
            offline = _load_geometry_offline_epcb2(sp)
            if offline is not None:
                return offline[0]
            if sp.suffix.lower() == ".eprj3" or sp.is_dir():
                return from_project(sp, LcedaCli(exe=exe) if exe else None)
            raise ExtractError(f"离线解析工程文件失败: {sp}")
        return from_json_file(snapshot)
    if project:
        p = Path(project)
        if p.is_file() and p.suffix.lower() == ".epcb2":
            offline = _load_geometry_offline_epcb2(p)
            if offline is not None:
                return offline[0]
            raise ExtractError(f"离线解析 .epcb2 失败: {p}")
        try:
            return from_project(project, LcedaCli(exe=exe) if exe else None)
        except ExtractError as cli_exc:
            offline = _load_geometry_offline_epcb2(project)
            if offline is not None:
                import sys
                geo, epcb_file = offline
                print(
                    f"[离线回退] 未检测到可用 lceda-pro 客户端，已自动离线解析 {epcb_file.name}",
                    file=sys.stderr,
                )
                return geo
            raise cli_exc
    raise ExtractError("必须提供 --project 或 --geometry 之一")
