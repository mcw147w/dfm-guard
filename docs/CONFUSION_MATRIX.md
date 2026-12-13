# 混淆矩阵评测报告（分栏：合成基线 vs 真实开源板抽检）

> 本文档由 `python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --write-md docs/CONFUSION_MATRIX.md` 自动生成。
> 验收红线：**板级 mortal FN ≤ `0`**、**规则级 mortal FN ≤ `0`**、**板级 FP Rate < `5.0%`**。
> **边界与透明度声明**：本报告严格把**内置合成基线**与**真实开源 LCEDA 导出板抽检**分栏统计；真实开源板当前真值来源明确标注为 `manual_senior_review`（资深工程师按嘉立创公开工艺规范逐条几何复核），**不冒充官方 JLCDFM 客户端终判**；待官方 JLCDFM 复核样本标记为 `pending_jlcdfm_label`，**不计入**任何指标。

## 〇、分栏总览（合成基线 vs 真实开源板抽检）

| 指标 | 合成基线 / 官方参考板 | 真实开源板抽检（`manual_senior_review`） | 全量合计 |
|---|---:|---:|---:|
| 样本板数 | **6** | **10** | **16** |
| 板级 TP（真致命且拦截） | 3 | 1 | **4** |
| 板级 FN（漏放） | **0** | **0** | **0** |
| 板级 FP（好板误拦） | 0 | 0 | **0** |
| 板级 TN（好板放行） | 3 | 9 | **12** |
| 板级 Mortal Recall | 100.0% | 100.0% | **100.0%** |
| 板级 Mortal FP Rate | 0.00% | 0.00% | **0.00%** |

## 一、双口径 Mortal 混淆矩阵（板级门禁 + 规则级 P/R）

### 1.1 板级门禁口径（Board-level Gate）

| 指标 | 实测值 |
|---|---:|
| 已标注评测板数（内置/参考基线） | **16** |
| 待官方 JLCDFM 标注真板数（未计入统计） | **3** |
| 板级 TP（真有致命项且成功拦截） | **4** |
| **板级 FN（整板漏放）** | **0** |
| 板级 FP（好板误拦） | **0** |
| 板级 TN（好板正确放行） | **12** |
| 板级 Mortal 召回率（Recall） | **100.0%** |
| 板级 Mortal 误报率（FP Rate） | **0.00%** |

### 1.2 规则级致命口径（Rule-level Precision / Recall）

| 指标 | 实测值 |
|---|---:|
| 规则级 TP（逐规则命中真值致命项） | **6** |
| **规则级 FN（漏检真值致命规则）** | **0** |
| 规则级 FP（多报非真值致命规则） | **0** |
| 规则级 Precision | **100.0%** |
| 规则级 Recall | **100.0%** |
| 双口径门禁验收结果 | **PASS** |

| 规则 ID | Rule TP | Rule FP | Rule FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| `clearance_pad_pad` | 2 | 0 | 0 | 100.0% | 100.0% |
| `clearance_track` | 1 | 0 | 0 | 100.0% | 100.0% |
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
| `ra6e2_pcb1_1_clearance_fail` | `jlc_default` | `manual_senior_review` | clearance_track | clearance_track | **TP** |
| `ra6e2_pcb1` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `ra6e2_pcb2` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `ra6e2_pcb3` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `prompt_badge_4layer` | `jlc_4layer` | `manual_senior_review` | 无 | 无 | **TN** |
| `breath555_clean` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `blink_baseline` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `kicad_migrated_audit` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `official_eprj3_rollback` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |
| `silk_over_pad_real` | `jlc_default` | `manual_senior_review` | 无 | 无 | **TN** |

## 三、差异与误报/漏报归因

当前已标注样本中 **0 漏报、0 误报**。

## 四、待补充官方 JLCDFM 真值队列（扩展至 50–100 块真板）

| 板 ID | 工程路径 | 状态 | 备注 |
|---|---|---|---|
| `pending_7vlll_pcb1` | `third_party/7vLLL/real-case/v1/pcb/PCB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出最小工程（待补齐官方 JLCDFM 客户端复核结论，不计入指标） |
| `pending_7vlll_pcb2` | `third_party/7vLLL/real-case/v1/pcb/PCB2.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出最小工程（待补齐官方 JLCDFM 客户端复核结论，不计入指标） |
| `pending_kicad_cbb1` | `third_party/aidileide/case3-kicad-migrated-audit/board/pcb/CBB1.epcb2` | `pending_jlcdfm_label` | 真实 LCEDA 导出子板模板（待补齐官方 JLCDFM 客户端复核结论，不计入指标） |

## 五、复现与扩充方法

```bash
python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --strict
```

将真实下单板或开源板在嘉立创官方 JLCDFM 跑完后，把致命项列表填入 `data/jlcdfm_ground_truth_template.yaml` 的 `expected_fatal_rules` 字段并重跑上述命令即可刷新混淆矩阵。
