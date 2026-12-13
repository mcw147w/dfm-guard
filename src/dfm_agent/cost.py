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

from .config import load_jlc_spec_2026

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

    if finish == "enig":
        finish_fee = 0.0 if layers >= 6 else 120.0
    else:
        finish_fee = SURFACE_FINISH.get(finish, 0.0)
    finish_cost = area_m2 * finish_fee * qty
    if finish == "osp":
        notes.append("OSP 免表面处理费，比无铅喷锡省约 10%")
    elif finish == "enig":
        if layers >= 6:
            notes.append("沉金（6 层及以上官方免费）")
        else:
            notes.append(f"沉金（{layers} 层板需另计沉金费，保守按 +{finish_fee:.0f} 元/㎡ 估算）")
    else:
        notes.append(f"无铅喷锡 +{finish_fee:.0f} 元/㎡")

    fab_spec = load_fab_spec()
    special_box = fab_spec.get("special_tier_box_mm") or [100.0, 100.0]
    if width_mm <= float(special_box[0]) + 1e-6 and height_mm <= float(special_box[1]) + 1e-6 and qty == 5 and layers <= 4:
        special_cny = 5.0 if layers <= 2 else 20.0
        notes.append(
            f"命中 ≤{float(special_box[0]):.0f}×{float(special_box[1]):.0f}mm 特价框：国内站单款常规 5 片打样可关注 ¥{special_cny:.0f} 特价档（多款混拼/特殊工艺除外），上表按面积单价估算"
        )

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


# ---------------------------------------------------------------------------
# 第 6 轮升级：嘉立创 6 大表面处理 / 铜厚 / 阻焊色 / 阶梯批量全景比价矩阵
# ---------------------------------------------------------------------------

_FINISH_META: list[tuple[str, str, float, int, str]] = [
    ("hasl_leaded", "有铅喷锡 (HASL)", 0.0, 0, "成本最低，不满足 RoHS 无铅要求"),
    ("hasl_leadfree", "无铅喷锡 (Lead-Free HASL)", 15.0, 0, "性价比高，满足 RoHS，推荐常规板"),
    ("enig_1u", "沉金 1U\" (ENIG)", 120.0, 1, "焊盘平整度极佳，BGA/QFN 细间距首选"),
    ("osp", "OSP 抗氧化", 10.0, 0, "平整度好且低成本，但保存期短（建议 3 个月内贴片）"),
]

# 规范表不可用时仍能完成量级估算，不阻断报价链路
_FAB_SPEC_FALLBACK: dict[str, Any] = {
    "special_tier_box_mm": [100.0, 100.0],
    "oversize_surcharge": {"area_threshold_cm2": 650.0, "fee_usd": 57.46},
    "finishes_cny_surcharge": {
        "hasl_leaded": {"surcharge_cny": 0.0, "extra_days": 0, "tier_5pcs_2l_100x100_cny": 5.0},
        "hasl_leadfree": {"surcharge_cny": 15.0, "extra_days": 0, "tier_5pcs_2l_100x100_cny": 15.0},
        "osp": {"surcharge_cny": 10.0, "extra_days": 0},
        "enig_1u": {"surcharge_cny": 120.0, "extra_days": 1},
    },
}


def _merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def load_fab_spec() -> dict[str, Any]:
    """加载 pcb_fabrication 规范段，文件不可用时回退内置默认值。"""
    loaded = load_jlc_spec_2026().get("pcb_fabrication")
    return _merge_dict(_FAB_SPEC_FALLBACK, loaded if isinstance(loaded, dict) else {})


def _finish_table(fab_spec: dict[str, Any]) -> list[tuple[str, str, float, int, str]]:
    loaded = fab_spec.get("finishes_cny_surcharge") or {}
    rows: list[tuple[str, str, float, int, str]] = []
    for fid, name, fee, extra_days, note in _FINISH_META:
        data = loaded.get(fid) or {}
        rows.append((
            fid,
            name,
            float(data.get("surcharge_cny", fee)),
            int(data.get("extra_days", extra_days)),
            note,
        ))
    return rows

_SOLDERMASK_TABLE: dict[str, tuple[str, float, int, str]] = {
    "green": ("绿油", 0.0, 0, "默认最快交期，绿油桥能力最强（≥0.10mm）"),
    "black": ("黑油", 0.0, 1, "吸光性强，阻焊桥需放宽且 AOI 难度略增"),
    "white": ("白油", 0.0, 1, "适合 LED 铝基板/反光场景，注意高温泛黄"),
    "matte_black": ("哑黑", 30.0, 2, "高端外观件常用，交期顺延约 2 天"),
    "blue": ("蓝油", 0.0, 1, "常规彩色油墨，交期顺延约 1 天"),
    "red": ("红油", 0.0, 1, "常规彩色油墨，交期顺延约 1 天"),
}


