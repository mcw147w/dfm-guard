"""数据模型：几何中间表示 + 违例 + 修复动作。

设计原则：
  1. 所有几何量单位统一 mm，坐标原点为板框左下角。
  2. 每个对象带稳定 ID，违例与修复都引用 ID，保证可追溯。
  3. 不依赖 lceda-pro，可离线单测（extractor 负责从 CLI 填充）。
"""

from __future__ import annotations

import hashlib
import json
import math

SCHEMA_VERSION = "1.0.0"
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------
# 严重级
# --------------------------------------------------------------------------
class Severity(str, Enum):
    MORTAL = "fatal"   # 会报废 / 被板厂拒单
    COST = "cost"      # 能做但加价 / 良率下降
    DELAY = "delay"    # 需人工确认，拖工期

    @classmethod
    def parse(cls, raw: str) -> "Severity":
        v = str(raw).strip().lower()
        if v in ("fatal", "mortal", "critical"):
            return cls.MORTAL
        if v in ("cost", "warning", "warn"):
            return cls.COST
        if v in ("delay", "info"):
            return cls.DELAY
        raise ValueError(f"未知严重级: {raw!r}")


# --------------------------------------------------------------------------
# 几何基元
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Point:
    x: float
    y: float

    def dist(self, other: "Point") -> float:
        return math.hypot(self.x - other.x, self.y - other.y)


@dataclass
class Pad:
    """焊盘。x/y 为焊盘中心，w/h 为尺寸，rot 为旋转角（度）。"""
    id: str
    net: str
    x: float
    y: float
    w: float
    h: float
    shape: str = "rect"      # rect | circle | obround | polygon
    rot: float = 0.0
    layer: str = "top"       # top | bottom | inner1 ...
    is_smd: bool = True
    paste: bool = True       # 是否有钢网开窗
    points: list[Point] | None = None   # polygon 形状的顶点（相对板坐标）
    paste_ratio: float | None = None    # 钢网开窗比；None = 未提供，跳过该项
    hole_diameter: float | None = None  # 插件/槽孔成品孔径 mm（None = 贴片焊盘无钻孔）
    hole_length: float | None = None    # 槽孔（Slot/Oval）长轴 mm；> hole_diameter 时按胶囊槽孔建模
    hole_angle: float = 0.0             # 槽孔相对焊盘局部 X 轴的旋转角（度，如 epcb2 relativeAngle=90）
    plated: bool = True                 # False = NPTH 无铜安装孔，不进入有铜焊环检查
    plating_unknown: bool = False       # True = EDA 未返回镀层标志（三态未知，零环宽降级 DELAY 人工确认）
    component: str = ""                 # 所属器件/封装位号（非空时禁止拆散单动焊盘）


@dataclass
class Via:
    """过孔。drill 为成品孔径，pad 为外径。"""
    id: str
    net: str
    x: float
    y: float
    drill: float
    pad: float

    @property
    def annular_ring(self) -> float:
        return (self.pad - self.drill) / 2.0


@dataclass
class Track:
    """走线。pts 为折线顶点序列。"""
    id: str
    net: str
    width: float
    pts: list[Point]
    layer: str = "top"


@dataclass
class Silkscreen:
    """丝印图元。默认用矩形；有 pts 时按折线（stroke 为线宽）。"""
    id: str
    x: float
    y: float
    w: float
    h: float
    layer: str = "top_silk"
    pts: list[Point] | None = None
    stroke: float = 0.20
    is_text: bool = False




@dataclass
class Zone:
    """铺铜 / 铜皮填充区域（POUR / FILL / COPPERAREA）。pts 为外轮廓，holes 为孔洞多边形（单位 mm）。"""
    id: str
    net: str
    layer: str
    pts: list[Point]
    holes: list[list[Point]] = field(default_factory=list)
    is_pour: bool = True


