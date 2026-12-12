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


# ---------------------------------------------------------------------------
# 违例级加价与交期影响估算（公开工艺档位量级参考，非实时报价）
# ---------------------------------------------------------------------------
_RULE_IMPACT_TABLE: dict[str, tuple[float, int, str]] = {
    # rule_id: (单单工艺加价估算 CNY, 典型 EQ/返工延期工作日, 说明)
    "trace_width": (50.0, 0, "细线宽精密工艺档位（<0.10mm 触发加价与良率风险）"),
    "clearance_pad_pad": (50.0, 0, "精密焊盘间距档位（过近易连锡/退单）"),
    "clearance_via_pad": (50.0, 0, "精密孔盘间距档位"),
    "clearance_track_track": (50.0, 0, "细线距精密蚀刻档位"),
    "clearance_track_pad": (50.0, 0, "线盘精密间距档位"),
    "annular_ring": (50.0, 0, "小环宽精密钻孔档位（易破环报废）"),
    "drill_to_copper": (50.0, 0, "孔壁到铜精密间距档位"),
    "soldermask_bridge": (30.0, 1, "阻焊桥过窄（需 EQ 确认或取消阻焊桥）"),
    "board_edge_margin": (30.0, 1, "铜/孔距板边过近（铣边露铜风险，需 EQ 确认）"),
    "panel_spacing": (30.0, 1, "拼板铣槽间距不足（工艺调整与 EQ 确认）"),
    "vcut_margin": (30.0, 1, "V-CUT 余量不足（需改邮票孔或工程确认）"),
    "silk_on_pad": (0.0, 1, "丝印压焊盘（EQ 确认或板厂自动削丝印）"),
    "paste_aperture": (0.0, 1, "钢网开窗比异常（SMT 工程确认）"),
}


@dataclass
class ViolationImpactItem:
    """单类规则违例对应的成本与交期影响（按规则去重计费）。"""

    rule_id: str
    severity: str
    count: int
    surcharge_cny: float
    delay_days: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "count": self.count,
            "surcharge_cny": round(self.surcharge_cny, 2),
            "delay_days": self.delay_days,
            "reason": self.reason,
        }


@dataclass
class ViolationImpact:
    """整板违例的汇总加价、返工风险与交期影响（确定性输出）。"""

    surcharge_cny: float
    rework_risk_cny: float
    delay_days: int
    items: list[ViolationImpactItem]
    note: str = "基于嘉立创公开工艺档位与典型 EQ/返工周期的保守量级估算，非实时 API 报价"

    def to_dict(self) -> dict[str, Any]:
        return {
            "surcharge_cny": round(self.surcharge_cny, 2),
            "rework_risk_cny": round(self.rework_risk_cny, 2),
            "delay_days": self.delay_days,
            "items": [it.to_dict() for it in self.items],
            "note": self.note,
        }


def estimate_violation_impact(violations: list[Any], qty: int = 5) -> ViolationImpact:
    """将扫描违例清单换算为确定性的工艺加价、返工风险与交期顺延（工作日）。

    同一规则命中多处时按单份工程单去重计一次工艺档位加价，避免线性夸大；
    若存在任意 fatal 违例，按改版重打样计保守返工风险与交期顺延（≥3 工作日）。
    """
    if not violations:
        return ViolationImpact(
            surcharge_cny=0.0,
            rework_risk_cny=0.0,
            delay_days=0,
            items=[],
        )

    sev_rank = {"fatal": 0, "cost": 1, "delay": 2}
    grouped: dict[str, list[Any]] = {}
    for v in violations:
        grouped.setdefault(v.rule_id, []).append(v)

    items: list[ViolationImpactItem] = []
    total_surcharge = 0.0
    max_delay = 0
    fatal_rules = 0

    for rid in sorted(grouped.keys()):
        vs = grouped[rid]
        sevs = [v.severity.value if hasattr(v.severity, "value") else str(v.severity) for v in vs]
        top_sev = min(sevs, key=lambda s: sev_rank.get(s, 9))
        base_fee, base_delay, reason = _RULE_IMPACT_TABLE.get(
            rid, (30.0 if top_sev == "cost" else 0.0, 1 if top_sev == "delay" else 0, "工艺边界需人工确认")
        )

        if top_sev == "fatal":
            fatal_rules += 1
            item_fee = 0.0
            item_delay = max(base_delay, 3)
        elif top_sev == "cost":
            item_fee = base_fee
            item_delay = base_delay
        else:
            item_fee = 0.0
            item_delay = max(base_delay, 1)

        total_surcharge += item_fee
        max_delay = max(max_delay, item_delay)
        items.append(ViolationImpactItem(
            rule_id=rid,
            severity=top_sev,
            count=len(vs),
            surcharge_cny=item_fee,
            delay_days=item_delay,
            reason=reason,
        ))

    items.sort(key=lambda x: (sev_rank.get(x.severity, 9), -x.surcharge_cny, x.rule_id))
    rework_risk = REWORK_BASE_CNY * max(1, qty) if fatal_rules > 0 else 0.0

    return ViolationImpact(
        surcharge_cny=total_surcharge,
        rework_risk_cny=rework_risk,
        delay_days=max_delay,
        items=items,
    )
