# 混淆矩阵评测报告（分栏：合成基线 vs 真实板官方/人工真值）

> 本文保留历史快照。当前工作副本可复算 16 条，31 条原缓存未绑定，另列 4 条排除记录。分层审计见 [P1 评测说明](P1-BENCHMARK.md)，历史指标不代表未见盲测或独立桌面终判。

> 本文档由 `python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --write-md docs/CONFUSION_MATRIX.md` 自动生成。
> 验收红线：**板级 mortal FN ≤ `0`**、**规则级 mortal FN ≤ `0`**、**板级 FP Rate < `5.0%`**。
> **真值来源分三类，逐板标注 `ground_truth_source`**：
> 1. `built_in_synthetic` / `official_reference`：内置合成基线与官方 4 层参考板快照；
> 2. `official_open_source_dfm_extension`：在 LCEDA Pro 无头命令空间内实跑**官方开源规则扩展**（[easyeda/eext-jlc-order-dfm-checker](https://github.com/easyeda/eext-jlc-order-dfm-checker)，Apache-2.0，commit `a384a0f`）的 18 项板级 DFM 标准，只采信其 `error` 项；原始证据见 `data/official_dfm/results/`。官方独立 JLCDFM 客户端 4.3.8 仅提供 GUI，LCEDA Pro 公共版 `pcb_Dfm.getDfmAvailability()` 实测返回 `{"available": false, "reason": "NOT_PRIVATE"}`，因此**如实标注来源，不冒充 official_jlcdfm**；
> 3. `manual_senior_review`：资深工程师按嘉立创公开工艺规范逐条几何复核。
> **计分口径**：真值只覆盖其来源声明能判定的规则子集（`covered_fatal_rules`）；范围外检出单独列示、不计 FP。官方 18 项对铜距 ≤0（重叠/短路）显式跳过，故此类检出按「官方口径无法判定」处理并单列；无法分析的样本（空文档、图元残留污染）列入 `excluded_samples`，缓存缺失的仓库外板计入 `skipped`，两者都不参与任何指标。

## 〇、分栏总览（合成基线 vs 真实板官方/人工真值）

| 指标 | 合成基线 / 官方参考板 | 真实板（官方开源扩展 + 人工复核） | 全量合计 |
|---|---:|---:|---:|
| 样本板数 | **6** | **41** | **47** |
| 板级 TP（真致命且拦截） | 3 | 6 | **9** |
| 板级 FN（漏放） | **0** | **0** | **0** |
| 板级 FP（好板误拦） | 0 | 0 | **0** |
| 板级 TN（好板放行） | 3 | 35 | **38** |
| 板级 Mortal Recall | 100.0% | 100.0% | **100.0%** |
| 板级 Mortal FP Rate | 0.00% | 0.00% | **0.00%** |

## 一、双口径 Mortal 混淆矩阵（板级门禁 + 规则级 P/R）

### 1.1 板级门禁口径（Board-level Gate）

| 指标 | 实测值 |
|---|---:|
| 已标注评测板数 | **47** |
| 待标注板数（`expected_fatal_rules: null`，不计入统计） | **0** |
| 缓存缺失跳过板数（`@cache/` 仓库外板，不计入统计） | **0** |
| 明确排除样本数（空文档 / 图元残留污染） | **4** |
| 板级 TP（真有致命项且成功拦截） | **9** |
| **板级 FN（整板漏放）** | **0** |
| 板级 FP（好板误拦） | **0** |
| 板级 TN（好板正确放行） | **38** |
| 板级 Mortal 召回率（Recall） | **100.0%** |
| 板级 Mortal 误报率（FP Rate） | **0.00%** |

### 1.2 规则级致命口径（Rule-level Precision / Recall）

| 指标 | 实测值 |
|---|---:|
| 规则级 TP（逐规则命中真值致命项） | **11** |
| **规则级 FN（漏检真值致命规则）** | **0** |
| 规则级 FP（多报非真值致命规则） | **0** |
| 规则级 Precision | **100.0%** |
| 规则级 Recall | **100.0%** |
| 双口径门禁验收结果 | **PASS** |

| 规则 ID | Rule TP | Rule FP | Rule FN | Precision | Recall |
|---|---:|---:|---:|---:|---:|
| `clearance_pad_pad` | 2 | 0 | 0 | 100.0% | 100.0% |
| `clearance_track` | 5 | 0 | 0 | 100.0% | 100.0% |
| `soldermask_bridge` | 1 | 0 | 0 | 100.0% | 100.0% |
| `trace_width` | 1 | 0 | 0 | 100.0% | 100.0% |
| `via_annular_ring` | 2 | 0 | 0 | 100.0% | 100.0% |

## 二、逐板评测明细（已标注样本）

| 板 ID | 工艺预设 | 真值来源 | 参与比对规则 | 真值致命规则 | `dfm-guard` 致命规则（原始） | 范围外检出（不计 FP） | 判定 |
|---|---|---|---|---|---|---|---|
| `case1_clearance` | `jlc_default` | `built_in_synthetic` | 全 13 条 | clearance_pad_pad, trace_width, via_annular_ring | clearance_pad_pad, trace_width, via_annular_ring | — | **TP** |
| `case2_mask` | `jlc_default` | `built_in_synthetic` | 全 13 条 | clearance_pad_pad | clearance_pad_pad | — | **TP** |
| `case4_black_mask_bridge` | `jlc_black_mask` | `built_in_synthetic` | 全 13 条 | soldermask_bridge | soldermask_bridge | — | **TP** |
| `case3_baseline` | `jlc_default` | `built_in_synthetic` | 全 13 条 | 无 | 无 | — | **TN** |
| `official_4layer_ref` | `jlc_4layer` | `official_reference` | 全 13 条 | 无 | 无 | — | **TN** |
| `tp_good_ref` | `jlc_default` | `built_in_synthetic` | 全 13 条 | 无 | 无 | — | **TN** |
| `ra6e2_pcb1_1_clearance_fail` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | clearance_track | clearance_track | — | **TP** |
| `ra6e2_pcb1` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `ra6e2_pcb2` | `jlc_default` | `manual_senior_review` | 全 13 条 | 无 | 无 | — | **TN** |
| `ra6e2_pcb3` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `prompt_badge_4layer` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `breath555_clean` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `blink_baseline` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `kicad_migrated_audit` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_eprj3_rollback` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `silk_over_pad_real` | `jlc_default` | `manual_senior_review` | 全 13 条 | 无 | 无 | — | **TN** |
| `official_agent_emc_faulty` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | clearance_track | clearance_pad_pad, clearance_track, drill_to_copper | clearance_pad_pad, drill_to_copper | **TP** |
| `official_agent_emc_fixed` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_pad_pad, drill_to_copper | clearance_pad_pad, drill_to_copper | **TN** |
| `official_agent_rev_a` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | clearance_track | clearance_track | — | **TP** |
| `official_agent_rev_b` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_track | clearance_track | **TN** |
| `official_agent_signoff_after` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | clearance_track | clearance_pad_pad, clearance_track, drill_to_copper | clearance_pad_pad, drill_to_copper | **TP** |
| `official_agent_signoff_before` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | clearance_track | clearance_pad_pad, clearance_track, drill_to_copper | clearance_pad_pad, drill_to_copper | **TP** |
| `official_agent_typec_555` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_doctor_case2` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_doctor_case3` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_easyeco_case1` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_easyeco_case2` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_easyeco_case3` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_edgesense_s3_4l` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_forge_e1` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | board_edge_margin, clearance_via_via | board_edge_margin, clearance_via_via | **TN** |
| `official_forge_e2` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | board_edge_margin, clearance_via_via | board_edge_margin, clearance_via_via | **TN** |
| `official_forge_e3` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | board_edge_margin, clearance_via_via | board_edge_margin, clearance_via_via | **TN** |
| `official_gatepilot_case01` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_gatepilot_case02` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_pad_pad, drill_to_copper, via_to_pad | clearance_pad_pad, drill_to_copper, via_to_pad | **TN** |
| `official_gatepilot_case03` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_gatepilot_wish` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_indusdrive_4l` | `jlc_4layer` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_loadtap_checked` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_loadtap_verified` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_phys_case1` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | board_edge_margin, clearance_pad_pad | board_edge_margin, clearance_pad_pad | **TN** |
| `official_phys_case2` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_pad_pad, clearance_track, drill_to_copper | clearance_pad_pad, drill_to_copper, clearance_track | **TN** |
| `official_phys_case3` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_pad_pad | clearance_pad_pad | **TN** |
| `official_phys_case4` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | clearance_pad_pad | clearance_pad_pad | **TN** |
| `official_realpasskeyband` | `jlc_6layer` | `official_open_source_dfm_extension` | 3 条 | via_annular_ring | via_annular_ring | — | **TP** |
| `official_specguard_dualldo` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_specguard_heldout` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |
| `official_specguard_mosfet` | `jlc_default` | `official_open_source_dfm_extension` | 3 条 | 无 | 无 | — | **TN** |

## 三、口径与覆盖范围（为什么 FP 只按可判定规则计）

| 官方 18 项中的检查项 | 映射到 dfm-guard | 说明 |
|---|---|---|
| 最小线宽 | `trace_width` | 阈值按铜厚/层数分档，官方与 dfm-guard 同源 |
| 最小线距（线对线） | `clearance_track` | 官方对铜距 ≤0（重叠）跳过，见下 |
| 焊盘/过孔到线间距 | `clearance_track` | 官方该项只判焊盘/过孔 ↔ 走线；无「过孔 ↔ 焊盘」项，故 `via_to_pad` 不纳入 |
| 有铜/无铜插件焊盘焊环 | `via_annular_ring` | 近似映射（dfm-guard 无插件焊环专用规则）；无铜孔环宽实测 0.000mm 视为纯 NPTH 机械孔，不计 fatal |
| 丝印字符 | `silk_on_pad`（cost） | dfm-guard 判 cost，不参与 fatal 真值 |
| 其余 12 项（孔径/孔距/阻焊/板边/V-CUT/阻抗等） | 无对应 | 官方产线专用项，超出 15 条内置规则范围 |

- **参与 FP/FN 统计的规则**：`trace_width`、`clearance_track`、`via_annular_ring`（官方 18 项可判定的 3 条）。
- **官方对铜距 ≤0 显式跳过**：`clearance_track` 的重叠类检出按「官方口径无法判定」处理，涉及板：`official_agent_rev_b`、`official_phys_case2`。若强行把这些重叠（短路级）检出计为 FP，板级 FP 将由 0 变为 2，FP Rate 变为 5.26%（两板由 TN 转 FP、TN 同步减 2；重叠铜距是真实短路，dfm-guard 报出并非误报，故不并入 FP）。
- **范围外检出规则**：`board_edge_margin`、`clearance_pad_pad`、`clearance_via_via`、`drill_to_copper`、`via_to_pad` —— 这些 dfm-guard fatal 落在官方 18 项覆盖之外，本报告不把它们计成 FP，也不声称它们已通过官方验证；它们需要独立复核（内置 15 条规则中有 5 条在本轮官方真值里没有对照项）。

## 四、差异与范围外检出归因

| 板 ID | 漏报规则 (FN) | 误报规则 (FP) | 范围外检出 | 备注/归因 |
|---|---|---|---|---|
| `official_agent_emc_faulty` | — | — | clearance_pad_pad, drill_to_copper | 官方 18 项：1 error：焊盘/过孔到线间距 最小0.051mm（1 处，fatal clearance_track）；官方判 fatal：clearance_track｜仓库外板，需 DFM_CACHE（https://github.com/linxi27667/agent-eda-flow） |
| `official_agent_emc_fixed` | — | — | clearance_pad_pad, drill_to_copper | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/linxi27667/agent-eda-flow） |
| `official_agent_rev_b` | — | — | clearance_track | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/linxi27667/agent-eda-flow） |
| `official_agent_signoff_after` | — | — | clearance_pad_pad, drill_to_copper | 官方 18 项：1 error：焊盘/过孔到线间距 最小0.081mm（1 处，fatal clearance_track）；官方判 fatal：clearance_track｜仓库外板，需 DFM_CACHE（https://github.com/linxi27667/agent-eda-flow） |
| `official_agent_signoff_before` | — | — | clearance_pad_pad, drill_to_copper | 官方 18 项：1 error：焊盘/过孔到线间距 最小0.081mm（1 处，fatal clearance_track）；官方判 fatal：clearance_track｜仓库外板，需 DFM_CACHE（https://github.com/linxi27667/agent-eda-flow） |
| `official_forge_e1` | — | — | board_edge_margin, clearance_via_via | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/c123178/jlc-forge-agent） |
| `official_forge_e2` | — | — | board_edge_margin, clearance_via_via | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/c123178/jlc-forge-agent） |
| `official_forge_e3` | — | — | board_edge_margin, clearance_via_via | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/c123178/jlc-forge-agent） |
| `official_gatepilot_case02` | — | — | clearance_pad_pad, drill_to_copper, via_to_pad | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/magnetpackk/LCEDA-GatePilot） |
| `official_phys_case1` | — | — | board_edge_margin, clearance_pad_pad | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/Absurdity233/PhysPCB-Agent） |
| `official_phys_case2` | — | — | clearance_pad_pad, drill_to_copper, clearance_track | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/Absurdity233/PhysPCB-Agent） |
| `official_phys_case3` | — | — | clearance_pad_pad | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/Absurdity233/PhysPCB-Agent） |
| `official_phys_case4` | — | — | clearance_pad_pad | 官方 18 项：0 error；官方判 fatal：无｜仓库外板，需 DFM_CACHE（https://github.com/Absurdity233/PhysPCB-Agent） |

## 五、未纳入评测的样本（不影响任何指标）

| 板 ID | 工程路径 | 状态 | 原因 |
|---|---|---|---|
| `pending_7vlll_pcb1` | `third_party/7vLLL/real-case/v1/pcb/PCB1.epcb2` | `excluded_empty_document` | 仅 DOCHEAD+META 的空文档（约 301 B，0 焊盘 / 0 走线），官方 DFM 客户端与开源扩展都无法分析 |
| `pending_7vlll_pcb2` | `third_party/7vLLL/real-case/v1/pcb/PCB2.epcb2` | `excluded_empty_document` | 仅 DOCHEAD+META 的空文档（约 304 B，0 焊盘 / 0 走线），官方 DFM 客户端与开源扩展都无法分析 |
| `pending_kicad_cbb1` | `third_party/aidileide/case3-kicad-migrated-audit/board/pcb/CBB1.epcb2` | `excluded_empty_document` | 仅 DOCHEAD+META 的空文档（约 303 B，0 焊盘 / 0 走线），官方 DFM 客户端与开源扩展都无法分析 |
| `ra6e2_pcb2` | `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB2.epcb2` | `excluded_stale_document_state` | 官方扩展实跑时编辑器内 PCB2 为空文档（0 焊盘 / 0 走线），输出与上一块 PCB1_1 的 18 处 0.036mm 线距逐字相同，判定为图元残留污染；该板真值回退到人工几何复核（文件侧 0 走线） |

## 六、复现与扩充方法

```bash
# 仓库内 16 块（合成 6 + 仓库内真实板 10）：无需额外数据
python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --strict

# 全量 47 块（另含 31 块仓库外真实板）：先把开源工程缓存到 DFM_CACHE
# 默认缓存根：@cache/ -> $DFM_CACHE（缺省 ~/.cache/dfm-guard-boards）
DFM_CACHE=/path/to/dfm-guard-boards python scripts/confusion_matrix.py --manifest data/jlcdfm_ground_truth_template.yaml --strict
```

扩充方法：把待测板在官方开源扩展（或官方 JLCDFM 客户端导出报告）跑完后，将 `error` 项按 `scripts/official_open_source_dfm.py` 的映射规则填入 `data/jlcdfm_ground_truth_template.yaml` 的 `expected_fatal_rules`，并声明 `covered_fatal_rules`，重跑上述命令即可刷新本报告。
