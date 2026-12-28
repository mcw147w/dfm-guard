"""拼板求解与 V-CUT 编排。

## 为什么做这个

拼板（panelization）是 PCB 量产前必备工序：把一块小板复制成 N×M 阵列，
加工艺边、V-CUT 或邮票孔，方便 SMT 产线一次贴装。现在全靠手工摆，
一块板 1-2 小时，而且摆得好不好直接影响材料利用率（=钱）。

## 本模块提供

1. `solve_grid()`   —— 给定单板尺寸 + 拼板规格，求最优行列排布
                       （行式网格**精确枚举**，不是启发式，结果可证明最优）
2. `vcut_plan()`    —— 根据排布生成 V-CUT 线与连接筋位置
3. `panel_cost()`   —— 算材料利用率与拼板数量需求
4. `to_panelize_record()` —— 转成 .epcb2 的 PANELIZE 记录（可写回工程）

## 关键约束（嘉立创官方）

- V-CUT 拼板：最小 70mm，最大 475mm
- V-CUT 连接筋：>= 2mm（极限），推荐 3mm
- V-CUT 处器件/铜到板边：>= 0.4mm
- 工艺边：最小 3mm，SMT 需 5mm
- 拼板间距：V-CUT 默认 0；邮票孔默认 1.6 或 2mm

## 单位

全部 mm。PANELIZE 记录里是 mil，转换在 to_panelize_record 里做。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

MIL_PER_MM = 1.0 / 0.0254

#: 嘉立创 2026-09-21 公告口径：单/双面板材 410 元/㎡，4 层及以上 460 元/㎡
JLC_PRICE_PER_M2_2L = 410.0
JLC_PRICE_PER_M2_4L = 460.0
COST_DISCLAIMER = "仅板材面积估算，不含工程费、表面处理、运费及阶梯价"


def default_price_per_m2(layers: int) -> float:
    """按层数返回默认板材单价（元/㎡）。1/2 层 410，4 层及以上 460。"""
    return JLC_PRICE_PER_M2_4L if int(layers) >= 4 else JLC_PRICE_PER_M2_2L


class CutType(str, Enum):
    VCUT = "vcut"        # V 割
    STAMP = "stamp"      # 邮票孔
    NONE = "none"        # 铣槽分离


def min_rail_mm(cfg: dict[str, Any] | None, *, for_smt: bool = False) -> float:
    limits = cfg or {}
    if for_smt:
        return float(limits.get("min_panel_rail_smt_mm", 5.0))
    return float(limits.get("min_panel_rail_mm", 3.0))


def require_panel_rail(rail: float, cfg: dict[str, Any] | None, *,
                       preview: bool = False, for_smt: bool = False) -> None:
    """仅几何预览允许显式无工艺边；生产写回和导出始终检查下限。"""
    if not math.isfinite(rail) or rail < 0:
        raise ValueError("工艺边必须为非负有限数值")
    if preview and rail == 0:
        return
    limit = min_rail_mm(cfg, for_smt=for_smt)
    if rail < limit - 1e-9:
        label = "SMT 工艺边" if for_smt else "工艺边"
        raise ValueError(f"{label} {rail}mm < 最小 {limit:g}mm")


@dataclass
class PanelSpec:
    """拼板规格约束。"""

    max_w: float = 250.0        # 拼板最大宽（mm）
    max_h: float = 250.0        # 拼板最大高（mm）
    rail: float = 5.0           # 工艺边宽度（SMT 需 5，普通 3）
    spacing: float = 0.0        # 单元间距（V-CUT 默认 0，邮票孔 1.6/2）
    allow_rotate: bool = True   # 是否允许 90° 旋转
    cut: CutType = CutType.VCUT
    # 官方硬限制
    vcut_min_panel: float = 70.0
    vcut_max_panel: float = 475.0
    min_tab: float = 2.0

    def validate(
        self,
        cfg: dict[str, Any] | None = None,
        *,
        for_smt: bool = False,
    ) -> list[str]:
        """检查规格自身是否合法，返回问题列表（支持通过 cfg 读取工艺边与间距阈值）。"""
        min_spacing = float(cfg.get("min_panel_spacing_mm", 1.6)) if cfg else 1.6
        problems = []
        if any(not math.isfinite(x) or x <= 0 for x in (self.max_w, self.max_h)):
            problems.append("拼板最大尺寸必须为正有限数值")
        if not math.isfinite(self.spacing) or self.spacing < 0:
            problems.append("单板间距必须为非负有限数值")
        try:
            require_panel_rail(self.rail, cfg, for_smt=for_smt)
        except ValueError as exc:
            problems.append(str(exc))
        if self.cut == CutType.STAMP and self.spacing < min_spacing - 1e-9:
            problems.append(f"邮票孔间距 {self.spacing}mm < 官方最小 {min_spacing:g}mm")
        if self.max_w > self.vcut_max_panel or self.max_h > self.vcut_max_panel:
            problems.append(
                f"拼板尺寸超过 V-CUT 上限 {self.vcut_max_panel}mm"
            )
        return problems


@dataclass
class Row:
    """一行排布。"""

    rotated: bool
    count: int          # 该行放几块
    board_w: float      # 该行单块占用宽
    board_h: float      # 该行单块占用高（行高）


@dataclass
class PackingResult:
    """拼板求解结果。"""

    ok: bool
    rows: list[Row] = field(default_factory=list)
    total: int = 0
    panel_w: float = 0.0        # 实际拼板宽（含工艺边）
    panel_h: float = 0.0
    #: 单板面积总和 / 拼板总面积
    utilization: float = 0.0
    #: 单板面积总和 / 可用区面积（不含工艺边）
    usable_utilization: float = 0.0
    reason: str = ""

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def max_cols(self) -> int:
        return max((r.count for r in self.rows), default=0)

    @property
    def aligned_columns(self) -> bool:
        """统一列距和列数才允许把纵向 V 割线贯穿整拼。"""
        return len({(r.count, r.board_w) for r in self.rows}) <= 1


_MAX_SLOTS = 100_000


def _valid_grid(board_w: float, board_h: float, spec: PanelSpec) -> bool:
    sizes = (board_w, board_h, spec.max_w, spec.max_h)
    return (all(math.isfinite(x) and x > 0 for x in sizes)
            and all(math.isfinite(x) and x >= 0 for x in (spec.rail, spec.spacing)))


def _row_capacity(usable_w: float, board_w: float, spacing: float) -> int:
    """一行能放几块（给定单块宽度）。"""
    if board_w <= 0:
        return 0
    # 仅相邻板之间需要间距。容纳毫米换算和边界相减产生的浮点舍入误差。
    ratio = (usable_w + spacing + 1e-9) / (board_w + spacing)
    if not math.isfinite(ratio):
        return _MAX_SLOTS + 1 if ratio > 0 else 0
    n = math.floor(ratio)
    return max(0, n)


def solve_grid(board_w: float, board_h: float, spec: PanelSpec) -> PackingResult:
    """求最优行式网格排布。

    枚举未旋转行数 a，剩余空间填入最多的旋转行 b。
    仅为最终方案创建行对象，片数相同时保留最先找到的方案。

    行高约束：
      a * board_h + b * board_w + (a+b-1) * spacing <= usable_h
    """
    if not _valid_grid(board_w, board_h, spec):
        return PackingResult(ok=False, reason="单板与拼板尺寸须为正数，间距与工艺边须为非负有限数值")

    # 可用区（扣掉两侧工艺边）
    usable_w = spec.max_w - 2 * spec.rail
    usable_h = spec.max_h - 2 * spec.rail
    if usable_w <= 0 or usable_h <= 0:
        return PackingResult(
            ok=False,
            reason=f"工艺边 {spec.rail}mm×2 已占满拼板，无可用区",
        )

    # 两种朝向的行容量
    cols_n = _row_capacity(usable_w, board_w, spec.spacing)   # 不旋转
    cols_r = (_row_capacity(usable_w, board_h, spec.spacing)
              if spec.allow_rotate else 0)                     # 旋转 90°

    # 若两个方向都放不下，直接失败
    if cols_n == 0 and cols_r == 0:
        return PackingResult(
            ok=False,
            reason=f"可用区 {usable_w:.1f}×{usable_h:.1f}mm 放不下一块 "
                   f"{board_w:.1f}×{board_h:.1f}mm",
        )

    best = None  # (total, unrotated_rows, rotated_rows)
    max_a = _row_capacity(usable_h, board_h, spec.spacing) if cols_n else 0
    max_b = _row_capacity(usable_h, board_w, spec.spacing) if cols_r else 0
    if max(max_a * cols_n, max_b * cols_r) > _MAX_SLOTS:
        return PackingResult(ok=False, reason="拼板板位超过 100000，请核实尺寸单位")

    for a in (range(max_a + 1) if max_b else (max_a,)):
        # 只在追加旋转行时才需要分隔间距，最后一行贴边仍是有效排布。
        remain = usable_h - a * (board_h + spec.spacing)
        b = _row_capacity(remain, board_w, spec.spacing) if cols_r else 0

        total = a * cols_n + b * cols_r
        if total <= 0:
            continue
        if best is None or total > best[0]:
            best = (total, a, b)

    if best is None:
        # 给出更具体的失败原因
        fits_n = board_w <= usable_w and board_h <= usable_h
        fits_r = spec.allow_rotate and board_h <= usable_w and board_w <= usable_h
        if not fits_n and not fits_r:
            return PackingResult(
                ok=False,
                reason=f"单板 {board_w:.1f}×{board_h:.1f}mm 放不进可用区 "
                       f"{usable_w:.1f}×{usable_h:.1f}mm（已扣工艺边）"
                       + ("，旋转后也放不下" if spec.allow_rotate else ""),
            )
        return PackingResult(ok=False, reason="未找到可行排布")

    total, a, b = best
    if total > _MAX_SLOTS:
        return PackingResult(ok=False, reason="拼板板位超过 100000，请核实尺寸单位")
    rows = [Row(rotated=False, count=cols_n, board_w=board_w, board_h=board_h) for _ in range(a)]
    rows.extend(Row(rotated=True, count=cols_r, board_w=board_h, board_h=board_w) for _ in range(b))
    # 计算实际拼板尺寸
    inner_w = max(
        (r.count * r.board_w + max(0, r.count - 1) * spec.spacing)
        for r in rows
    )
    inner_h = (sum(r.board_h for r in rows)
               + max(0, len(rows) - 1) * spec.spacing)
    panel_w = inner_w + 2 * spec.rail
    panel_h = inner_h + 2 * spec.rail

    board_area = board_w * board_h
    panel_area = panel_w * panel_h
    usable_area = inner_w * inner_h

    return PackingResult(
        ok=True,
        rows=rows,
        total=total,
        panel_w=round(panel_w, 3),
        panel_h=round(panel_h, 3),
        utilization=round(total * board_area / panel_area, 4) if panel_area else 0.0,
        usable_utilization=round(total * board_area / usable_area, 4) if usable_area else 0.0,
    )


def compare_layouts(board_w: float, board_h: float,
                    spec: PanelSpec) -> dict:
    """对比不同拼板方案的利用率，用于选型建议。"""
    base = spec
    # 方案 A：当前规格
    a = solve_grid(board_w, board_h, base)
    # 方案 B：邮票孔（间距 1.6）
    spec_b = PanelSpec(**{**base.__dict__, "cut": CutType.STAMP, "spacing": 1.6})
    b = solve_grid(board_w, board_h, spec_b)
    return {
        "vcut": a,
        "stamp": b,
    }


@dataclass
class QtyPlan:
    """按订单量反推的拼板方案。"""

    rows: int
    cols: int
    rotated: bool
    per_panel: int
    panels: int
    produced: int
    surplus: int
    panel_w: float
    panel_h: float
    total_area_m2: float
    utilization: float
    cost_cny: float


def solve_for_qty(board_w: float, board_h: float, need_qty: int,
                  spec: PanelSpec, price_per_m2: float | None = None,
                  max_surplus_ratio: float = 0.30, layers: int = 2) -> QtyPlan | None:
    """按订单量反推最省料的拼板方案。

    为什么需要：
      「最大化利用率」不等于「最省钱」。
      例：40×30 的板做 100 片，
        6行×8列=48/板 → 3 板 144 片（剩 44 片，浪费）
        5行×5列=25/板 → 4 板 100 片（刚好，且总面积更小）
      后者更省。所以必须按订单量枚举所有行列组合。

    做法：枚举所有可行 (rows, cols, 朝向)，算需要几块拼板、
    总用料面积、总价，取总价最低者（并列时取余量小者）。
    """
    if price_per_m2 is None:
        price_per_m2 = default_price_per_m2(layers)
    if (not _valid_grid(board_w, board_h, spec) or type(need_qty) is not int or need_qty <= 0
            or not math.isfinite(price_per_m2) or price_per_m2 < 0):
        return None

    usable_w = spec.max_w - 2 * spec.rail
    usable_h = spec.max_h - 2 * spec.rail
    if usable_w <= 0 or usable_h <= 0:
        return None

    best: QtyPlan | None = None

    for rotated in ((False, True) if spec.allow_rotate else (False,)):
        bw = board_h if rotated else board_w
        bh = board_w if rotated else board_h
        max_c = _row_capacity(usable_w, bw, spec.spacing)
        max_r = _row_capacity(usable_h, bh, spec.spacing)
        if max_c <= 0 or max_r <= 0:
            continue
        # 固定行数后，第一张已能交足的阵列再加列，只会增加面积和余量。
        for r in range(1, min(max_r, need_qty, _MAX_SLOTS) + 1):
            last_col = min(max_c, (need_qty + r - 1) // r, _MAX_SLOTS // r)
            for c in range(1, last_col + 1):
                per = r * c
                panels = (need_qty + per - 1) // per
                produced = panels * per
                surplus = produced - need_qty
                # 余量太多的方案不要（除非没有别的选择）
                if surplus > need_qty * max_surplus_ratio and need_qty >= per:
                    continue
                inner_w = c * bw + (c - 1) * spec.spacing
                inner_h = r * bh + (r - 1) * spec.spacing
                pw = inner_w + 2 * spec.rail
                ph = inner_h + 2 * spec.rail
                area = panels * pw * ph / 1e6
                cost = area * price_per_m2
                util = (produced * board_w * board_h) / (panels * pw * ph)
                plan = QtyPlan(
                    rows=r, cols=c, rotated=rotated, per_panel=per,
                    panels=panels, produced=produced, surplus=surplus,
                    panel_w=round(pw, 3), panel_h=round(ph, 3),
                    total_area_m2=round(area, 6),
                    utilization=round(util, 4),
                    cost_cny=round(cost, 2),
                )
                if best is None or (plan.cost_cny, plan.surplus) < (best.cost_cny, best.surplus):
                    best = plan
    return best


def compare_max_vs_qty(board_w: float, board_h: float, need_qty: int,
                       spec: PanelSpec, price_per_m2: float | None = None,
                       layers: int = 2) -> dict:
    """对比「最大利用率方案」与「按订单量最优方案」的成本差。"""
    if price_per_m2 is None:
        price_per_m2 = default_price_per_m2(layers)
    max_util = solve_grid(board_w, board_h, spec)
    qty_plan = solve_for_qty(board_w, board_h, need_qty, spec, price_per_m2)

    result = {
        "max_utilization": None,
        "qty_optimized": None,
        "saving_cny": 0.0,
        "saving_pct": 0.0,
    }
    if max_util.ok:
        c = panel_cost(max_util, board_w, board_h, need_qty, spec, price_per_m2)
        result["max_utilization"] = {
            "per_panel": max_util.total,
            "panels": c["panels_needed"],
            "produced": c["produced"],
            "surplus": c["surplus"],
            "cost_cny": c["cost_actual"],
            "utilization": max_util.utilization,
        }
    if qty_plan:
        result["qty_optimized"] = {
            "rows": qty_plan.rows, "cols": qty_plan.cols,
            "rotated": qty_plan.rotated,
            "per_panel": qty_plan.per_panel,
            "panels": qty_plan.panels,
            "produced": qty_plan.produced,
            "surplus": qty_plan.surplus,
            "cost_cny": qty_plan.cost_cny,
            "utilization": qty_plan.utilization,
        }
    if result["max_utilization"] and result["qty_optimized"]:
        a = result["max_utilization"]["cost_cny"]
        b = result["qty_optimized"]["cost_cny"]
        result["saving_cny"] = round(a - b, 2)
        result["saving_pct"] = round((a - b) / a * 100, 2) if a else 0.0
    return result


@dataclass
class VcutLine:
    """一条 V-CUT 线。"""

    orientation: str    # "h" 水平 / "v" 垂直
    position: float     # 坐标（mm，相对拼板左下角原点）
    length: float       # 线长（mm）


def vcut_plan(result: PackingResult, board_w: float, board_h: float,
              spec: PanelSpec) -> list[VcutLine]:
    """按排布生成 V-CUT 线。

    V-CUT 线位于相邻两块之间。若间距 > 0（邮票孔模式），则该处不生成 V-CUT。
    坐标以拼板左下角为原点。
    """
    if not result.ok or result.total <= 1:
        return []
    if spec.cut != CutType.VCUT or spec.spacing != 0 or not result.aligned_columns:
        return []

    lines: list[VcutLine] = []
    # 从工艺边之后开始
    y = spec.rail
    for i, row in enumerate(result.rows):
        # 该行内每块之间的垂直 V-CUT
        x = spec.rail
        for _ in range(row.count - 1):
            x += row.board_w
            lines.append(VcutLine(orientation="v", position=round(x, 3),
                                  length=round(row.board_h, 3)))
            x += spec.spacing
        y += row.board_h
        # 行之间的水平 V-CUT
        if i < len(result.rows) - 1:
            lines.append(VcutLine(
                orientation="h", position=round(y, 3),
                length=round(result.panel_w - 2 * spec.rail, 3),
            ))
            y += spec.spacing
    return lines


def panel_cost(result: PackingResult, board_w: float, board_h: float,
               need_qty: int, spec: PanelSpec,
               price_per_m2: float | None = None, layers: int = 2) -> dict:
    """算拼板的经济性：需要几块拼板、材料利用率、成本对比。

    对比基准：不拼板（一片一片做）—— 通常是打样场景；
    拼板的价值在量产：减少贴片次数、提升材料利用率、降低单价。
    """
    if price_per_m2 is None:
        price_per_m2 = default_price_per_m2(layers)
    if not result.ok or result.total <= 0:
        return {"ok": False, "reason": result.reason}
    if type(need_qty) is not int or need_qty <= 0:
        return {"ok": False, "reason": f"需求片数 need_qty 必须 >= 1（收到 {need_qty}）"}

    per_panel = result.total
    panels_needed = (need_qty + per_panel - 1) // per_panel
    total_board_area = need_qty * board_w * board_h / 1e6      # m²
    total_panel_area = panels_needed * result.panel_w * result.panel_h / 1e6

    wasted = total_panel_area - total_board_area
    cost_board_only = total_board_area * price_per_m2
    cost_with_waste = total_panel_area * price_per_m2

    return {
        "ok": True,
        "per_panel": per_panel,
        "panels_needed": panels_needed,
        "produced": panels_needed * per_panel,
        "surplus": panels_needed * per_panel - need_qty,
        "board_area_m2": round(total_board_area, 6),
        "panel_area_m2": round(total_panel_area, 6),
        "waste_area_m2": round(wasted, 6),
        "utilization": result.utilization,
        "cost_if_perfect": round(cost_board_only, 2),
        "cost_actual": round(cost_with_waste, 2),
        "extra_cost": round(cost_with_waste - cost_board_only, 2),
        "cost_note": COST_DISCLAIMER,
    }


def to_panelize_record(result: PackingResult, spec: PanelSpec, *,
                       mirror_axis: str | None = None) -> dict:
    """转成 .epcb2 的 PANELIZE 记录（单位 mil）。

    字段对齐实测的真实记录结构：
      on/row/column/rowSpacing/columnSpacing/onlyOutline
      horizontalStamp/verticalStamp（邮票孔）
      horizontalSize/verticalSize（工艺边 + 定位孔 + Mark 点）
    """
    if not result.ok:
        return {"on": False}

    # 行列取最大公约结构：以「行数」为 row，每行块数为 column。
    # 若存在混合朝向，用最大列数作为 column（编辑器按规则阵列，混合朝向需分次拼）
    rows_n = len(result.rows)
    cols_n = result.max_cols
    mixed = len({r.rotated for r in result.rows}) > 1

    stamp = spec.cut == CutType.STAMP
    spacing_mil = spec.spacing * MIL_PER_MM

    def stamp_block(on: bool) -> dict:
        return {
            "on": on,
            "stampHoleGroupQuantity": 1,
            "stampHoleDiameter": round(0.5 * MIL_PER_MM, 3),   # 0.5mm 孔径
            "stampHoleQuantityPerGroup": 5,
            "stampHoleSpacing": round(1.0 * MIL_PER_MM, 3),     # 1mm 孔间距
        }

    def rail_block(on: bool) -> dict:
        return {
            "on": on,
            "sideHeight": round(spec.rail * MIL_PER_MM, 3),
            "positionHoleDiameter": round(2.0 * MIL_PER_MM, 3),
            "markDiameter": round(1.0 * MIL_PER_MM, 3),
            "markExpansion": round(0.5 * MIL_PER_MM, 3),
        }

    # 4.1.140 默认把光点放在工艺边中线。5 mm 边的实际边距只有 2.5 mm。
    # TPanelize.markPosition 采用 mil，依次为左上、右上、左下、右下。
    # 适用于上下均有 SMT 工艺边且能容下两对错开 5 mm 的光点的阵列。
    # 重排时清掉旧阵列坐标，避免沿用另一个方向或板幅的定位孔。
    positions = {"markPosition": None, "positionHolePosition": None}
    pw, ph, rail = result.panel_w, result.panel_h, spec.rail
    if rail >= 5 and pw - 2 * rail >= 35 and ph > 2 * rail:
        def positions_mil(points):
            return [[round(d * MIL_PER_MM, 5) for d in (y, pw - x, ph - y, x)] for x, y in points]

        inset = max(3.9, rail / 2)
        a, b = rail + 10, rail + 15
        if mirror_axis == "horizontal":
            # 翻偶数行时，上下必须同 X，防呆偏移改在左右两端。
            marks = [(x, y) for y in (inset, ph - inset) for x in (a, pw - b)]
            positions["positionHolePosition"] = positions_mil(
                (x, y) for y in (rail / 2, ph - rail / 2) for x in (a - 5, pw - b + 5)
            )
        else:
            marks = [(a, inset), (pw - a, inset), (b, ph - inset), (pw - b, ph - inset)]
        positions["markPosition"] = positions_mil(marks)

    return {
        "on": True,
        "row": rows_n,
        **positions,
        "column": cols_n,
        "rowSpacing": round(spacing_mil, 3),
        "columnSpacing": round(spacing_mil, 3),
        "onlyOutline": True,
        "horizontalStamp": stamp_block(stamp),
        "verticalStamp": stamp_block(stamp),
        # 工艺边：水平方向（上下）与垂直方向（左右）
        "horizontalSize": rail_block(spec.rail > 0),
        "verticalSize": rail_block(spec.rail > 0),
        "_mixed_orientation_warning": (
            "存在混合朝向行，PANELIZE 记录只支持统一阵列，"
            "混合排布需在编辑器中手动确认" if mixed else ""
        ),
    }


# ---------------------------------------------------------------------------
# DFM × 拼板 联动预检
# ---------------------------------------------------------------------------
@dataclass
class EdgeConflict:
    """单板边缘与拼板分离工艺（V-CUT / 锣边邮票孔）的几何冲突。"""

    object_id: str
    kind: str            # "pad" | "via" | "track"
    edge: str            # "bottom" | "right" | "top" | "left"
    distance_mm: float
    limit_mm: float
    conflict_type: str   # "route_margin" (<0.20mm) | "vcut_margin" (<0.40mm)

    def to_dict(self) -> dict[str, Any]:
        return {
            "object_id": self.object_id,
            "kind": self.kind,
            "edge": self.edge,
            "distance_mm": round(self.distance_mm, 4),
            "limit_mm": round(self.limit_mm, 4),
            "conflict_type": self.conflict_type,
        }


@dataclass
class PanelDfmCheck:
    """拼板前的板边 DFM 与尺寸可行性联动检查结果。"""

    geometry_checked: bool
    min_edge_margin_mm: float | None = None
    vcut_safe: bool = True
    stamp_safe: bool = True
    recommended_cut: str = "vcut"   # "vcut" | "stamp" | "fix_board_first"
    thickness_mm: float | None = None
    conflicts: list[EdgeConflict] = field(default_factory=list)
    size_issues: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    guide: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "guide": self.guide,
            "geometry_checked": self.geometry_checked,
            "min_edge_margin_mm": (
                round(self.min_edge_margin_mm, 4)
                if self.min_edge_margin_mm is not None else None
            ),
            "thickness_mm": (
                round(self.thickness_mm, 4)
                if self.thickness_mm is not None else None
            ),
            "vcut_safe": self.vcut_safe,
            "stamp_safe": self.stamp_safe,
            "recommended_cut": self.recommended_cut,
            "conflict_count": len(self.conflicts),
            "conflicts": [c.to_dict() for c in self.conflicts],
            "size_issues": list(self.size_issues),
            "notes": list(self.notes),
        }


def check_panel_dfm(
    board_w: float,
    board_h: float,
    spec: PanelSpec,
    result: PackingResult | None = None,
    geo: Any | None = None,
    vcut_clearance: float = 0.40,
    route_clearance: float = 0.20,
    thickness_mm: float | None = None,
    cfg: dict[str, Any] | None = None,
    *,
    panel_facts: dict[str, Any] | None = None,
    mirrored: bool = False,
) -> PanelDfmCheck:
    """联动检查单板边缘几何与拼板切法（V-CUT vs 邮票孔）是否冲突。

    工艺依据（嘉立创公开工艺规范）：
      - 锣边/邮票孔铣槽处铜皮/焊盘距板边 >= 0.20 mm
      - V-CUT 处走线和焊盘距板边 >= 0.40 mm
      - V-CUT 拼板总外形尺寸需在 [70, 475] mm 范围内（单块不割除外）
      - V-CUT 最小板厚 0.60 mm，低于该值只能邮票孔/铣边
    """
    conflicts: list[EdgeConflict] = []
    min_margin: float | None = None
    notes: list[str] = []

    if geo is not None and board_w > 0 and board_h > 0:
        from .geometry_engine import (
            pad_shape,
            shape_to_segment,
            track_shapes,
            via_pad_shape,
        )
        from .models import Point

        bw = float(getattr(geo.board, "width", board_w) or board_w)
        bh = float(getattr(geo.board, "height", board_h) or board_h)
        edges = [
            ("bottom", Point(0.0, 0.0), Point(bw, 0.0)),
            ("right", Point(bw, 0.0), Point(bw, bh)),
            ("top", Point(bw, bh), Point(0.0, bh)),
            ("left", Point(0.0, bh), Point(0.0, 0.0)),
        ]

        def _closest_edge(shapes_iter) -> tuple[float, str] | None:
            best_d = float("inf")
            best_e = "bottom"
            any_shape = False
            for sh in shapes_iter:
                any_shape = True
                for ename, p1, p2 in edges:
                    d = shape_to_segment(sh, p1, p2)
                    if d < best_d:
                        best_d = d
                        best_e = ename
            return (best_d, best_e) if any_shape else None

        from .feature_recognizer import recognize_features
        from .rules.geometry import _vcut_board_edges

        feat_rep = recognize_features(geo)
        cast_tags = feat_rep.by_kind("CASTELLATED", min_confidence=0.85)
        cast_ids: set[str] = set()

        # 精确判定哪些板边实际会落在 V-CUT 切割线上，避免误杀未走 V-CUT 的半孔边
        board_vcut_lines = getattr(geo.board, "vcut_lines", None) or []
        explicit_vcut_edges = _vcut_board_edges(geo.board) if (getattr(geo.board, "vcut_enabled", False) and board_vcut_lines) else None

        def _edge_hits_vcut(edge_name: str) -> bool:
            if explicit_vcut_edges is not None:
                return bool(edge_name and edge_name in explicit_vcut_edges)
            if spec.cut != CutType.VCUT:
                return False
            if result is not None and result.ok and result.rows:
                has_h_vcut = (len(result.rows) > 1) or (spec.rail > 1e-9)
                hit_edges: set[str] = set()
                for row in result.rows:
                    has_v_vcut = row.count > 1
                    if row.rotated:
                        if has_h_vcut:
                            hit_edges.update(("left", "right"))
                        if has_v_vcut:
                            hit_edges.update(("top", "bottom"))
                    else:
                        if has_h_vcut:
                            hit_edges.update(("top", "bottom"))
                        if has_v_vcut:
                            hit_edges.update(("left", "right"))
                return edge_name in hit_edges
            # result 未提供时（预检阶段）：默认双轴网格拼板可能切到任意边，但若无工艺边且后续按单向拼板可放行
            return True

        for ct in cast_tags:
            cast_ids.update(ct.object_ids)
            if _edge_hits_vcut(ct.edge or ""):
                conflicts.append(EdgeConflict(
                    object_id=sorted(ct.object_ids)[0],
                    kind="castellated",
                    edge=ct.edge or "edge",
                    distance_mm=0.0,
                    limit_mm=vcut_clearance,
                    conflict_type="castellated_vcut",
                ))

        candidates: list[tuple[str, str, tuple[float, str] | None]] = []
        for pad in getattr(geo, "pads", []):
            if pad.id in cast_ids:
                continue
            candidates.append((pad.id, "pad", _closest_edge([pad_shape(pad)])))
        for via in getattr(geo, "vias", []):
            candidates.append((via.id, "via", _closest_edge([via_pad_shape(via)])))
        for tr in getattr(geo, "tracks", []):
            caps = track_shapes(tr)
            candidates.append((tr.id, "track", _closest_edge(caps)))

        for oid, kind, hit in candidates:
            if hit is None:
                continue
            d, ename = hit
            if min_margin is None or d < min_margin:
                min_margin = d
            if d < route_clearance - 1e-12:
                conflicts.append(EdgeConflict(
                    object_id=oid, kind=kind, edge=ename,
                    distance_mm=d, limit_mm=route_clearance,
                    conflict_type="route_margin",
                ))
            elif d < vcut_clearance - 1e-12:
                conflicts.append(EdgeConflict(
                    object_id=oid, kind=kind, edge=ename,
                    distance_mm=d, limit_mm=vcut_clearance,
                    conflict_type="vcut_margin",
                ))

        conflicts.sort(key=lambda c: (round(c.distance_mm, 6), c.kind, c.object_id))
        geometry_checked = True
    else:
        geometry_checked = False
        notes.append(
            "未提供单板内部几何（当前仅板框尺寸），跳过板边铜皮/焊盘冲突检查；"
            "传入 --geometry 快照可启用 V-CUT/邮票孔板边联动预检"
        )

    size_issues: list[str] = []
    vcut_size_ok = True
    vcut_lines_ok = True
    rail_limit = min_rail_mm(cfg)
    if 0 < float(spec.rail) < rail_limit - 1e-9:
        vcut_size_ok = False
        size_issues.append(
            f"工艺边宽度 {float(spec.rail):.2f}mm 小于最小要求 {rail_limit}mm"
            f"（建议 ≥ {min_rail_mm(cfg, for_smt=True)}mm 兼顾 SMT 导轨夹持）"
        )
    if result is not None and result.ok and result.total > 1:
        if spec.cut == CutType.VCUT and (not result.aligned_columns or spec.spacing != 0):
            vcut_lines_ok = False
            size_issues.append("V-CUT 要求各行列线对齐且间距为零，请改为统一阵列或邮票孔")
        if (result.panel_w < spec.vcut_min_panel - 1e-9
                or result.panel_h < spec.vcut_min_panel - 1e-9):
            vcut_size_ok = False
            msg = (
                f"拼板外形 {result.panel_w:.2f}×{result.panel_h:.2f}mm "
                f"小于嘉立创 V-CUT 最小夹持尺寸 {spec.vcut_min_panel:.0f}mm"
            )
            if spec.cut == CutType.VCUT:
                size_issues.append(msg)
        if (result.panel_w > spec.vcut_max_panel + 1e-9
                or result.panel_h > spec.vcut_max_panel + 1e-9):
            vcut_size_ok = False
            msg = (
                f"拼板外形 {result.panel_w:.2f}×{result.panel_h:.2f}mm "
                f"超过嘉立创 V-CUT 最大尺寸 {spec.vcut_max_panel:.0f}mm"
            )
            if spec.cut == CutType.VCUT:
                size_issues.append(msg)
        if thickness_mm is not None and float(thickness_mm) > 0:
            from .multi_panel import thickness_max_panel_mm
            t_max = thickness_max_panel_mm(float(thickness_mm))
            if result.panel_w > t_max + 1e-9 or result.panel_h > t_max + 1e-9:
                vcut_size_ok = False
                size_issues.append(
                    f"板厚 {float(thickness_mm):.2f}mm 对应嘉立创拼板尺寸上限为 {t_max:.0f}×{t_max:.0f}mm，"
                    f"当前拼板 {result.panel_w:.2f}×{result.panel_h:.2f}mm 超限（易板弯/V-CUT 偏位）"
                )

    if geo is not None:
        pad_layers = {str(getattr(p, "layer", "")) for p in getattr(geo, "pads", [])}
        if {"top", "bottom"} <= pad_layers:
            notes.append(
                "检测到单板 TOP/BOTTOM 双面均有焊盘，可评估阴阳拼板"
                "（panelize --yin-yang）：工艺允许时可评估共用钢网与换线费用"
            )

    short_side = min(float(board_w), float(board_h)) if board_w > 0 and board_h > 0 else 0.0
    if spec.cut == CutType.VCUT and 0 < short_side <= 15.0 + 1e-9:
        notes.append(
            f"单板短边 {short_side:.2f}mm ≤ 15mm：小板 V-CUT 拆板易崩边，"
            "嘉立创对此类小板/拼板通常加收 V-CUT 费用，建议评估邮票孔或拼后铣边"
        )

    longest_side = max(float(board_w), float(board_h)) if board_w > 0 and board_h > 0 else 0.0
    if JLC_SPECIAL_MAX_MM + 1e-9 < longest_side <= JLC_SPECIAL_MAX_MM + 10.0 + 1e-9:
        notes.append(
            f"单板 {board_w:.2f}×{board_h:.2f}mm 略超 100×100mm 特价档"
            f"（最长边超出 {longest_side - JLC_SPECIAL_MAX_MM:.2f}mm），无法享受特价；"
            "若可小幅缩板或在 100×100mm 内拼板，可评估特价框"
        )

    thin_vcut = thickness_mm is not None and 0 < float(thickness_mm) < 0.60 - 1e-12
    route_hits = [c for c in conflicts if c.conflict_type == "route_margin"]
    vcut_hits = [c for c in conflicts if c.conflict_type == "vcut_margin"]
    cast_vcut_hits = [c for c in conflicts if c.conflict_type == "castellated_vcut"]

    stamp_safe = len(route_hits) == 0
    vcut_safe = (
        stamp_safe
        and (len(vcut_hits) == 0)
        and (len(cast_vcut_hits) == 0)
        and vcut_size_ok
        and vcut_lines_ok
        and not thin_vcut
    )

    if not stamp_safe:
        recommended_cut = "fix_board_first"
        worst = route_hits[0]
        notes.append(
            f"检出 {len(route_hits)} 处对象距板边 < {route_clearance:.2f}mm"
            f"（最窄 {worst.object_id} 仅 {worst.distance_mm:.3f}mm @ {worst.edge}），"
            "低于锣边最小安全下限；V-CUT 与邮票孔均有露铜风险，请先内移器件/铜皮或外扩板框"
        )
    elif not vcut_safe:
        recommended_cut = "stamp"
        if not vcut_lines_ok:
            notes.append("当前排布没有连续贯穿的零间距 V-CUT 刀路，请按同向阵列重新排布或改用邮票孔。")
        if thin_vcut:
            notes.append(
                f"板厚 {float(thickness_mm):.2f}mm < 嘉立创 V-CUT 最小板厚 0.60mm，"
                "V-CUT 拆板易崩边/切伤，vcut_safe=False，推荐邮票孔（STAMP）或铣边"
            )
        if cast_vcut_hits:
            edges_str = "/".join(sorted({c.edge for c in cast_vcut_hits}))
            notes.append(
                f"检测到板边（{edges_str}）含金属化半孔阵列：嘉立创规范严禁半孔边走 V-CUT，"
                "已自动切换为邮票孔（STAMP）分板方案（或下单时对半孔边指定 CNC 锣空）"
            )
        if vcut_hits:
            worst = vcut_hits[0]
            notes.append(
                f"检出 {len(vcut_hits)} 处对象距板边在 "
                f"[{route_clearance:.2f}, {vcut_clearance:.2f})mm 区间"
                f"（最窄 {worst.object_id} 为 {worst.distance_mm:.3f}mm @ {worst.edge}）："
                "V-CUT 会切伤边缘铜皮，建议切换为邮票孔（STAMP，间距 1.6mm）"
            )
        if not vcut_size_ok and result is not None and result.ok:
            notes.append(
                f"当前排布外形 {result.panel_w:.2f}×{result.panel_h:.2f}mm "
                f"不满足 V-CUT 机台 [{spec.vcut_min_panel:.0f}, {spec.vcut_max_panel:.0f}]mm 限制，"
                "建议改用邮票孔（STAMP）或调整拼板行列数"
            )
    else:
        recommended_cut = "vcut"
        if geometry_checked:
            margin_txt = (
                f"最小板边距 {min_margin:.3f}mm >= {vcut_clearance:.2f}mm"
                if min_margin is not None else "板内无边缘铜对象"
            )
            notes.append(f"板边几何满足 V-CUT 余量要求（{margin_txt}），仍需核对铺铜、刀路与装配条件")

    check = PanelDfmCheck(
        geometry_checked=geometry_checked,
        min_edge_margin_mm=min_margin,
        vcut_safe=vcut_safe,
        stamp_safe=stamp_safe,
        recommended_cut=recommended_cut,
        thickness_mm=(float(thickness_mm) if thickness_mm is not None else None),
        conflicts=conflicts,
        size_issues=size_issues,
        notes=notes,
    )
    if result is not None and result.ok:
        from .panel_guide import audit_panel
        check.guide = audit_panel(board_w, board_h, spec, result, check, panel_facts, mirrored=mirrored)
    return check


# ---------------------------------------------------------------------------
# TOP-3 多方案经济与工艺协同求解（含 100×100mm 特价框评估）
# ---------------------------------------------------------------------------
JLC_SPECIAL_MAX_MM = 100.0


@dataclass
class PanelPlanOption:
    """一个候选拼板方案（含排布、100×100 特价框判定、均摊料费与 DFM 安全性）。"""

    plan_id: str
    title: str
    cut: str
    spacing_mm: float
    rail_mm: float
    rows: int
    cols: int
    rotated: bool
    mixed_rotation: bool
    per_panel: int
    panels_needed: int
    produced: int
    surplus: int
    panel_w: float
    panel_h: float
    within_100x100: bool
    utilization: float
    total_cost_cny: float
    unit_cost_cny: float
    eval_qty: int
    dfm_safe: bool
    dfm_issues: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    recommended: bool = False
    reason: str = ""
    cost_note: str = COST_DISCLAIMER
    packing: PackingResult | None = field(default=None, repr=False)
    spec: PanelSpec | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "title": self.title,
            "cut": self.cut,
            "spacing_mm": round(self.spacing_mm, 3),
            "rail_mm": round(self.rail_mm, 3),
            "rows": self.rows,
            "cols": self.cols,
            "rotated": self.rotated,
            "mixed_rotation": self.mixed_rotation,
            "per_panel": self.per_panel,
            "panels_needed": self.panels_needed,
            "produced": self.produced,
            "surplus": self.surplus,
            "panel_w": round(self.panel_w, 3),
            "panel_h": round(self.panel_h, 3),
            "within_100x100": self.within_100x100,
            "utilization": round(self.utilization, 4),
            "eval_qty": self.eval_qty,
            "total_cost_cny": round(self.total_cost_cny, 2),
            "unit_cost_cny": round(self.unit_cost_cny, 4),
            "dfm_safe": self.dfm_safe,
            "dfm_issues": list(self.dfm_issues),
            "tags": list(self.tags),
            "recommended": self.recommended,
            "reason": self.reason,
            "cost_note": self.cost_note,
        }


def _make_uniform_packing(
    board_w: float,
    board_h: float,
    rows_n: int,
    cols_n: int,
    rotated: bool,
    spec: PanelSpec,
    *,
    include_rows: bool = True,
) -> PackingResult:
    bw = board_h if rotated else board_w
    bh = board_w if rotated else board_h
    rows = [
        Row(rotated=rotated, count=cols_n, board_w=bw, board_h=bh)
        for _ in range(rows_n)
    ] if include_rows else []
    total = rows_n * cols_n
    inner_w = cols_n * bw + max(0, cols_n - 1) * spec.spacing
    inner_h = rows_n * bh + max(0, rows_n - 1) * spec.spacing
    pw = inner_w + 2 * spec.rail
    ph = inner_h + 2 * spec.rail
    board_area = board_w * board_h
    panel_area = pw * ph
    usable_area = inner_w * inner_h
    return PackingResult(
        ok=True,
        rows=rows,
        total=total,
        panel_w=round(pw, 3),
        panel_h=round(ph, 3),
        utilization=round(total * board_area / panel_area, 4) if panel_area else 0.0,
        usable_utilization=round(total * board_area / usable_area, 4) if usable_area else 0.0,
    )


def _eval_plan_safety(
    packing: PackingResult,
    plan_spec: PanelSpec,
    has_route_conflict: bool,
    has_vcut_edge_conflict: bool,
) -> tuple[bool, list[str]]:
    issues: list[str] = []
    if has_route_conflict:
        issues.append("单板边缘存在 <0.20mm 铜皮/焊盘，有铣边露铜风险")
    if plan_spec.cut == CutType.VCUT:
        if has_vcut_edge_conflict:
            issues.append("单板边缘 <0.40mm 铜皮/焊盘或板厚 <0.60mm，V-CUT 风险高")
        if packing.total > 1:
            if not packing.aligned_columns or plan_spec.spacing != 0:
                issues.append("V-CUT 要求各行列线对齐且间距为零")
            if (packing.panel_w < plan_spec.vcut_min_panel - 1e-9
                    or packing.panel_h < plan_spec.vcut_min_panel - 1e-9):
                issues.append(
                    f"拼板 {packing.panel_w:.1f}×{packing.panel_h:.1f}mm "
                    f"< V-CUT 最小夹持尺寸 {plan_spec.vcut_min_panel:.0f}mm"
                )
            if (packing.panel_w > plan_spec.vcut_max_panel + 1e-9
                    or packing.panel_h > plan_spec.vcut_max_panel + 1e-9):
                issues.append(
                    f"拼板超出 V-CUT 最大尺寸 {plan_spec.vcut_max_panel:.0f}mm"
                )
    elif plan_spec.cut == CutType.STAMP:
        if plan_spec.spacing < 1.6 - 1e-9:
            issues.append(f"邮票孔间距 {plan_spec.spacing:.2f}mm < 官方最小 1.60mm")
    return (len(issues) == 0), issues


def _pack_to_option(
    plan_id: str,
    title: str,
    tag: str,
    board_w: float,
    board_h: float,
    packing: PackingResult,
    plan_spec: PanelSpec,
    eval_qty: int,
    price_per_m2: float,
    has_route_conflict: bool,
    has_vcut_edge_conflict: bool,
) -> PanelPlanOption | None:
    if not packing.ok or packing.total <= 0:
        return None
    per = packing.total
    panels = (eval_qty + per - 1) // per
    produced = panels * per
    surplus = produced - eval_qty
    area_m2 = panels * packing.panel_w * packing.panel_h / 1e6
    total_cost = round(area_m2 * price_per_m2, 2)
    unit_cost = round(total_cost / eval_qty, 4) if eval_qty > 0 else 0.0
    rots = {r.rotated for r in packing.rows}
    mixed = len(rots) > 1
    rotated = (True in rots) and not mixed
    within_100 = (
        packing.panel_w <= JLC_SPECIAL_MAX_MM + 1e-6
        and packing.panel_h <= JLC_SPECIAL_MAX_MM + 1e-6
    )
    safe, issues = _eval_plan_safety(
        packing, plan_spec, has_route_conflict, has_vcut_edge_conflict,
    )
    tags = [tag]
    if within_100 and "100×100特价框" not in tags:
        tags.append("100×100特价框")
    return PanelPlanOption(
        plan_id=plan_id,
        title=title,
        cut=plan_spec.cut.value,
        spacing_mm=plan_spec.spacing,
        rail_mm=plan_spec.rail,
        rows=packing.row_count,
        cols=packing.max_cols,
        rotated=rotated,
        mixed_rotation=mixed,
        per_panel=per,
        panels_needed=panels,
        produced=produced,
        surplus=surplus,
        panel_w=packing.panel_w,
        panel_h=packing.panel_h,
        within_100x100=within_100,
        utilization=packing.utilization,
        total_cost_cny=total_cost,
        unit_cost_cny=unit_cost,
        eval_qty=eval_qty,
        dfm_safe=safe,
        dfm_issues=issues,
        tags=tags,
        packing=packing,
        spec=plan_spec,
    )


def _solve_qty_safe(
    board_w: float,
    board_h: float,
    need_qty: int,
    plan_spec: PanelSpec,
    price_per_m2: float,
    has_route_conflict: bool,
    has_vcut_edge_conflict: bool,
    max_surplus_ratio: float = 0.30,
) -> PackingResult | None:
    """按订单量枚举行列，优先选取满足工艺尺寸/边距约束且总料费最低的排布。"""
    usable_w = plan_spec.max_w - 2 * plan_spec.rail
    usable_h = plan_spec.max_h - 2 * plan_spec.rail
    if usable_w <= 0 or usable_h <= 0 or need_qty <= 0:
        return None

    best_safe: tuple[tuple[float, int, float], int, int, bool] | None = None
    best_any: tuple[tuple[float, int, float], int, int, bool] | None = None

    for rotated in ((False, True) if plan_spec.allow_rotate else (False,)):
        bw = board_h if rotated else board_w
        bh = board_w if rotated else board_h
        max_c = _row_capacity(usable_w, bw, plan_spec.spacing)
        max_r = _row_capacity(usable_h, bh, plan_spec.spacing)
        if max_c <= 0 or max_r <= 0:
            continue
        for r in range(1, min(max_r, _MAX_SLOTS) + 1):
            for c in range(1, min(max_c, _MAX_SLOTS // r) + 1):
                per = r * c
                panels = (need_qty + per - 1) // per
                produced = panels * per
                surplus = produced - need_qty
                if surplus > need_qty * max_surplus_ratio and need_qty >= per:
                    continue
                pk = _make_uniform_packing(board_w, board_h, r, c, rotated, plan_spec, include_rows=False)
                cost = round((panels * pk.panel_w * pk.panel_h / 1e6) * price_per_m2, 2)
                key = (cost, surplus, -pk.utilization)
                if best_safe is not None and key >= best_safe[0]:
                    continue
                safe, _ = _eval_plan_safety(
                    pk, plan_spec, has_route_conflict, has_vcut_edge_conflict,
                )
                if best_any is None or key < best_any[0]:
                    best_any = (key, r, c, rotated)
                if safe and (best_safe is None or key < best_safe[0]):
                    best_safe = (key, r, c, rotated)

    winner = best_safe or best_any
    if winner is None:
        return None
    _, r, c, rotated = winner
    return _make_uniform_packing(board_w, board_h, r, c, rotated, plan_spec)


def recommend_panel_plans(
    board_w: float,
    board_h: float,
    spec: PanelSpec,
    need_qty: int = 0,
    price_per_m2: float | None = None,
    geo: Any | None = None,
    vcut_clearance: float = 0.40,
    route_clearance: float = 0.20,
    top_k: int = 3,
    layers: int = 2,
    thickness_mm: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[PanelPlanOption]:
    """综合 100×100mm 特价尺寸框、目标需求量与板边 DFM 约束，生成 TOP-K 候选拼板方案。

    候选维度：
      1. 100×100mm 特价框方案：外框卡入 <=100×100mm（若 <70mm 或板边冲突自动切换邮票孔）
      2. 订单量最省料方案（当 need_qty > 0）：按需求量反推总料费最低与余量最小方案
      3. 满幅高利用率方案：在最大拼板尺寸内最大化单板装载率
      4. 邮票孔安全替代 / 统一朝向 SMT 方案：解决 V-CUT 板边冲突或满足统一贴片极性

    成本口径声明：总料费与单板均摊料费均严格按公开平米板材单价计算，不虚构未公开的动态报价。
    默认单价按层数分档（1/2 层 410、4 层及以上 460 元/㎡）；仅板材面积估算，
    不含工程费、表面处理、运费及阶梯价。
    """
    if price_per_m2 is None:
        price_per_m2 = default_price_per_m2(layers)
    if (not _valid_grid(board_w, board_h, spec) or top_k <= 0 or type(need_qty) is not int
            or need_qty < 0 or not math.isfinite(price_per_m2) or price_per_m2 < 0):
        return []

    require_panel_rail(spec.rail, cfg, preview=True)
    eval_qty = need_qty if need_qty > 0 else 30
    pre_dfm = check_panel_dfm(
        board_w, board_h, spec, result=None, geo=geo,
        vcut_clearance=vcut_clearance, route_clearance=route_clearance,
        thickness_mm=thickness_mm, cfg=cfg,
    )
    has_route_conflict = any(
        c.conflict_type == "route_margin" for c in pre_dfm.conflicts
    )
    has_static_vcut_conflict = any(
        c.conflict_type == "vcut_margin" for c in pre_dfm.conflicts
    ) or (thickness_mm is not None and 0 < float(thickness_mm) < 0.60 - 1e-12)
    has_castellated_vcut_potential = any(
        c.conflict_type == "castellated_vcut" for c in pre_dfm.conflicts
    )
    has_vcut_edge_conflict = has_static_vcut_conflict or has_castellated_vcut_potential

    def _vcut_conflict_for(pk_cand: PackingResult | None, cand_spec: PanelSpec) -> bool:
        if has_static_vcut_conflict:
            return True
        if not has_castellated_vcut_potential or cand_spec.cut != CutType.VCUT:
            return False
        if pk_cand is None or not pk_cand.ok or geo is None:
            return True
        cand_dfm = check_panel_dfm(
            board_w, board_h, cand_spec, result=pk_cand, geo=geo,
            vcut_clearance=vcut_clearance, route_clearance=route_clearance,
            thickness_mm=thickness_mm, cfg=cfg,
        )
        return any(c.conflict_type == "castellated_vcut" for c in cand_dfm.conflicts)

    def _clone_spec(**overrides) -> PanelSpec:
        d = dict(spec.__dict__)
        d.update(overrides)
        return PanelSpec(**d)

    raw_options: list[PanelPlanOption] = []

    # ---- 1) 100×100mm 特价尺寸框最优 ----
    cap_w = min(JLC_SPECIAL_MAX_MM, spec.max_w)
    cap_h = min(JLC_SPECIAL_MAX_MM, spec.max_h)
    spec_100 = _clone_spec(max_w=cap_w, max_h=cap_h)
    pk_100 = (
        _solve_qty_safe(
            board_w, board_h, need_qty, spec_100, price_per_m2,
            has_route_conflict, has_vcut_edge_conflict,
        )
        if need_qty > 0 else solve_grid(board_w, board_h, spec_100)
    )
    opt_100 = (
        _pack_to_option(
            "special_100x100", "100×100mm 特价框方案", "100×100特价框",
            board_w, board_h, pk_100, spec_100, eval_qty, price_per_m2,
            has_route_conflict, _vcut_conflict_for(pk_100, spec_100),
        )
        if pk_100 and pk_100.ok else None
    )
    # 若 100×100 下 V-CUT 因 <70mm 或板边冲突不安全，自动尝试 100×100 邮票孔安全版
    if spec_100.cut == CutType.VCUT and (opt_100 is None or not opt_100.dfm_safe):
        stamp_sp = max(1.6, spec.spacing)
        spec_100_st = _clone_spec(
            max_w=cap_w, max_h=cap_h, cut=CutType.STAMP, spacing=stamp_sp,
        )
        pk_100_st = (
            _solve_qty_safe(
                board_w, board_h, need_qty, spec_100_st, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if need_qty > 0 else solve_grid(board_w, board_h, spec_100_st)
        )
        if pk_100_st and pk_100_st.ok:
            opt_100_st = _pack_to_option(
                "special_100x100", "100×100mm 特价框方案（邮票孔）", "100×100特价框",
                board_w, board_h, pk_100_st, spec_100_st, eval_qty, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if opt_100_st is not None and (opt_100 is None or opt_100_st.dfm_safe):
                opt_100 = opt_100_st
    if opt_100 is not None:
        raw_options.append(opt_100)

    # ---- 2) 按订单量最省料方案（当指定 need_qty > 0）----
    if need_qty > 0:
        pk_qty = _solve_qty_safe(
            board_w, board_h, need_qty, spec, price_per_m2,
            has_route_conflict, has_vcut_edge_conflict,
        )
        if pk_qty and pk_qty.ok:
            opt_qty = _pack_to_option(
                "qty_optimal", f"按 {need_qty} 片订单最省料方案", "按量省料",
                board_w, board_h, pk_qty, spec, eval_qty, price_per_m2,
                has_route_conflict, _vcut_conflict_for(pk_qty, spec),
            )
            if opt_qty is not None:
                raw_options.append(opt_qty)

    # ---- 3) 满幅最高利用率方案 ----
    pk_max = solve_grid(board_w, board_h, spec)
    if pk_max.ok:
        opt_max = _pack_to_option(
            "max_utilization", "满幅最高利用率方案", "高利用率",
            board_w, board_h, pk_max, spec, eval_qty, price_per_m2,
            has_route_conflict, _vcut_conflict_for(pk_max, spec),
        )
        if opt_max is not None:
            raw_options.append(opt_max)

    # ---- 4) 邮票孔工艺安全替代方案 ----
    if spec.cut != CutType.STAMP:
        stamp_sp = max(1.6, spec.spacing)
        spec_st = _clone_spec(cut=CutType.STAMP, spacing=stamp_sp)
        pk_st = (
            _solve_qty_safe(
                board_w, board_h, need_qty, spec_st, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if need_qty > 0 else solve_grid(board_w, board_h, spec_st)
        )
        if pk_st and pk_st.ok:
            opt_st = _pack_to_option(
                "safe_stamp", "邮票孔安全分板方案", "邮票孔防切伤",
                board_w, board_h, pk_st, spec_st, eval_qty, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if opt_st is not None:
                raw_options.append(opt_st)

    # ---- 5) 统一 0° 朝向 SMT 友好方案（补充对比维度）----
    if spec.allow_rotate:
        base_for_uni = (
            _clone_spec(
                cut=CutType.STAMP,
                spacing=max(1.6, spec.spacing),
                allow_rotate=False,
            )
            if (has_vcut_edge_conflict and spec.cut == CutType.VCUT)
            else _clone_spec(allow_rotate=False)
        )
        pk_uni = (
            _solve_qty_safe(
                board_w, board_h, need_qty, base_for_uni, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if need_qty > 0 else solve_grid(board_w, board_h, base_for_uni)
        )
        if pk_uni and pk_uni.ok:
            opt_uni = _pack_to_option(
                "uniform_smt", "统一朝向 SMT 方案", "统一0°极性",
                board_w, board_h, pk_uni, base_for_uni, eval_qty, price_per_m2,
                has_route_conflict, has_vcut_edge_conflict,
            )
            if opt_uni is not None:
                raw_options.append(opt_uni)

    # 超过板厚对应的设备上限时，即使面积报价更低，也不能列为安全候选。
    if thickness_mm is not None and thickness_mm > 0:
        from .multi_panel import thickness_max_panel_mm
        size_limit = thickness_max_panel_mm(thickness_mm)
        for opt in raw_options:
            if opt.per_panel > 1 and max(opt.panel_w, opt.panel_h) > size_limit + 1e-9:
                opt.dfm_safe = False
                opt.dfm_issues.append(f"板厚 {thickness_mm:g}mm 的拼板最大边长为 {size_limit:g}mm，当前外形超限")

    # ---- 去重并合并标签 ----
    dedup: dict[tuple, PanelPlanOption] = {}
    for opt in raw_options:
        key = (
            opt.cut,
            round(opt.spacing_mm, 3),
            opt.rows,
            opt.cols,
            opt.rotated,
            opt.mixed_rotation,
            round(opt.panel_w, 2),
            round(opt.panel_h, 2),
        )
        if key not in dedup:
            dedup[key] = opt
        else:
            existing = dedup[key]
            for t in opt.tags:
                if t not in existing.tags:
                    existing.tags.append(t)

    unique_opts = list(dedup.values())
    if not unique_opts:
        return []

    if need_qty > 0:
        unique_opts.sort(
            key=lambda o: (
                not o.dfm_safe,
                not o.within_100x100,
                o.total_cost_cny,
                o.surplus,
                -o.utilization,
            )
        )
    else:
        unique_opts.sort(
            key=lambda o: (
                not o.dfm_safe,
                not o.within_100x100,
                -o.utilization,
                o.total_cost_cny,
            )
        )

    selected = unique_opts[:top_k]
    min_total_cost = min(o.total_cost_cny for o in selected) if selected else 0.0
    for idx, opt in enumerate(selected):
        reasons: list[str] = []
        if idx == 0 and opt.dfm_safe:
            opt.recommended = True
            if opt.dfm_safe and has_vcut_edge_conflict and opt.cut == "stamp":
                reasons.append("自动切换邮票孔规避板边 <0.40mm 切伤风险")
            elif opt.within_100x100:
                reasons.append("卡入 100×100mm 特价打样尺寸框")
            if need_qty > 0:
                if opt.total_cost_cny <= min_total_cost + 1e-6:
                    reasons.append(
                        f"满足 {need_qty} 片需求且总料费最低（¥{opt.total_cost_cny:.2f}，余 {opt.surplus} 片）"
                    )
                else:
                    reasons.append(
                        f"满足 {need_qty} 片需求（面积料费估算 ¥{opt.total_cost_cny:.2f}，余 {opt.surplus} 片），实际价格与拼板费需另核"
                    )
            else:
                reasons.append(f"材料利用率 {opt.utilization * 100:.1f}%")
        else:
            if opt.within_100x100:
                reasons.append("满足 <=100×100mm 打样尺寸上限")
            if opt.cut == "stamp" and spec.cut == CutType.VCUT:
                reasons.append(f"邮票孔间距 {opt.spacing_mm:g}mm，需核对悬挑接口与敏感铜皮")
            if "高利用率" in opt.tags:
                reasons.append(f"单板装载 {opt.per_panel} 片/板（利用率 {opt.utilization * 100:.1f}%）")
            if "统一0°极性" in opt.tags and not opt.rotated and not opt.mixed_rotation:
                reasons.append("全板 0° 统一朝向，便于 SMT 贴装与极性目检")
            if not opt.dfm_safe and opt.dfm_issues:
                reasons.append(f"工艺风险：{opt.dfm_issues[0]}")
            if not reasons:
                reasons.append(f"均摊料费 ¥{opt.unit_cost_cny:.2f}/片")
        opt.reason = "；".join(reasons)

    return selected


def _free_intervals(length: float, blocked: list[tuple[float, float]], min_span: float = 5.0) -> list[tuple[float, float]]:
    """从 [0, length] 中扣除 blocked 区间，返回所有长度 >= min_span 的安全无铜区间。"""
    if length < min_span:
        return []
    merged: list[tuple[float, float]] = []
    for a, b in sorted((max(0.0, x), min(length, y)) for x, y in blocked if y > 0 and x < length):
        if not merged or a > merged[-1][1]:
            merged.append((a, b))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
    free: list[tuple[float, float]] = []
    cur = 0.0
    for a, b in merged:
        if a - cur >= min_span:
            free.append((round(cur, 2), round(a, 2)))
        cur = max(cur, b)
    if length - cur >= min_span:
        free.append((round(cur, 2), round(length, 2)))
    return free


def plan_smt_craft_rails(
    panel_w: float,
    panel_h: float,
    rail_mm: float = 5.0,
    *,
    board_w: float | None = None,
    board_h: float | None = None,
    geo: Any = None,
    stamp_keepout_mm: float = 1.0,
    stamp_bridge_width_mm: float = 5.0,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成嘉立创 SMT 产线级工艺边配置（非对称 Mark 点 + 定位孔 + 邮票孔避铜安全区）。

    规范依据（嘉立创 SMT 工艺）：
      - 工艺边宽度 >= 5.0 mm 时支持自动上料轨道夹持
      - 3 枚非对称光学 Mark 点（直径 1.0 mm 实心铜盘 + 2.0 mm 阻焊开窗），防 180° 贴反
      - 4 枚 2.0 mm NPTH 工艺定位孔，位于四角工艺边内侧
      - 邮票孔桥接（5 孔 × 0.55 mm 孔径 / 0.85 mm 孔距，总宽 ~5 mm）自动避开距板边 <= 1.0 mm 的焊盘/过孔
    """
    min_smt_rail = min_rail_mm(cfg, for_smt=True)
    smt_ready = rail_mm >= min_smt_rail - 1e-9
    half_r = round(rail_mm / 2.0, 2)
    fiducials: list[dict[str, Any]] = []
    tooling_holes: list[dict[str, Any]] = []
    if smt_ready and panel_w > 2 * rail_mm + 5.0 and panel_h > 2 * rail_mm + 5.0:
        # 3 点非对称 Mark 点（左上角沿 X 偏移 +2.0mm 防 180° 防呆）
        fiducials = [
            {"id": "FID1", "x": half_r, "y": half_r, "pad_mm": 1.0, "mask_mm": 2.0, "corner": "bottom_left"},
            {"id": "FID2", "x": round(panel_w - half_r, 2), "y": half_r, "pad_mm": 1.0, "mask_mm": 2.0, "corner": "bottom_right"},
            {"id": "FID3", "x": round(half_r + 2.0, 2), "y": round(panel_h - half_r, 2), "pad_mm": 1.0, "mask_mm": 2.0, "corner": "top_left_asymmetric"},
        ]
        inset = round(max(half_r + 3.5, 6.0), 2)
        tooling_holes = [
            {"id": "TH1", "x": inset, "y": half_r, "drill_mm": 2.0, "plated": False},
            {"id": "TH2", "x": round(panel_w - inset, 2), "y": half_r, "drill_mm": 2.0, "plated": False},
            {"id": "TH3", "x": inset, "y": round(panel_h - half_r, 2), "drill_mm": 2.0, "plated": False},
            {"id": "TH4", "x": round(panel_w - inset, 2), "y": round(panel_h - half_r, 2), "drill_mm": 2.0, "plated": False},
        ]

    stamp_zones: dict[str, Any] = {}
    if geo is not None:
        bw = float(board_w if board_w is not None else geo.board.width)
        bh = float(board_h if board_h is not None else geo.board.height)
        blocked: dict[str, list[tuple[float, float]]] = {"bottom": [], "top": [], "left": [], "right": []}
        margin = stamp_keepout_mm

        for pad in getattr(geo, "pads", []):
            hw, hh = pad.w / 2.0 + margin, pad.h / 2.0 + margin
            if pad.y - hh <= 0.0:
                blocked["bottom"].append((pad.x - hw, pad.x + hw))
            if pad.y + hh >= bh:
                blocked["top"].append((pad.x - hw, pad.x + hw))
            if pad.x - hw <= 0.0:
                blocked["left"].append((pad.y - hh, pad.y + hh))
            if pad.x + hw >= bw:
                blocked["right"].append((pad.y - hh, pad.y + hh))

        for via in getattr(geo, "vias", []):
            r = via.pad / 2.0 + margin
            if via.y - r <= 0.0:
                blocked["bottom"].append((via.x - r, via.x + r))
            if via.y + r >= bh:
                blocked["top"].append((via.x - r, via.x + r))
            if via.x - r <= 0.0:
                blocked["left"].append((via.y - r, via.y + r))
            if via.x + r >= bw:
                blocked["right"].append((via.y - r, via.y + r))

        for side, length in (("bottom", bw), ("top", bw), ("left", bh), ("right", bh)):
            zones = _free_intervals(length, blocked[side], min_span=stamp_bridge_width_mm)
            recommended_center = round((zones[0][0] + zones[0][1]) / 2.0, 2) if zones else None
            stamp_zones[side] = {
                "safe_intervals_mm": zones,
                "recommended_center_mm": recommended_center,
                "safe": bool(zones),
            }

    return {
        "rail_mm": round(float(rail_mm), 2),
        "smt_ready": smt_ready,
        "fiducials": fiducials,
        "tooling_holes": tooling_holes,
        "stamp_hole_spec": {"hole_mm": 0.55, "pitch_mm": 0.85, "holes_per_bridge": 5},
        "stamp_safe_zones": stamp_zones,
    }
