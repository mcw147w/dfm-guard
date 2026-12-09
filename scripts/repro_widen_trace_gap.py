"""复现问题：WIDEN_TRACE 加宽走线撞上邻线，复扫却查不出来。

构造：两条平行异网走线，间距 0.12 mm，其中一条线宽 0.08（低于 0.10 下限）。
修复会把线宽加宽到 0.10，此时两线间距变成 0.10 mm —— 铜本身可能已经贴上。
但因为没有走线间距规则，复扫报"已解决"且"零回归"。

预期：修之前这个 case 会表现为「假修复」。
"""

import sys

sys.stdout.reconfigure(encoding="utf-8")

from dfm_agent.config import load_config
from dfm_agent.models import Board, Geometry, Point, Track
from dfm_agent.scanner import scan

cfg = load_config()

# 两条平行线：y=10 与 y=10.12，线宽都是 0.08
# 边到边间距 = 10.12 - 10 - 0.04 - 0.04 = 0.04 mm  （已经非常贴近）
geo = Geometry(
    board=Board(width=50.0, height=40.0),
    tracks=[
        Track("T_SIG", "SIG", 0.08, [Point(10.0, 10.00), Point(30.0, 10.00)]),
        Track("T_GND", "GND", 0.08, [Point(10.0, 10.12), Point(30.0, 10.12)]),
    ],
    nets={"SIG": 2, "GND": 2},
)

result = scan(geo, cfg=cfg)
print("=== 扫描结果 ===")
for v in result.violations:
    print(f"  [{v.severity.value}] {v.rule_id}: {v.message}")

print(f"\n检出规则: {result.by_rule()}")
print(f"走线间距规则是否触发: {'是' if any('track' in r for r in result.by_rule()) else '否 ← 漏洞'}")

# 模拟加宽后
print("\n=== 模拟加宽到 0.10 后 ===")
geo2 = Geometry(
    board=Board(width=50.0, height=40.0),
    tracks=[
        Track("T_SIG", "SIG", 0.10, [Point(10.0, 10.00), Point(30.0, 10.00)]),
        Track("T_GND", "GND", 0.10, [Point(10.0, 10.12), Point(30.0, 10.12)]),
    ],
    nets={"SIG": 2, "GND": 2},
)
r2 = scan(geo2, cfg=cfg)
print(f"  加宽后检出: {r2.by_rule() if r2.by_rule() else '零违例'}")
print(f"  两线实际铜间距: 10.12-10.00-0.05-0.05 = 0.020 mm  ← 若板厂下限 0.10 即已违规")
print(f"  工具是否报出: {'是' if r2.violations else '否 ← 假修复，漏报'}")