def compare_fab_matrix(
    width_mm: float,
    height_mm: float,
    *,
    layers: int = 2,
    thickness_mm: float = 1.6,
    copper_oz: float = 1.0,
    soldermask: str = "green",
    quantities: tuple[int, ...] = (5, 10, 30, 50, 100),
    region: str = "cn",
) -> dict[str, Any]:
    """生成嘉立创打样/小批量多工艺全景比价矩阵（表面处理 × 阶梯批量 × 铜厚 × 阻焊色）。"""
    if width_mm <= 0 or height_mm <= 0:
        raise ValueError("板框尺寸必须为正数")

    fab_spec = load_fab_spec()
    special_box = fab_spec.get("special_tier_box_mm") or [100.0, 100.0]
    special_w, special_h = float(special_box[0]), float(special_box[1])
    in_100 = (width_mm <= special_w + 1e-6 and height_mm <= special_h + 1e-6)
    area_m2 = (width_mm * height_mm) / 1_000_000.0
    area_cm2 = width_mm * height_mm / 100.0
    base_rate = 410.0 if layers <= 2 else (460.0 if layers <= 4 else 680.0)
    eng_fee = 0.0 if (in_100 and layers <= 4) else (50.0 if layers <= 2 else 150.0)
    copper_fee = 0.0 if copper_oz <= 1.0 else (180.0 if layers <= 2 else 320.0)
    mask_key = soldermask.lower() if soldermask.lower() in _SOLDERMASK_TABLE else "green"
    mask_name, mask_fee, mask_delay, mask_note = _SOLDERMASK_TABLE[mask_key]

    base_days = 2 if layers <= 2 else (3 if layers <= 4 else 5)
    if copper_oz > 1.0:
        base_days += 1
    if thickness_mm < 0.8 or thickness_mm > 2.0:
        base_days += 1

    process_warnings: list[str] = []
    if copper_oz >= 2.0:
        process_warnings.append("2oz 厚铜工艺建议将最小线宽/线距放宽至 0.15~0.20 mm，避免蚀刻侧蚀与加价")
    if mask_key in ("black", "matte_black", "white"):
        process_warnings.append(f"{mask_name}工艺阻焊桥成型能力弱于绿油，细间距 IC 建议启用 jlc_black_mask 预设扫描")
    if not in_100:
        process_warnings.append(
            f"当前尺寸 {width_mm:.1f}×{height_mm:.1f}mm 超出 "
            f"{special_w:.0f}×{special_h:.0f}mm 特价框，可评估缩板或拼板降本"
        )

    oversize = fab_spec.get("oversize_surcharge") or {}
    oversize_threshold = float(oversize.get("area_threshold_cm2", 650.0))
    oversize_fee = 0.0
    oversize_fee_cny = 0.0
    if area_cm2 > oversize_threshold + 1e-9:
        oversize_fee = float(oversize.get("fee_usd", 57.46))
        oversize_fee_cny = float(oversize.get("fee_cny", 400.0))
        if region == "intl":
            process_warnings.append(
                f"整板面积 {area_cm2:.1f} cm² > {oversize_threshold:.0f} cm²，触发超大板附加费 ${oversize_fee:.2f}"
            )
        else:
            process_warnings.append(
                f"整板面积 {area_cm2:.1f} cm² > {oversize_threshold:.0f} cm²，触发超大板附加费约 ¥{oversize_fee_cny:.0f}（海外站参考 ${oversize_fee:.2f}）"
            )

    finish_spec = fab_spec.get("finishes_cny_surcharge") or {}
    finishes: list[dict[str, Any]] = []
    for fid, fname, f_fee, f_delay, f_note in _finish_table(fab_spec):
        tiers: list[dict[str, Any]] = []
        tier_price = (finish_spec.get(fid) or {}).get("tier_5pcs_2l_100x100_cny")
        for q in quantities:
            if in_100 and q == 5 and layers <= 4 and copper_oz <= 1.0 and mask_key == "green" and fid in ("hasl_leaded", "hasl_leadfree"):
                if layers <= 2 and tier_price is not None:
                    total = float(tier_price)
                else:
                    total = 5.0 if layers <= 2 else 20.0
            else:
                # 批量阶梯折扣（模拟嘉立创小批量面积阶梯）
                discount = 1.0 if q <= 10 else (0.90 if q <= 30 else (0.82 if q <= 50 else 0.74))
                board_cost = area_m2 * q * base_rate * discount
                total = round(eng_fee + copper_fee + mask_fee + f_fee + oversize_fee_cny + max(20.0, board_cost), 2)
            tiers.append({
                "qty": q,
                "total_cny": round(total, 2),
                "unit_cny": round(total / max(1, q), 2),
            })
        finishes.append({
            "id": fid,
            "name": fname,
            "lead_days": base_days + mask_delay + f_delay,
            "surcharge_cny": f_fee,
            "note": f_note,
            "tiers": tiers,
        })

    return {
        "board": {"width_mm": round(width_mm, 2), "height_mm": round(height_mm, 2), "area_cm2": round(area_cm2, 2)},
        "spec": {
            "layers": layers,
            "thickness_mm": thickness_mm,
            "copper_oz": copper_oz,
            "soldermask": mask_key,
            "soldermask_name": mask_name,
            "soldermask_note": mask_note,
            "within_100x100": in_100,
            "special_tier_box_mm": [special_w, special_h],
            "oversize_threshold_cm2": oversize_threshold,
            "region": region,
            "oversize_surcharge_cny": oversize_fee_cny,
            "oversize_surcharge_usd": oversize_fee,
        },
        "finishes": finishes,
        "warnings": process_warnings,
        "note": "基于嘉立创公开工艺档位与面积阶梯估算，供设计阶段方案选型与成本对比，非实时 API 报价",
    }
