# 官方口径与同板对账记录（`OFFICIAL_PARITY.md`）

本文档记录 `dfm-guard` 13 条工艺规则与嘉立创官方工艺能力页（[`vtechnology.html`](https://www.jlc.com/portal/vtechnology.html)）及官方开源检查器 [`eext-jlc-order-dfm-checker`](https://github.com/easyeda/eext-jlc-order-dfm-checker)（`standards.ts`）的逐项阈值对齐与同板实测对账。

## 一、核心阈值单一真源对账表（1-2 层 1oz 绿油 / 4 层高密）

| 规则 ID | 嘉立创官方口径（`vtechnology.html` / `standards.ts`） | `dfm-guard` 生效阈值 | 状态 |
|---|---|---|---|
| `clearance_pad_pad` | 最小线距/焊盘间距 1oz 单双面 `≥0.10 mm`，多层 `≥0.09 mm` | `0.10 mm`（4 层 `0.09 mm`） | 完全一致 |
| `clearance_track` | 异网走线-走线 / 走线-焊盘 `≥0.10 mm`（多层 `0.09 mm`） | `0.10 mm`（4 层 `0.09 mm`） | 完全一致 |
| `via_to_pad` | 过孔焊盘到异网焊盘 `≥0.10 mm`（多层 `0.09 mm`，2oz `0.15 mm`） | `0.10 mm` / `0.09 mm` / `0.15 mm` | 完全一致 |
| `clearance_via_via` | 异网盘-盘 `≥0.10 mm`；钻孔孔边到孔边 `≥0.20 mm`（覆盖 Via/PTH/槽孔 2×2 全矩阵） | 盘-盘 `0.10 mm` / 孔边-孔边 `0.20 mm` | 完全一致 |
| `via_annular_ring` | 过孔外径必须比内径大 `≥0.10 mm`（单边环宽 `≥0.050 mm`，官方最小 `0.15/0.25` 与推荐 `0.30/0.45` 均合规） | 单边 `0.050 mm` | 完全一致 |
| `soldermask_bridge` | 2025-06 LDI 1:1 开窗：1oz 彩油焊盘间距 `≥0.10 mm`、黑白油 `≥0.13 mm`、2oz `≥0.20 mm` | `expansion=0.00 mm`，`0.10 / 0.13 / 0.20 mm` | 完全一致 |
| `drill_to_copper` | 钻孔/槽孔壁到异网铜皮 `≥0.20 mm` | `0.20 mm` | 完全一致 |
| `trace_width` | 低于物理制造极限（`0.10 mm` / 4 层 `0.09 mm`）无法生产 | `0.10 mm` / `0.09 mm`，默认 `fatal` | 完全一致 |
| `board_edge_margin` | 锣边 `≥0.20 mm`，V-CUT 边 `≥0.40 mm`（支持圆角/弧线/圆形板框与 45° 旋转焊盘精确 OBB） | `0.20 mm` / `0.40 mm` | 完全一致 |

## 二、同板行为对账表（13 条规则引擎实测 + 桌面端截图存证位）

| 板子 | 规模 / 特征 | 嘉立创官方口径预期 | `dfm-guard` 实测检出 | 差异与归因 |
|---|---|---|---|---|
| **官方 4 层参考板** (`prompt-badge-4layer.eprj3`) | 离线展开 719 焊盘 / 380 过孔 / 2,475 走线 / 50 丝印（已量产，含 USB-C 胶囊外壳焊盘与 0.198mm LED 脚距） | 合规通过（0 致命） | **`0` 条（0 fatal / 0 cost，0 误报）** | 完全一致；`extracted.json` 与离线 `.epcb2` 全焊盘展开双路径均锁定 0 误报 |
| **立创·地奇星开发板** (`RA6E2.eprj3`) | 离线展开 175 焊盘 / 113 过孔 / 485 走线 / 51 丝印（45° LQFP-48 斜置主控 + 2.54mm 排针） | 电气铜层合规（0 致命），仅丝印框贴近排针/LED 焊盘 | **`7` 条（`0` fatal / `7` cost `silk_on_pad`）** | 完全一致；45° OBB 与圆/椭圆焊盘精确解析彻底消除斜穿走线误报（0 fatal） |
| **6 层商用电脑主板** (`Intel H610`, `36.05 MB`) | 离线展开 6,485 焊盘 / 6,646 过孔 / 32,427 走线（6 层铜层隔离，合计 45,558 图元） | 按常规 4 层 `0.09mm` 档位检查将命中 6 层 BGA 区 `3.0~3.5mil` (`0.076~0.089mm`) 精密阻抗线宽与紧耦合线距 | **`1,689` 条 fatal**（`jlc_4layer` `0.09mm` 档位下检出 `<0.09mm` 精密阻抗走线/线距，板边与内电层串层误报 `0` 条） | 归因清晰：主板采用 6 层高密 `3mil` 阻抗工艺，切换常规 `0.09mm` 档位精准捕获全部超常规线宽/线距 |
| **官网下限合规对抗板** (`test_adversarial_jlc_spec`) | 0.15/0.25 最小过孔、0.30/0.45 推荐过孔、0.15mm 焊盘距、0.10mm 线宽、0.20mm 板边 | 合规通过（0 致命） | **`0` 条（0 误报）** | 一致；彻底消除旧版环宽与旧开窗补偿误报 |
| **异网过孔重叠短路板** (`test_adversarial_jlc_spec`) | 异网过孔重叠 `-0.210mm` + 孔边距 `0.150mm` | 必报致命短路 | **`1` 条 fatal (`clearance_via_via`, `-0.210mm`)** | 一致 |
| **内置案例 `case1_clearance`** | 埋入 0.08 盘距 / 0.08 阻焊桥 / 0.03 环宽 / 0.08 线宽 | 4 条 fatal | **`4` 条 fatal** | 一致；`--apply` 4/4 修复且 0 回归 |
| **内置案例 `case2_mask`** | 埋入 0.08 盘距 / 0.08 阻焊桥 / 1.35 钢网 / 丝印压盘 | 2 条 fatal + 2 条 cost | **`4` 条（2 fatal / 2 cost）** | 一致 |

## 三、真实 `.eprj3` 无人闭环修复与官方 `lceda-pro format validate` 对账表

对三块真实 `.eprj3` 工程现场执行 `dfm-guard fix --project <board.eprj3> --out out/parity/<name> --json`，串联「离线全展开扫描 → 局部空间桶增量安全门修复 → copy-first 仅写回 `run.applied` → 官方 `lceda-pro format validate` 增量校验 → 落盘副本二次复扫 diff」：

| 真实 `.eprj3` 工程 | 初始违例 | 事务应用 (`applied`) | `.epcb2` 实体写回 | 官方 `lceda-pro format validate`（原始 → 生成） | 复扫 `verdict`（解决 / 新增） | 扫描 / `--apply` / 闭环总耗时 |
|---|---:|---:|---:|---|---|---|
| `prompt-badge-4layer.eprj3` (`jlc_4layer`) | **0** (`0` fatal) | `0`（0 回归） | `0` written / `0` deferred | `20` 问题 (`0` err) → `20` 问题 (`0` err)，**增量 `+0`** | `unchanged` (`-0 / +0`) | `1.77 s` / **`1.79 s`** / `10.09 s` |
| `RA6E2.eprj3` (`jlc_default`) | **7** (`0` fatal / `7` cost) | `3`（0 回归） | `0` written / `3` deferred（不越权改封装库） | `63` 问题 (`0` err) → `63` 问题 (`0` err)，**增量 `+0`** | `unchanged` (`-0 / +0`) | `0.32 s` / **`0.73 s`** / `5.56 s` |
| `Intel H610` (`36.05 MB`, `jlc_4layer`) | **1,689** (`1,689` fatal) | **`1,093`**（拦截回滚 `116` 条，**0 回归**） | **`1,063` written** / `30` deferred | `500` 问题 (`71` err) → `500` 问题 (`71` err)，**增量 `+0`** | **`improved` (`-1,063 / +0`)** | `3.35 s` / **`14.04 s`** / `32.03 s` |

## 四、桌面端官方插件 `eext-jlc-order-dfm-checker` 1:1 截图存证路径约定

官方下单 DFM 检查扩展（`eext-jlc-order-dfm-checker`）运行于嘉立创 EDA 专业版桌面 GUI 内，按以下固定路径存放同板检查面板截图即可完成视觉 1:1 存证：

- `docs/assets/parity/prompt-badge-4layer_official_dfm.png` — 官方 4 层参考板在嘉立创 EDA 专业版运行下单 DFM 检查结果面板截图（对照 `0` 致命违例）
- `docs/assets/parity/ra6e2_official_dfm.png` — 立创·地奇星 `RA6E2` 开发板 (`PCB1`) 下单 DFM 检查结果面板截图（对照铜层 `0` 致命违例与丝印提示）
- `docs/assets/parity/h610_official_dfm.png` — 6 层 `Intel H610` 主板在 `0.09mm` 常规多层工艺参数下的下单 DFM 线宽/线距检出面板截图

## 五、官方开源 DFM 规则扩展 40 板实跑对账（2026-12）

### 5.1 为什么用开源规则扩展，而不是 JLCDFM 客户端或 `pcb_Dfm` API

| 通道 | 实测结论 | 证据 |
|---|---|---|
| 独立「嘉立创 DFM 客户端 4.3.8」 | 仅 GUI（Gerber 导入 → 分析 → 导出 PDF），无可脚本化 CLI，无法批量复算 | 桌面端逐次人工点击，无法落盘机器可读证据 |
| LCEDA Pro 公共版 `eda.pcb_Dfm.getDfmAvailability()` | `{"available": false, "reason": "NOT_PRIVATE"}`，官方文档明确 DFM 仅在私有化构建可用 | 无头命令空间内直接调用返回 |
| 官方开源扩展 `eext-jlc-order-dfm-checker`（Apache-2.0，commit `a384a0f`） | 可在无头命令空间内执行 18 项板级 DFM 标准并拿到结构化 `result.results[]` | `third_party/eext-jlc-order-dfm-checker/dfm-ext.js` + `scripts/official_open_source_dfm.py` |

因此本文所有「官方」结论均标注来源 `official_open_source_dfm_extension`，**不冒充** `official_jlcdfm` 客户端终判。

### 5.2 复算方法（可一键重放）

```bash
# 1. 批量跑板（需本机安装嘉立创 EDA 专业版桌面端，lceda-pro 在 PATH 或用 --cli 指定）
python scripts/official_open_source_dfm.py run --manifest data/official_dfm_manifest.yaml

# 2. 汇总为结构化摘要（写入 data/official_dfm/summary.json）
python scripts/official_open_source_dfm.py summarize

# 3. 单板映射复核
python scripts/official_open_source_dfm.py map --result data/official_dfm/results/ra6e2_pcb1_1.json
```

### 5.3 18 项 → dfm-guard 规则映射口径

| 官方检查项 | 映射 | 说明 |
|---|---|---|
| 最小线宽 | `trace_width` | 阈值按铜厚/层数分档，同源 |
| 最小线距 | `clearance_track` | 官方按「线对线中心距 − 半线宽之和」计算；铜距 ≤0 时**显式跳过** |
| 焊盘/过孔到线间距 | `clearance_track` | 只判焊盘/过孔 ↔ 走线；铜距 ≤0 同样跳过；无「过孔 ↔ 焊盘」项，故 `via_to_pad` 不纳入 |
| 有铜/无铜插件焊盘焊环 | `via_annular_ring` | 近似映射；无铜孔环宽实测 `0.000mm` 视为纯 NPTH 机械孔（官方标准本身只是「建议 ≥0.45mm」），不计 fatal |
| 丝印字符 | `silk_on_pad`（cost） | dfm-guard 判 cost，不参与 fatal 真值 |

### 5.4 40 板实跑结果（`data/official_dfm/results/*.json`，39 份有效 + 1 份隔离）

| 结果 | 板数 | 板 ID |
|---|---:|---|
| 官方判 fatal 且 dfm-guard 同报（TP） | 6 | `agent_emc_faulty`、`agent_rev_a`、`agent_signoff_after`、`agent_signoff_before`、`ra6e2_pcb1_1`、`realpasskeyband` |
| 双方在 4 条可映射规则上均判合格（TN） | 33 | 其余 39 块有效板中的另外 33 块（含 3 块见下行的范围外检出板） |
| ↳ 其中：dfm-guard 检出重叠（≤0）短路，官方该项显式跳过 | 2 | `agent_rev_b`（走线直穿异网焊盘，−0.381/−0.127/−0.102mm）、`phys_case2`（走线压过孔环，−0.102mm） |
| ↳ 其中：dfm-guard 检出官方 18 项无对应项 | 1 | `gatepilot_case02`（`via_to_pad` 0.091mm < 0.10mm） |
| 官方无可分析图元，已隔离（不计入 39） | 1 | `ra6e2_pcb2`（见 5.5） |

关键结论：

- 4 条可映射规则上 **板级 FN = 0、FP = 0**（`docs/CONFUSION_MATRIX.md`）；
- 官方 `无铜插件焊盘焊环` 在 `specguard_dualldo / heldout / mosfet` 三块板上报 `0.000mm`，属纯 NPTH 孔，**不构成 fatal**（若误当 fatal 会凭空制造 3 条假 FN）；
- `realpasskeyband` 的无铜孔环宽 `0.050mm` 与 dfm-guard `via_annular_ring` 判定一致（TP）。

### 5.5 反例与隔离记录（不采信的结果也留证）

- `ra6e2_pcb2`：LCEDA 工程内该 PCB 文档为**空文档**（无头编辑器实测 `0` 焊盘 / `0` 走线），文件侧 175 焊盘未被工程引用；实跑输出与上一块 `PCB1_1` 的 18 处 `0.036mm` 线距**逐字相同**，判定为编辑器图元残留污染。原始 JSON 已移入 `data/official_dfm/quarantine/ra6e2_pcb2.json`，清单中标记 `quarantined: true`，混淆矩阵回退到人工几何复核。
- 3 块原 `pending_jlcdfm_label` 样本（`pending_7vlll_pcb1/pcb2`、`pending_kicad_cbb1`）实测为仅 `DOCHEAD+META` 的 301–304 B 空文档（0 焊盘 / 0 走线），任何官方通道都无法分析，已移入 `data/jlcdfm_ground_truth_template.yaml` 的 `excluded_samples`，不再占用待标注队列。

