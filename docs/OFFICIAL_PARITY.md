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
