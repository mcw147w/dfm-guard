# 第三方语料全量实测基准报告（45 份 `.epcb2`：20 份真实导出路径 / 25 份合成自检语料）

> 本文档由 `python scripts/benchmark_third_party.py --write-md docs/REAL_BOARD_BENCHMARKS.md` 自动实测生成，100% 可复现。
> **测量环境**：`Linux 6.12.105+ (x86_64)` · `Python 3.11.2` · `CPU: x86_64`（不同硬件/操作系统下绝对毫秒数会有差异，跨机对比请以同机复跑为准）。
> **语料构成透明声明**：`third_party/` 共 45 份 `.epcb2`（MD5 去重 38 份唯一文件），由 **20 份真实 EDA 导出路径（MD5 去重 13 份唯一文件）** 与 **25 份 `eprj3lens` 合成自检/变异语料** 构成，两者分列统计，不混淆为“45 块独立真板”。旧称“真实开源 EDA 导出”只描述来源，逐板权利以 P0 审计为准。

## 一、总体实测指标

| 指标 | 实测结果 |
|---|---:|
| 第三方 `.epcb2` 总文件数（MD5 去重） | **45（去重 38 唯一）** |
| 其中：真实 EDA 导出路径（MD5 去重） | **20（去重 13 唯一）** |
| 其中：`eprj3lens` 合成自检语料 | **25** |
| 成功解析并完成 13 规则 + SMT 扫描 | **45 / 45（异常率 0.0%）** |
| 单板解析 + 扫描中位耗时（p50） | **9.74 ms** |
| 单板 95 分位耗时（p95） | **72.27 ms** |
| 最大单板耗时（含 294 器件 4 层板） | **1077.45 ms** |
| 全量 45 块工程总耗时 | **1863.9 ms** |
| 违例分布（致命 / 加价 / 拖延） | **304 / 558 / 0** |

## 二、按开源仓库分组统计

| 开源来源仓库 | 工程数 | 有效板框数 | 总违例 | 致命违例 | 平均 SMT 得分 | 中位耗时 (ms) | 最大耗时 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `7vLLL` | 4 | 0 | 0 | 0 | 85.0 | 0.24 | 0.36 |
| `aidileide` | 11 | 10 | 405 | 18 | 88.9 | 38.09 | 1077.45 |
| `eprj3-doctor` | 5 | 5 | 2 | 0 | 95.0 | 9.67 | 13.21 |
| `whycantiusemyname` | 25 | 25 | 455 | 286 | 88.8 | 9.85 | 11.93 |

## 三、规则命中汇总（13 条全规则）

| 规则 ID | 45 块板累计命中次数 |
|---|---:|
| `silk_on_pad` | 558 |
| `clearance_track` | 129 |
| `clearance_pad_pad` | 100 |
| `drill_to_copper` | 72 |
| `trace_width` | 3 |

## 四、代表性真实工程明细（剔除 0×0 空壳对照板后展示前 20 项）

| 工程路径（`third_party/` 下） | 尺寸 (mm) | 层数/预设 | 焊盘/过孔/走线 | 违例（致/加/拖） | SMT 得分 | Mark 提示 | 耗时 (ms) |
|---|---:|---|---:|---|---:|---:|---:|
| `aidileide/_fixtures/breath555-clean/pcb/pcb1.epcb2` | 68.0×32.0 | 2L (`jlc_default`) | 121/16/299 | 17 (0/17/0) | 95/100 | 1 | 72.3 |
| `aidileide/case0-tapeout-rescue-autoheal/buggy_board/pcb/pcb1.epcb2` | 68.0×32.0 | 2L (`jlc_default`) | 121/16/299 | 17 (0/17/0) | 95/100 | 1 | 70.7 |
| `aidileide/case1-blink-baseline/pcb/PCB1.epcb2` | 11.2×7.6 | 2L (`jlc_default`) | 6/2/9 | 3 (0/3/0) | 83/100 | 1 | 3.8 |
| `aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1.epcb2` | 53.3×22.9 | 2L (`jlc_default`) | 175/113/485 | 64 (0/64/0) | 88/100 | 2 | 141.5 |
| `aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB1_1.epcb2` | 53.3×22.9 | 2L (`jlc_default`) | 175/113/485 | 82 (18/64/0) | 88/100 | 2 | 131.4 |
| `aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB2.epcb2` | 53.3×22.9 | 2L (`jlc_default`) | 175/0/0 | 85 (0/85/0) | 88/100 | 1 | 38.1 |
| `aidileide/case1-ra6e2-mcu-devboard/board/pcb/PCB3.epcb2` | 56.5×27.1 | 2L (`jlc_default`) | 175/0/0 | 85 (0/85/0) | 89/100 | 1 | 31.9 |
| `aidileide/case2-official-eprj3-rollback/board/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 0 (0/0/0) | 95/100 | 1 | 9.5 |
| `aidileide/case3-kicad-migrated-audit/board/pcb/PCB1.epcb2` | 17.0×14.0 | 2L (`jlc_default`) | 12/0/18 | 0 (0/0/0) | 83/100 | 1 | 5.6 |
| `aidileide/case4-4layer-294part-audit/board/pcb/pcb1.epcb2` | 96.5×49.5 | 4L (`jlc_4layer`) | 719/380/2475 | 52 (0/52/0) | 89/100 | 1 | 1077.5 |
| `eprj3-doctor/dup-refdes/project/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 0 (0/0/0) | 95/100 | 1 | 13.2 |
| `eprj3-doctor/eprj3-example/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 0 (0/0/0) | 95/100 | 1 | 9.9 |
| `eprj3-doctor/floating-net/project/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 0 (0/0/0) | 95/100 | 1 | 9.6 |
| `eprj3-doctor/good-board/project/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 0 (0/0/0) | 95/100 | 1 | 9.4 |
| `eprj3-doctor/silk-over-pad/project/pcb/PCB1.epcb2` | 37.5×23.9 | 2L (`jlc_default`) | 25/0/2 | 2 (0/2/0) | 95/100 | 1 | 9.7 |
| `whycantiusemyname/holdout_2l_mcu/holdout_2l_mcu/pcb/holdout_2l_mcu.epcb2` | 42.0×32.0 | 2L (`jlc_default`) | 58/4/5 | 19 (10/9/0) | 89/100 | 1 | 10.3 |
| `whycantiusemyname/holdout_4l_usb_hs/holdout_4l_usb_hs/pcb/holdout_4l_usb_hs.epcb2` | 48.0×30.0 | 4L (`jlc_4layer`) | 48/4/7 | 25 (19/6/0) | 86/100 | 2 | 10.2 |
| `whycantiusemyname/holdout_compact_fpc/holdout_compact_fpc/pcb/holdout_compact_fpc.epcb2` | 38.0×26.0 | 2L (`jlc_default`) | 42/3/5 | 17 (11/6/0) | 86/100 | 2 | 8.9 |
| `whycantiusemyname/holdout_power_buck/holdout_power_buck/pcb/holdout_power_buck.epcb2` | 50.0×34.0 | 2L (`jlc_default`) | 29/15/23 | 9 (4/5/0) | 94/100 | 1 | 7.3 |
| `whycantiusemyname/variants/m01_mcu_via_bite/m01_mcu_via_bite/pcb/m01_mcu_via_bite.epcb2` | 42.0×32.0 | 2L (`jlc_default`) | 58/6/5 | 23 (14/9/0) | 88/100 | 1 | 10.1 |

## 五、复现命令

```bash
python scripts/benchmark_third_party.py
python scripts/benchmark_third_party.py --json
```
