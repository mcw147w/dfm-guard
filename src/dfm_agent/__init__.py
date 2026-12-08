"""dfm-guard: 嘉立创产线工艺边界的板级 DFM 预检 Agent。

# 嘉立创EDA AI生态热身赛
"""

__version__ = "0.1.0"

from .config import ConfigError, load_config
from .extractor import ExtractError, load_geometry
from .models import (
    Board,
    Fix,
    FixAction,
    Geometry,
    Pad,
    Point,
    ScanResult,
    Severity,
    Silkscreen,
    Track,
    Via,
    Violation,
)
from .scanner import available_rules, scan

__all__ = [
    "Board",
    "ConfigError",
    "ExtractError",
    "Fix",
    "FixAction",
    "Geometry",
    "Pad",
    "Point",
    "ScanResult",
    "Severity",
    "Silkscreen",
    "Track",
    "Via",
    "Violation",
    "__version__",
    "available_rules",
    "load_config",
    "load_geometry",
    "scan",
]
