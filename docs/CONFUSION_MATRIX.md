# 内置合成基线混淆矩阵评测报告（官方 JLCDFM 真值待扩充）

> 本文档由 `python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --write-md docs/CONFUSION_MATRIX.md` 自动生成。
> 验收红线：**板级 mortal FN ≤ `0`**、**规则级 mortal FN ≤ `0`**、**板级 FP Rate < `5.0%`**。
> **边界与透明度声明**：当前已标注样本均为**仓库内置合成案例与官方参考基线板**（尚未完成 50–100 块真实产线板的官方 JLCDFM 盲测人工标注），本结果仅用于**防回归门禁基线**，**不代表对任意量产板的零漏报承诺**；`third_party/` 真实开源板在补齐官方 JLCDFM 复核结论前均标记为 `pending_jlcdfm_label`，**不计入**混淆矩阵统计。

## 一、双口径 Mortal 混淆矩阵（板级门禁 + 规则级 P/R）

### 1.1 板级门禁口径（Board-level Gate）

| 指标 | 实测值 |
|---|---:|
| 已标注评测板数（内置/参考基线） | **6** |
| 待官方 JLCDFM 标注真板数（未计入统计） | **7** |
| 板级 TP（真有致命项且成功拦截） | **3** |
| **板级 FN（整板漏放）** | **0** |
| 板级 FP（好板误拦） | **0** |
| 板级 TN（好板正确放行） | **3** |
| 板级 Mortal 召回率（Recall） | **100.0%** |
| 板级 Mortal 误报率（FP Rate） | **0.00%** |

### 1.2 规则级致命口径（Rule-level Precision / Recall）

| 指标 | 实测值 |
|---|---:|
| 规则级 TP（逐规则命中真值致命项） | **5** |
| **规则级 FN（漏检真值致命规则）** | **0** |
| 规则级 FP（多报非真值致命规则） | **0** |
| 规则级 Precision | **100.0%** |
| 规则级 Recall | **100.0%** |
| 双口径门禁验收结果 | **PASS** |

| 规则 ID | Rule TP | Rule FP | Rule FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| `clearance_pad_pad` | 2 | 0 | 0 | 100.0% | 100.0% |
| `soldermask_bridge` | 1 | 0 | 0 | 100.0% | 100.0% |
| `trace_width` | 1 | 0 | 0 | 100.0% | 100.0% |
| `via_annular_ring` | 1 | 0 | 0 | 100.0% | 100.0% |

## 二、逐板评测明细（已标注样本）

| 板 ID | 工艺预设 | 真值来源 | 官方/真值致命规则 | `dfm-guard` 检出致命规则 | 判定 |
|---|---|---|---|---|---|
| `case1_clearance` | `jlc_default` | `built_in_synthetic` | clearance_pad_pad, trace_width, via_annular_ring | clearance_pad_pad, trace_width, via_annular_ring | **TP** |
| `case2_mask` | `jlc_default` | `built_in_synthetic` | clearance_pad_pad | clearance_pad_pad | **TP** |
| `case4_black_mask_bridge` | `jlc_black_mask` | `built_in_synthetic` | soldermask_bridge | soldermask_bridge | **TP** |
| `case3_baseline` | `jlc_default` | `built_in_synthetic` | 无 | 无 | **TN** |
| `official_4layer_ref` | `jlc_4layer` | `official_reference` | 无 | 无 | **TN** |
| `tp_good_ref` | `jlc_default` | `built_in_synthetic` | 无 | 无 | **TN** |

## 三、差异与误报/漏报归因

当前已标注样本中 **0 漏报、0 误报**。

## 四、待补充官方 JLCDFM 真值队列（扩展至 50–100 块真板）

| 板 ID | 工程路径 | 状态 | 备注 |
|---|---|---|---|
| `ra6e2_pcb1` | `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（2L MCU 开发板，175 焊盘 / 485 走线）：v18 修正槽孔方向后 dfm-guard 检出 0 fatal |
| `prompt_badge_4layer` | `third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（294 器件 4 层板，719 焊盘 / 2475 走线）：v18 修正槽孔方向后 dfm-guard 检出 0 fatal |
| `breath555_clean` | `third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（2L 555 呼吸灯板，121 焊盘 / 299 走线）：v18 修正槽孔方向后 dfm-guard 检出 0 fatal |
| `blink_baseline` | `third_party/aidileide/case1-blink-baseline/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（2L 最小闪烁板，6 焊盘 / 9 走线）：dfm-guard 检出 0 fatal |
| `kicad_migrated_audit` | `third_party/aidileide/case3-kicad-migrated-audit/board/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（KiCad 迁移审主板，12 焊盘 / 18 走线）：dfm-guard 检出 0 fatal |
| `official_eprj3_rollback` | `third_party/aidileide/case2-official-eprj3-rollback/board/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（25 焊盘 / 2 走线）：dfm-guard 检出 0 fatal |
| `silk_over_pad_real` | `third_party/eprj3-doctor/silk-over-pad/project/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出（丝印压盘对照板，25 焊盘 / 2 走线）：dfm-guard 检出 0 fatal / 2 cost（silk_on_pad） |

## 五、复现与扩充方法

```bash
python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --strict
```

将真实下单板或开源板在嘉立创官方 JLCDFM 跑完后，把致命项列表填入 `data/jlcdfm_ground_truth_template.yaml` 的 `expected_fatal_rules` 字段并重跑上述命令即可刷新混淆矩阵。
