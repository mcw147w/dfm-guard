"""共享网络语义分类词表（单一事实来源）。

供 fixer（防收窄保护）、local_context（AI 局部物理拓扑护栏）与 physics 规则说明复用。
注意：本词表仅用于保护与提醒，**绝不**作为 trace_current / creepage_clearance 的默认电流或电压猜测依据。
"""

from __future__ import annotations

from typing import Any

POWER_NET_TOKENS: tuple[str, ...] = (
    "VCC",
    "VDD",
    "VBAT",
    "VBUS",
    "PWR",
    "POWER",
    "GND",
    "3V3",
    "3.3V",
    "5V",
    "12V",
    "24V",
    "VIN",
    "VOUT",
    "AVCC",
    "DVCC",
    "AGND",
    "DGND",
)

DIFF_PAIR_TOKENS: tuple[str, ...] = (
    "USB",
    "D+",
    "D-",
    "DP",
    "DM",
    "DIFF",
    "HDMI",
    "ETH",
    "PCIE",
    "MIPI",
    "LVDS",
    "CANH",
    "CANL",
    "RS485",
    "90R",
    "100R",
)

CLOCK_RF_TOKENS: tuple[str, ...] = (
    "CLK",
    "XTAL",
    "OSC",
    "RF",
    "ANT",
    "50R",
    "SWD",
    "JTAG",
)

PROTECTED_NET_TOKENS: tuple[str, ...] = (
    *DIFF_PAIR_TOKENS,
    *CLOCK_RF_TOKENS,
    *POWER_NET_TOKENS,
)


def is_power_net_name(net: str | None) -> bool:
    u = str(net or "").strip().upper()
    if not u:
        return False
    return any(tok in u for tok in POWER_NET_TOKENS)


def is_protected_net_name(net: str | None) -> bool:
    u = str(net or "").strip().upper()
    if not u:
        return False
    return any(tok in u for tok in PROTECTED_NET_TOKENS)


def is_protected_trace(tr: Any) -> bool:
    """判断走线是否疑似电源/大电流/阻抗/差分线，避免自动收窄破坏电气性能。"""
    if float(getattr(tr, "width", 0.0)) >= 0.50:
        return True
    return is_protected_net_name(getattr(tr, "net", ""))