@dataclass
class Board:
    """板框 + 叠层。"""
    width: float
    height: float
    layer_stack: list[str] = field(default_factory=lambda: ["L1", "L4"])
    is_panel: bool = False       # 是否为拼板
    vcut_enabled: bool = False
    outline: list[Point] | None = None   # 非矩形板框（预留；当前按矩形处理）

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class Geometry:
    """一次提取的完整几何快照。"""
    board: Board
    pads: list[Pad] = field(default_factory=list)
    vias: list[Via] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    silks: list[Silkscreen] = field(default_factory=list)
    zones: list[Zone] = field(default_factory=list)
    nets: dict[str, int] = field(default_factory=dict)
    unknown_pad_shapes: int = 0   # 解析时无法识别、按 24×24 mil 兜底的焊盘数
    # 局部 (0, 0) 对应的编辑器坐标。仅随本次提取传递，不写入快照。
    canvas_origin_mil: tuple[float, float] | None = field(default=None, repr=False, compare=False)
    # 仅供本次离线写回定位子板，不序列化到几何快照或报告。
    source_epcb2: Path | None = field(default=None, repr=False, compare=False)

    def pads_on(self, layer: str) -> list[Pad]:
        return [p for p in self.pads if p.layer == layer]

    def stats(self) -> dict[str, int]:
        out = {
            "pads": len(self.pads),
            "vias": len(self.vias),
            "tracks": len(self.tracks),
            "silks": len(self.silks),
            "zones": len(self.zones),
            "nets": len(self.nets),
        }
        if self.unknown_pad_shapes:
            out["unknown_pad_shapes"] = self.unknown_pad_shapes
        return out


# --------------------------------------------------------------------------
# 违例
# --------------------------------------------------------------------------
@dataclass
class Violation:
    rule_id: str
    severity: Severity
    message: str
    objects: list[str]                    # 涉事对象 ID
    location: Point | None = None         # 既有对象锚点，供历史基线和旧插件使用
    measured: float | None = None         # 实测值
    limit: float | None = None            # 工艺限值
    basis: str = ""                       # 工艺依据（可追溯，写进报告）
    fix_hint: str = ""                    # 人可读修复方向
    focus_location: Point | None = None   # 可选的局部观察点，单位 mm

    @property
    def focus(self) -> Point | None:
        return self.focus_location or self.location

    @property
    def vid(self) -> str:
        """稳定 ID，便于修复与报告对照。

        必须跨进程/跨机器稳定，因此用 sha1 而非内置 hash()
        （后者受 PYTHONHASHSEED 影响，会让同一工程在不同机器上算出不同 ID，
        导致报告 diff 与修复对照失效）。
        """
        key = f"{self.rule_id}::{'|'.join(sorted(self.objects))}"
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return f"V{digest[:8].upper()}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.vid,
            "rule": self.rule_id,
            "severity": self.severity.value,
            "message": self.message,
            "objects": list(self.objects),
            "location": {"x": round(self.location.x, 3), "y": round(self.location.y, 3)}
            if self.location else None,
            **({"focus_location": {"x": round(self.focus_location.x, 3),
                                   "y": round(self.focus_location.y, 3)}}
               if self.focus_location is not None else {}),
            "measured": round(self.measured, 4) if self.measured is not None else None,
            "limit": round(self.limit, 4) if self.limit is not None else None,
            "basis": self.basis,
            "fix_hint": self.fix_hint,
        }


# --------------------------------------------------------------------------
# 修复动作
# --------------------------------------------------------------------------
class FixAction(str, Enum):
    MOVE_PAD = "move_pad"
    RESIZE_VIA = "resize_via"
    WIDEN_TRACE = "widen_trace"
    NARROW_TRACE = "narrow_trace"
    SHIFT_SILK = "shift_silk"
    ADJUST_PASTE = "adjust_paste"
    MOVE_COMPONENT = "move_component"
    INCREASE_PANEL_SPACING = "increase_panel_spacing"
    MANUAL = "manual"                  # 无法自动修，交人工


