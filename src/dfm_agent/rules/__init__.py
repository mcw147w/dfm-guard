"""规则包入口：import 本模块即完成全部规则注册。

注册顺序决定报告中的输出顺序，保持稳定以便回归测试。
"""

from __future__ import annotations

from .base import Rule, RuleRegistry, register, registry

# 导入即注册（顺序 = 报告中规则的排列顺序）
from .clearance import ClearancePadPad, ClearanceViaVia, DrillToCopper, ViaToPad  # noqa: F401
from .annular import ViaAnnularRing  # noqa: F401
from .track_clearance import ClearanceTrack  # noqa: F401
from .soldermask import PasteAperture, SilkOnPad, SoldermaskBridge  # noqa: F401
from .geometry import (  # noqa: F401
    BoardEdgeMargin,
    PanelSpacing,
    TraceWidth,
    VcutMargin,
)
from .physics import CreepageClearance, TraceCurrent  # noqa: F401

__all__ = [
    "Rule",
    "RuleRegistry",
    "registry",
    "register",
]
