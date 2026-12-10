"""成本估算：把 DFM 违例换算成「钱」。

数据来源（嘉立创官方页面，2026-12 抓取）：
  https://www.jlc.com/portal/q7i47411.html  （6层板降价页）
  https://www.jlc.com/portal/q33i63612.html （板材调价页）
  https://www.jlc.com/portal/q33i63041.html （OSP 替换喷锡页）
  https://www.jlc.com/portal/vtechnology.html（工艺能力）

⚠️ 重要：这些是**公开页面上的单价**，不是 API 实时报价。
   实际价格以嘉立创下单系统为准，本模块只做**量级估算**，
   用于帮工程师判断「先修哪条更省钱」，不能当报价单用。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 单价表（元/平方米），来源见模块 docstring，抓取日期 2026-12-10
PRICE_PER_M2 = {
    "single_2layer": 410.0,   # 单/双面板，A1 板材 1.6mm 8 张布
    "4layer": 460.0,
}
# 表面处理附加（元/平方米）
SURFACE_FINISH = {
    "hasl_leadfree": 30.0,   # 无铅喷锡
    "osp": 0.0,              # OSP 免费，且比喷锡省约 10%
    "enig": 0.0,             # 6 层沉金，官方免费
}
# 返工成本（元），被板厂退回改设计的机会成本
REWORK_BASE_CNY = 200.0


@dataclass
class CostEstimate:
    """一次成本估算结果（全部为保守量级值）。"""

    area_m2: float
    layers: int
    qty: int
    board_cost_cny: float
    finish: str
    finish_cost_cny: float
    #: 若修掉致命项可避免的返工成本（保守估计）
    avoidable_rework_cny: float
    notes: list[str]

    @property
    def total_cny(self) -> float:
        return self.board_cost_cny + self.finish_cost_cny

    def to_dict(self) -> dict[str, Any]:
        return {
            "area_m2": round(self.area_m2, 6),
            "layers": self.layers,
            "qty": self.qty,
            "board_cost_cny": round(self.board_cost_cny, 2),
            "finish": self.finish,
            "finish_cost_cny": round(self.finish_cost_cny, 2),
            "total_cny": round(self.total_cny, 2),
            "avoidable_rework_cny": round(self.avoidable_rework_cny, 2),
            "notes": self.notes,
        }


def estimate(
    width_mm: float,
    height_mm: float,
    layers: int = 2,
    qty: int = 5,
    finish: str = "osp",
    fatal_count: int = 0,
) -> CostEstimate:
    """估算这块板的下单成本。

    Args:
        width_mm/height_mm: 板框尺寸
        layers: 层数（决定单价档）
        qty: 片数
        finish: 表面处理 hasl_leadfree / osp / enig
        fatal_count: 致命违例数（用于估返工风险）
    """
    area_m2 = (width_mm / 1000.0) * (height_mm / 1000.0)
    notes: list[str] = []

    if layers <= 2:
        unit = PRICE_PER_M2["single_2layer"]
        notes.append(f"{layers} 层，按单/双面板 {unit:.0f} 元/㎡")
    else:
        unit = PRICE_PER_M2["4layer"]
        notes.append(f"{layers} 层，按 4 层板 {unit:.0f} 元/㎡（6 层及以上价格另计）")

    board_cost = area_m2 * unit * qty

    finish_fee = SURFACE_FINISH.get(finish, 0.0)
    finish_cost = area_m2 * finish_fee * qty
    if finish == "osp":
        notes.append("OSP 免表面处理费，比无铅喷锡省约 10%")
    elif finish == "enis" or finish == "enig":
        notes.append("沉金（6 层以上官方免费）")
    else:
        notes.append(f"无铅喷锡 +{finish_fee:.0f} 元/㎡")

    # 返工成本：每有致命项，估计一次改版 + 重新打样
    rework = REWORK_BASE_CNY * qty if fatal_count > 0 else 0.0
    if fatal_count:
        notes.append(
            f"存在 {fatal_count} 条致命项，保守估计一次改版返工 ≈ {rework:.0f} 元"
        )

    return CostEstimate(
        area_m2=area_m2, layers=layers, qty=qty,
        board_cost_cny=board_cost, finish=finish,
        finish_cost_cny=finish_cost,
        avoidable_rework_cny=rework,
        notes=notes,
    )


def compare_finish(width_mm: float, height_mm: float,
                   layers: int = 2, qty: int = 5) -> list[dict]:
    """对比不同表面处理的成本，给出省钱建议。"""
    rows = []
    for f in ("hasl_leadfree", "osp"):
        e = estimate(width_mm, height_mm, layers, qty, f)
        rows.append({
            "finish": f,
            "finish_cost_cny": round(e.finish_cost_cny, 2),
            "total_cny": round(e.total_cny, 2),
        })
    if len(rows) == 2:
        save = rows[0]["total_cny"] - rows[1]["total_cny"]
        rows[1]["saving_vs_hasl_cny"] = round(save, 2)
    return rows