@dataclass
class Fix:
    violation_id: str
    action: FixAction
    target: str
    params: dict[str, float] = field(default_factory=dict)
    expect: str = ""                   # 修复后预期（写进对比表）
    confidence: float = 1.0            # 1.0 = 确定可自动修

    def to_dict(self) -> dict[str, Any]:
        return {
            "violation_id": self.violation_id,
            "action": self.action.value,
            "target": self.target,
            "params": {k: round(v, 4) for k, v in self.params.items()},
            "expect": self.expect,
            "confidence": round(self.confidence, 2),
        }


# --------------------------------------------------------------------------
# 结果汇总
# --------------------------------------------------------------------------
@dataclass
class ScanResult:
    geometry_stats: dict[str, int]
    violations: list[Violation] = field(default_factory=list)
    fixes: list[Fix] = field(default_factory=list)
    elapsed_ms: int = 0
    config_used: dict[str, Any] = field(default_factory=dict)

    @property
    def fatal_count(self) -> int:
        return sum(1 for v in self.violations if v.severity is Severity.MORTAL)

    @property
    def cost_count(self) -> int:
        return sum(1 for v in self.violations if v.severity is Severity.COST)

    @property
    def delay_count(self) -> int:
        return sum(1 for v in self.violations if v.severity is Severity.DELAY)

    def by_severity(self) -> dict[str, int]:
        return {
            "fatal": self.fatal_count,
            "cost": self.cost_count,
            "delay": self.delay_count,
        }

    def by_rule(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for v in self.violations:
            out[v.rule_id] = out.get(v.rule_id, 0) + 1
        return out

    def exit_code(self) -> int:
        """0 = 干净；1 = 有 fatal。CI 直接用。"""
        return 1 if self.fatal_count else 0

    def to_dict(self, deterministic: bool = False) -> dict[str, Any]:
        """序列化为可比较字典。

        Args:
            deterministic: True 时省略所有随运行变化的字段（当前为 elapsed_ms），
                使同一输入两次扫描产出**逐字节相同**的 JSON，供 CI 做回归 diff。
                默认 False 保留耗时，便于人看性能。
        """
        summary: dict[str, Any] = {
            "total": len(self.violations),
            **self.by_severity(),
            "by_rule": self.by_rule(),
        }
        # 耗时是运行态数据，不进确定性契约：同一输入每次都会变
        if not deterministic:
            summary["elapsed_ms"] = self.elapsed_ms

        return {
            "schema_version": SCHEMA_VERSION,
            "geometry": self.geometry_stats,
            "summary": summary,
            "violations": [v.to_dict() for v in self.violations],
            "fixes": [f.to_dict() for f in self.fixes],
            "config": {
                "manufacturer": self.config_used.get("manufacturer"),
                "version": self.config_used.get("version"),
                "source_url": self.config_used.get("source_url"),
            },
        }

    def deterministic_sha256(self) -> str:
        """返回确定性 JSON 载荷的规范化 SHA-256 十六进制摘要，供 CI 产物验真。"""
        canonical = json.dumps(
            self.to_dict(deterministic=True),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()


# --------------------------------------------------------------------------
# 几何工具函数（规则共用）
# --------------------------------------------------------------------------
def _rotated_extent(w: float, h: float, rot: float) -> tuple[float, float]:
    """矩形绕中心旋转后的轴对齐包围盒尺寸。"""
    if not rot:
        return w, h
    rad = math.radians(rot)
    c, s = abs(math.cos(rad)), abs(math.sin(rad))
    return w * c + h * s, w * s + h * c


def pad_aabb(pad: Pad) -> tuple[float, float, float, float]:
    """焊盘轴对齐包围盒 -> (x0, y0, x1, y1)。"""
    if pad.shape == "circle":
        r = pad.w / 2.0
        return pad.x - r, pad.y - r, pad.x + r, pad.y + r
    ew, eh = _rotated_extent(pad.w, pad.h, pad.rot)
    return pad.x - ew / 2, pad.y - eh / 2, pad.x + ew / 2, pad.y + eh / 2


def aabb_distance(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> float:
    """两个 AABB 的最小间距；重叠返回 0。"""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = max(0.0, max(bx0 - ax1, ax0 - bx1))
    dy = max(0.0, max(by0 - ay1, ay0 - by1))
    return math.hypot(dx, dy)


def aabb_overlap(a: tuple[float, float, float, float],
                 b: tuple[float, float, float, float]) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return not (ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0)


def point_to_aabb(p: Point, box: tuple[float, float, float, float]) -> float:
    """点到 AABB 的距离；点在框内返回 0。"""
    x0, y0, x1, y1 = box
    dx = max(x0 - p.x, 0.0, p.x - x1)
    dy = max(y0 - p.y, 0.0, p.y - y1)
    return math.hypot(dx, dy)


def segment_to_aabb(p1: Point, p2: Point,
                    box: tuple[float, float, float, float]) -> float:
    """线段到 AABB 的最小距离。粗采样，够用且可预测。"""
    if point_to_aabb(p1, box) == 0.0 or point_to_aabb(p2, box) == 0.0:
        return 0.0
    # 与框边相交则距离为 0
    if _segment_intersects_aabb(p1, p2, box):
        return 0.0
    n = 24
    best = float("inf")
    for i in range(n + 1):
        t = i / n
        pt = Point(p1.x + (p2.x - p1.x) * t, p1.y + (p2.y - p1.y) * t)
        best = min(best, point_to_aabb(pt, box))
    return best


def _segment_intersects_aabb(p1: Point, p2: Point,
                             box: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = box
    # 端点在框内
    for p in (p1, p2):
        if x0 <= p.x <= x1 and y0 <= p.y <= y1:
            return True

    def seg_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
        def cross(o: Point, u: Point, v: Point) -> float:
            return (u.x - o.x) * (v.y - o.y) - (u.y - o.y) * (v.x - o.x)
        d1, d2 = cross(c, d, a), cross(c, d, b)
        d3, d4 = cross(a, b, c), cross(a, b, d)
        return ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0))

    corners = [Point(x0, y0), Point(x1, y0), Point(x1, y1), Point(x0, y1)]
    for i in range(4):
        if seg_intersect(p1, p2, corners[i], corners[(i + 1) % 4]):
            return True
    return False


def track_aabb(track: Track) -> tuple[float, float, float, float]:
    """走线（含线宽）的包围盒。"""
    xs = [p.x for p in track.pts]
    ys = [p.y for p in track.pts]
    hw = track.width / 2.0
    return min(xs) - hw, min(ys) - hw, max(xs) + hw, max(ys) + hw


# --------------------------------------------------------------------------
# 网络关系判定（空网语义）
# --------------------------------------------------------------------------
NON_COPPER_LAYER_KEYWORDS = (
    "silk", "outline", "board", "mech", "doc", "mask",
    "paste", "assy", "assembly", "courtyard", "fab",
    "keepout", "3d", "hole", "npth", "comment", "substrate", "non_copper",
)


def _compact_layer(layer: str | None) -> str:
    return "".join(ch for ch in str(layer or "").strip().lower() if ch.isalnum())


def copper_layer_key(layer: str | None) -> str:
    """同层比较用的铜层名。保留原图元层名，不猜测 L2 等相对叠层编号。"""
    name = str(layer or "top").strip().lower()
    if name in ("top", "bottom"):
        return name
    compact = _compact_layer(name)
    if compact in ("fcu", "toplayer", "0", "1"):
        return "top"
    if compact in ("bcu", "bottomlayer", "2"):
        return "bottom"
    if compact.startswith("mid") and compact[3:].isdigit():
        return "inner" + compact[3:]
    if compact.startswith("in") and compact[2:].removesuffix("cu").isdigit():
        return "inner" + compact[2:].removesuffix("cu")
    return name


def is_copper_layer(layer: str | None) -> bool:
    """判断层名是否为铜层（含 Top Layer / Bottom Layer / Multi-Layer 官方别名，排除丝印/板框/介质50等非铜层）。"""
    if layer is None:
        return True
    s = str(layer).strip().lower()
    if not s:
        return True
    if any(k in s for k in NON_COPPER_LAYER_KEYWORDS):
        return False
    c = _compact_layer(s)
    if c in ("top", "toplayer", "bottom", "bottomlayer", "fcu", "bcu", "through", "multi", "multilayer", "all", "0", "1", "2", "12", "99", "pth"):
        return True
    if c.startswith("mid") and c[3:].isdigit():
        return True
    if c.isdigit():
        n = int(c)
        return n in (0, 1, 2, 12, 99) or (15 <= n <= 46)
    if c.startswith(("inner", "sig", "gnd", "pwr", "plane")):
        return True
    if len(c) >= 2 and c[0] == "l" and c[1:].isdigit():
        return True
    if len(c) >= 3 and c.startswith("in") and c[2].isdigit():
        return True
    return False


def is_inner_copper_layer(layer: str | None) -> bool:
    """判断图层是否为多层板内层铜层（inner1 / in1 / mid1 / sig* / gnd* / pwr* / plane* / 15..46）。"""
    if layer is None:
        return False
    s = str(layer).strip().lower()
    if not s or any(k in s for k in NON_COPPER_LAYER_KEYWORDS):
        return False
    c = _compact_layer(s)
    if c in ("top", "toplayer", "bottom", "bottomlayer", "through", "multi", "multilayer", "all", "0", "1", "2", "12", "99", "pth", "l1", "fcu", "bcu"):
        return False
    if c.isdigit():
        n = int(c)
        return 15 <= n <= 46
    if c.startswith("mid") and c[3:].isdigit():
        return True
    if c.startswith(("inner", "sig", "gnd", "pwr", "plane")):
        return True
    if len(c) >= 3 and c.startswith("in") and c[2].isdigit():
        return True
    return False


def is_through_pad(pad: Pad) -> bool:
    """判断焊盘是否为通孔/多层焊盘（兼容 Multi-Layer 等官方别名与有孔焊盘）。"""
    c = _compact_layer(pad.layer)
    return c in ("through", "multi", "multilayer", "all", "12", "99", "pth") or (pad.hole_diameter or 0.0) > 0


def net_relation(a: str | None, b: str | None) -> str:
    """判定两个对象是否同网。

    空网络（net == ""）是"未分配"，不是"同一个网"。
    把空网当成同网会导致漏报；把空网当异网会误报。
    正确做法是标为 unknown 并跳过，同时在报告里计数。

    Returns:
        "same"    | 同网，普通规则跳过
        "diff"    | 异网，正常判违例
        "unknown" | 至少一方无网络，跳过并计数据质量项
    """
    na = (a or "").strip()
    nb = (b or "").strip()
    if not na or not nb:
        return "unknown"
    return "same" if na == nb else "diff"
def copper_relation(a: str | None, b: str | None) -> str:
    """判定两个铜图元是否按异网执行安全间距检查。

    与 net_relation 的差异：
      - 双方均有命名网络：同网返回 "same"，异网返回 "diff"；
      - 双方均为空网络：返回 "unknown"（保持跳过，避免无网机械孔互相误报）；
      - 一方有网络、一方空网络：返回 "diff"（必须按异网检查，防空网铜环/过孔距有网铜短路漏报）。
    """
    na = (a or "").strip()
    nb = (b or "").strip()
    if na and nb:
        return "same" if na == nb else "diff"
    if not na and not nb:
        return "unknown"
    return "diff"
