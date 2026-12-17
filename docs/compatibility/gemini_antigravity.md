# MCP 兼容实测记录：Gemini / Antigravity MCP Stdio

> 本记录由 `python scripts/agent_demo.py --write-md ...` **真实执行** `dfm-guard mcp`（stdio JSON-RPC 2.0）自动生成。
> 执行时间：`2026-12-16 14:07:14 UTC` · 协议版本：`2024-11-05` · 暴露工具数：`14` · 整链验收：**PASS**。

## 四步固定闭环实测结果

| 步骤 | MCP 工具 | 关键入参 | 实测输出摘要 | 状态 |
|---:|---|---|---|---|
| 1 | `dfm_scan` | `{"geometry_path": "cases/case1_clearance/extracted.json", "apply_fixes": false}` | `total=3, fatal=3` | **PASS** |
| 2 | `dfm_scan (apply_fixes=True)` | `{"geometry_path": "cases/case1_clearance/extracted.json", "apply_fixes": true}` | `applied=3/3` | **PASS** |
| 3 | `post-fix verification` | `{"check": "after_summary.fatal == 0"}` | `after_total=0, after_fatal=0` | **PASS** |
| 4 | `panelize_solve` | `{"board_w": 40.0, "board_h": 30.0, "qty": 30, "cut": "vcut"}` | `TOP-3 plans generated` | **PASS** |

## 第 4 步拼板推荐 TOP-3（40×30 mm，目标 30 片）

```json
[
  {
    "plan_id": "special_100x100",
    "title": "100×100mm 特价框方案",
    "cut": "vcut",
    "spacing_mm": 0.0,
    "rail_mm": 5.0,
    "rows": 3,
    "cols": 2,
    "rotated": false,
    "mixed_rotation": false,
    "per_panel": 6,
    "panels_needed": 5,
    "produced": 30,
    "surplus": 0,
    "panel_w": 90.0,
    "panel_h": 100.0,
    "within_100x100": true,
    "utilization": 0.8,
    "eval_qty": 30,
    "total_cost_cny": 18.45,
    "unit_cost_cny": 0.615,
    "dfm_safe": true,
    "dfm_issues": [],
    "tags": [
      "100×100特价框"
    ],
    "recommended": true,
    "reason": "卡入 100×100mm 特价打样尺寸框；满足 30 片需求（面积料费估算 ¥18.45，余 0 片；实际可享 100×100 特价档，注意多子板拼板费规则）",
    "cost_note": "仅板材面积估算，不含工程费、表面处理、运费及阶梯价"
  },
  {
    "plan_id": "qty_optimal",
    "title": "按 30 片订单最省料方案",
    "cut": "vcut",
    "spacing_mm": 0.0,
    "rail_mm": 5.0,
    "rows": 6,
    "cols": 5,
    "rotated": false,
    "mixed_rotation": false,
    "per_panel": 30,
    "panels_needed": 1,
    "produced": 30,
    "surplus": 0,
    "panel_w": 210.0,
    "panel_h": 190.0,
    "within_100x100": false,
    "utilization": 0.9023,
    "eval_qty": 30,
    "total_cost_cny": 16.36,
    "unit_cost_cny": 0.5453,
    "dfm_safe": true,
    "dfm_issues": [],
    "tags": [
      "按量省料",
      "统一0°极性"
    ],
    "recommended": false,
    "reason": "全板 0° 统一朝向，便于 SMT 贴装与极性目检",
    "cost_note": "仅板材面积估算，不含工程费、表面处理、运费及阶梯价"
  },
  {
    "plan_id": "safe_stamp",
    "title": "邮票孔安全分板方案",
    "cut": "stamp",
    "spacing_mm": 1.6,
    "rail_mm": 5.0,
    "rows": 6,
    "cols": 5,
    "rotated": false,
    "mixed_rotation": false,
    "per_panel": 30,
    "panels_needed": 1,
    "produced": 30,
    "surplus": 0,
    "panel_w": 216.4,
    "panel_h": 198.0,
    "within_100x100": false,
    "utilization": 0.8402,
    "eval_qty": 30,
    "total_cost_cny": 17.57,
    "unit_cost_cny": 0.5857,
    "dfm_safe": true,
    "dfm_issues": [],
    "tags": [
      "邮票孔防切伤"
    ],
    "recommended": false,
    "reason": "邮票孔 1.6mm 间距，适合板边有悬挑接口或敏感铜皮",
    "cost_note": "仅板材面积估算，不含工程费、表面处理、运费及阶梯价"
  }
]
```

## 复现命令

```bash
python scripts/agent_demo.py
```
