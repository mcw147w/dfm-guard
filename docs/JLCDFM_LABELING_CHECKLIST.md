# 真实开源板官方 JLCDFM 人工复核速填表

> 本表仅保留历史流程。P1 新复核请按[分层评测和三方核验](P1-BENCHMARK.md)另建冻结清单和逐项证据，勿回填旧标签或覆盖历史报告。

> **2026-12 更新**：`pending_jlcdfm_label` 队列已清零——原 3 块待标注样本实为仅 `DOCHEAD+META` 的空文档（0 焊盘 / 0 走线），已移入 `data/jlcdfm_ground_truth_template.yaml` 的 `excluded_samples`；同时已在 LCEDA Pro 无头命令空间内跑完官方开源 DFM 规则扩展的 40 板实测（39 条有效真值，见 [`OFFICIAL_PARITY.md`](OFFICIAL_PARITY.md) 第五节与 [`CONFUSION_MATRIX.md`](CONFUSION_MATRIX.md)）。本表保留作为**人工复核速填表**，用于对官方开源扩展覆盖不到的 5 条规则做独立复核。

> 本表仅收录 **真实嘉立创 EDA 导出工程**（`DOCHEAD` 校验 `client != "eprj3lens"`，已彻底剔除 `eprj3-lens-bench` 合成夹具）。

## 操作流程（每板约 1–2 分钟）

1. 用嘉立创官方 **JLCDFM** 打开对应 `.epcb2` / Gerber。
2. 仅记录官方判定为 **致命/会退单/需发 EQ 确认** 的规则类别（映射到 `dfm-guard` 的 13 条规则 ID）；若官方确认无致命项，记录为空列表 `[]`。
3. 将结论填回 `data/jlcdfm_ground_truth_template.yaml` 对应条目的 `expected_fatal_rules`（把 `null` 替换为列表）并将 `ground_truth_source` 改为 `jlcdfm_verified`。
4. 执行一条命令重算双口径混淆矩阵并更新报告：
   ```bash
   python scripts/confusion_matrix.py \
     --manifest data/jlcdfm_ground_truth_template.yaml \
     --write-md docs/CONFUSION_MATRIX.md \
     --strict
   ```

## 一、仓库内置 7 块真实 LCEDA 导出板（立即可核对）

| # | 板 ID | 层数/预设 | 工程路径 | `dfm-guard` v18 实测 | JLCDFM 核对焦点 | JLCDFM 结论（待填） |
|---|---|---|---|---|---|---|
| 1 | `ra6e2_pcb1` | 2L (`jlc_default`) | `third_party/aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1.epcb2` | **0 fatal** / 64 cost | 确认 Type-C 槽孔与整板无致命退单项 | `[ ]` |
| 2 | `prompt_badge_4layer` | 4L (`jlc_4layer`) | `third_party/aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2` | **0 fatal** / 52 cost | 294 器件 4 层板，确认整板无致命退单项 | `[ ]` |
| 3 | `breath555_clean` | 2L (`jlc_default`) | `third_party/aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` | **0 fatal** / 17 cost | 确认 J1 槽孔与整板无致命退单项 | `[ ]` |
| 4 | `blink_baseline` | 2L (`jlc_default`) | `third_party/aidileide/case1-blink-baseline/pcb/PCB1.epcb2` | **0 fatal** / 3 cost | 最小基线板零致命确认 | `[ ]` |
| 5 | `kicad_migrated_audit` | 2L (`jlc_default`) | `third_party/aidileide/case3-kicad-migrated-audit/board/pcb/PCB1.epcb2` | **0 fatal** / 0 cost | KiCad 迁移板零致命确认 | `[ ]` |
| 6 | `official_eprj3_rollback` | 2L (`jlc_default`) | `third_party/aidileide/case2-official-eprj3-rollback/board/pcb/PCB1.epcb2` | **0 fatal** / 0 cost | 官方示例工程零致命确认 | `[ ]` |
| 7 | `silk_over_pad_real` | 2L (`jlc_default`) | `third_party/eprj3-doctor/silk-over-pad/project/pcb/PCB1.epcb2` | **0 fatal** / 2 cost | 仅丝印压盘（cost），确认无致命项 | `[ ]` |

## 二、后续扩充建议：OSHWHub 5 块量产/社区复刻真板（本地下载，不入 Git）

依据 `third_party/boards_manifest.json`，这 5 块 OSHWHub 量产/社区工程二进制不随仓库分发，建议在本地下载后加入私有验证集（注意各自 GPL / Public Domain 授权协议）：

- `A1` / `B1` / `B2` / `C1` / `D1`（详见 `third_party/boards_manifest.json` 原始链接与许可说明）。
