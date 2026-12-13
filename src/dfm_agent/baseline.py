"""DFM 基线快照与回归告警。

核心问题：工程师改完板子，不知道「这次改动有没有把原本合格的地方改坏」。

现有 DFM 工具全都在做「当前状态检查」，没有一个做「变化检测」。
本模块实现：

  dfm-guard baseline save  board.eprj3   # 存基线
  # ... 改板 ...
  dfm-guard baseline diff  board.eprj3   # 对比

输出三类变化：
  退化（regressed）：原本合格/更轻，现在不合格/更重  <- 改坏的
  改善（fixed）    ：原本不合格，现在合格/更轻        <- 改好的
  新增（new）      ：原本不存在这个对象的违例
  消失（gone）     ：原本有违例，现在对象都没了

为什么我们能做而别人做不了：
  基线对比要求「同一输入两次扫描产出可比较的结果」。
  大多数工具的输出带时间戳、随机 ID、非稳定排序，根本没法定基线。
  本项目的 --deterministic 模式已经解决了这个问题，基线只是自然延伸。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import ScanResult, Severity

BASELINE_VERSION = 1


@dataclass
class BaselineMeta:
    """基线文件的元信息。"""

    created_at: str
    tool_version: str
    source: str
    board_w: float
    board_h: float
    violations: int
    fatal: int


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_snapshot(result: ScanResult, source: str = "",
                  tool_version: str = "") -> dict[str, Any]:
    """把扫描结果压成可做基线对比的快照。

    只保留「判据 + 位置 + 对象」——不含耗时、不含顺序依赖的字段。
    位置做 0.01mm 取整，避免浮点抖动导致假差异。
    """
    items = []
    for v in result.violations:
        loc = v.location
        items.append({
            "rule": v.rule_id,
            "sev": v.severity.value,
            "objects": sorted(v.objects),
            "measured": round(v.measured, 4) if v.measured is not None else None,
            "limit": round(v.limit, 4) if v.limit is not None else None,
            "x": round(loc.x, 2) if loc else None,
            "y": round(loc.y, 2) if loc else None,
        })
    # 稳定排序，保证同输入同序列（只按真实存在且稳定的字段排）
    items.sort(key=lambda i: (
        i["rule"],
        tuple(i["objects"]),
        i["x"] if i["x"] is not None else -1e9,
        i["y"] if i["y"] is not None else -1e9,
        i["measured"] if i["measured"] is not None else -1e9,
    ))

    s = result.by_severity()
    return {
        "version": BASELINE_VERSION,
        "meta": {
            "created_at": _now(),
            "tool_version": tool_version,
            "source": source,
            "board_w": round(result.config_used.get("_board_w", 0), 4),
            "board_h": round(result.config_used.get("_board_h", 0), 4),
            "violations": len(result.violations),
            "fatal": s.get("fatal", 0),
        },
        "items": items,
    }


def _key(item: dict) -> str:
    """同一条违例的身份：规则 + 对象集合 + 位置（取整后）。"""
    raw = "|".join([
        item["rule"],
        ",".join(item["objects"]),
        f"{item['x']}" if item["x"] is not None else "?",
        f"{item['y']}" if item["y"] is not None else "?",
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class Delta:
    """一次基线对比的结果。"""

    regressed: list[dict] = field(default_factory=list)
    fixed: list[dict] = field(default_factory=list)
    added: list[dict] = field(default_factory=list)
    removed: list[dict] = field(default_factory=list)
    unchanged: int = 0
    base_meta: dict = field(default_factory=dict)

    @property
    def worse(self) -> int:
        return len(self.regressed) + len(self.added)

    @property
    def better(self) -> int:
        return len(self.fixed) + len(self.removed)

    @property
    def net(self) -> int:
        return self.better - self.worse

    def verdict(self) -> str:
        if self.worse == 0 and self.better > 0:
            return "纯改善"
        if self.worse > 0 and self.better == 0:
            return "纯退化"
        if self.worse > 0 and self.better > 0:
            return f"有进有退（净{'改善' if self.net >= 0 else '退化'} {abs(self.net)} 项）"
        return "无变化"

    def exit_code(self) -> int:
        """回归（变坏）时返回 1，供 CI 用。"""
        return 1 if self.worse > 0 else 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict(),
            "regressed": self.regressed,
            "fixed": self.fixed,
            "added": self.added,
            "removed": self.removed,
            "unchanged": self.unchanged,
            "net": self.net,
            "base_meta": self.base_meta,
        }


SEV_ORDER = {"fatal": 0, "cost": 1, "delay": 2}


def compare(base: dict, current: ScanResult) -> Delta:
    """对比基线与当前扫描结果，分类出退化/改善/新增/消失。"""
    base_items = base.get("items") or []
    cur_snap = make_snapshot(current)
    cur_items = cur_snap["items"]

    base_map = {_key(i): i for i in base_items}
    cur_map = {_key(i): i for i in cur_items}

    d = Delta(base_meta=base.get("meta") or {})

    for k, ci in cur_map.items():
        if k not in base_map:
            d.added.append(ci)
            continue
        bi = base_map[k]
        # 同一对象、同一规则 -> 比较 measured 与严重级
        bm = bi.get("measured")
        cm = ci.get("measured")
        bsev = SEV_ORDER.get(bi.get("sev"), 9)
        csev = SEV_ORDER.get(ci.get("sev"), 9)

        if bm is not None and cm is not None:
            if cm < bm - 1e-9 or csev < bsev:
                d.regressed.append({"before": bi, "after": ci})
            elif cm > bm + 1e-9 or csev > bsev:
                d.fixed.append({"before": bi, "after": ci})
            else:
                d.unchanged += 1
        elif csev < bsev:
            d.regressed.append({"before": bi, "after": ci})
        elif csev > bsev:
            d.fixed.append({"before": bi, "after": ci})
        else:
            d.unchanged += 1

    for k, bi in base_map.items():
        if k not in cur_map:
            d.removed.append(bi)

    # 稳定排序方便阅读
    d.regressed.sort(key=lambda x: (x["after"]["rule"], x["after"]["x"] or 0))
    d.fixed.sort(key=lambda x: (x["before"]["rule"], x["before"]["x"] or 0))
    d.added.sort(key=lambda i: (i["rule"], i["x"] or 0))
    d.removed.sort(key=lambda i: (i["rule"], i["x"] or 0))
    return d


# --------------------------------------------------------------------------
# 存取
# --------------------------------------------------------------------------
DEFAULT_BASELINE_NAME = ".dfm-baseline.json"


def save_baseline(snapshot: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return p


def load_baseline(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"基线文件不存在: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("version") != BASELINE_VERSION:
        raise ValueError(
            f"基线版本不匹配：文件为 v{data.get('version')}，"
            f"当前要求 v{BASELINE_VERSION}"
        )
    return data
