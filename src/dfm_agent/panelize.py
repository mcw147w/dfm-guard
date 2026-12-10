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

MIL_PER_MM = 1.0 / 0.0254


class CutType(str, Enum):
    VCUT = "vcut"        # V 割
    STAMP = "stamp"      # 邮票孔
    NONE = "none"        # 铣槽分离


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

    def validate(self) -> list[str]:
        """检查规格自身是否合法，返回问题列表。"""
        problems = []
        if self.max_w <= 0 or self.max_h <= 0:
            problems.append("拼板最大尺寸必须为正")
        if self.rail < 0:
            problems.append("工艺边不能为负")
        if self.rail < 3.0:
            problems.append(f"工艺边 {self.rail}mm < 官方最小 3mm")
        if self.cut == CutType.STAMP and self.spacing < 1.6:
            problems.append(f"邮票孔间距 {self.spacing}mm < 官方最小 1.6mm")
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


def _row_capacity(usable_w: float, board_w: float, spacing: float) -> int:
    """一行能放几块（给定单块宽度）。"""
    if board_w <= 0:
        return 0
    n = math.floor((usable_w + spacing) / (board_w + spacing))
    return max(0, n)


def solve_grid(board_w: float, board_h: float, spec: PanelSpec) -> PackingResult:
    """求最优行式网格排布。

    思路：枚举「旋转行数 a」与「未旋转行数 b」的所有组合，
    对每种组合算能放多少行、每行几块，取总数最大者。
    因为行式布局的搜索空间是二维整数，枚举是**精确最优**。

    行高约束：
      a * board_h + b * board_w + (a+b-1) * spacing <= usable_h
    """
    if board_w <= 0 or board_h <= 0:
        return PackingResult(ok=False, reason="单板尺寸非法")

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

    best = None  # (total, a, b, rows_list)

    max_a = int(usable_h // (board_h + spec.spacing)) + 1 if cols_n else 0
    max_b = int(usable_h // (board_w + spec.spacing)) + 1 if cols_r else 0

    for a in range(0, max_a + 1):
        # a 行不旋转
        if a > 0 and cols_n == 0:
            continue
        used_h_a = a * board_h + max(0, a - 1) * spec.spacing
        if a > 0 and used_h_a > usable_h:
            continue
        # 剩余高度留给旋转行
        remain = usable_h - used_h_a
        if a > 0:
            remain -= spec.spacing  # 与下一行之间要间距
        if remain < 0:
            continue
        if cols_r > 0:
            b = int((remain + spec.spacing) // (board_w + spec.spacing))
        else:
            b = 0
        b = max(0, b)

        total = a * cols_n + b * cols_r
        if total <= 0:
            continue
        if best is None or total > best[0]:
            rows = []
            for _ in range(a):
                rows.append(Row(rotated=False, count=cols_n,
                                board_w=board_w, board_h=board_h))
            for _ in range(b):
                rows.append(Row(rotated=True, count=cols_r,
                                board_w=board_h, board_h=board_w))
            best = (total, rows)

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

    total, rows = best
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
                  spec: PanelSpec, price_per_m2: float = 410.0,
                  max_surplus_ratio: float = 0.30) -> QtyPlan | None:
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
    if board_w <= 0 or board_h <= 0 or need_qty <= 0:
        return None

    usable_w = spec.max_w - 2 * spec.rail
    usable_h = spec.max_h - 2 * spec.rail
    if usable_w <= 0 or usable_h <= 0:
        return None

    best: QtyPlan | None = None

    for rotated in ((False, True) if spec.allow_rotate else (False,)):
        bw = board_h if rotated else board_w
        bh = board_w if rotated else board_h
        max_c = int((usable_w + spec.spacing) // (bw + spec.spacing))
        max_r = int((usable_h + spec.spacing) // (bh + spec.spacing))
        if max_c <= 0 or max_r <= 0:
            continue
        for r in range(1, max_r + 1):
            for c in range(1, max_c + 1):
                per = r * c
                if per <= 0:
                    continue
                panels = math.ceil(need_qty / per)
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
                       spec: PanelSpec, price_per_m2: float = 410.0) -> dict:
    """对比「最大利用率方案」与「按订单量最优方案」的成本差。"""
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
    if spec.cut != CutType.VCUT:
        return []   # 邮票孔模式不产生 V-CUT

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
               price_per_m2: float = 410.0) -> dict:
    """算拼板的经济性：需要几块拼板、材料利用率、成本对比。

    对比基准：不拼板（一片一片做）—— 通常是打样场景；
    拼板的价值在量产：减少贴片次数、提升材料利用率、降低单价。
    """
    if not result.ok or result.total <= 0:
        return {"ok": False, "reason": result.reason}

    per_panel = result.total
    panels_needed = math.ceil(need_qty / per_panel)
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
    }


def to_panelize_record(result: PackingResult, spec: PanelSpec) -> dict:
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

    return {
        "on": True,
        "row": rows_n,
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
