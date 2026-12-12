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

## 二、同板行为对账表（已实测 + 本地桌面端截图补录位）

| 板子 | 规模 / 特征 | 嘉立创官方口径预期 | `dfm-guard` 实测检出 | 差异与归因 |
|---|---|---|---|---|
| **官方 4 层参考板** (`prompt-badge-4layer`) | 719 焊盘 / 380 过孔 / 2,475 走线（已量产，最小 LED 脚距 0.198mm） | 合规通过（0 致命） | **`0` 条（0 误报）** | 一致；已由 `tests/test_official_board.py` 永久锁定 |
| **官网下限合规对抗板** (`test_adversarial_jlc_spec`) | 0.15/0.25 最小过孔、0.30/0.45 推荐过孔、0.15mm 焊盘距、0.10mm 线宽、0.20mm 板边 | 合规通过（0 致命） | **`0` 条（0 误报）** | 一致；彻底消除旧版环宽与旧开窗补偿误报 |
| **异网过孔重叠短路板** (`test_adversarial_jlc_spec`) | 异网过孔重叠 `-0.210mm` + 孔边距 `0.150mm` | 必报致命短路 | **`1` 条 fatal (`clearance_via_via`, `-0.210mm`)** | 一致 |
| **内置案例 `case1_clearance`** | 埋入 0.08 盘距 / 0.08 阻焊桥 / 0.03 环宽 / 0.08 线宽 | 4 条 fatal | **`4` 条 fatal** | 一致；`--apply` 4/4 修复且 0 回归 |
| **内置案例 `case2_mask`** | 埋入 0.08 盘距 / 0.08 阻焊桥 / 1.35 钢网 / 丝印压盘 | 2 条 fatal + 2 条 cost | **`4` 条（2 fatal / 2 cost）** | 一致 |
| **地奇星 RA6E2 / Intel H610 (6层)** | 离线展开 175 / 6,485 封装焊盘、6 层铜层、45° OBB | 桌面端 `eext-jlc-order-dfm-checker` 逐条截图核验（需本地 Windows 客户端） | 离线扫描 `99.9 ms` / `4.14 s`（详见 `docs/REAL_BOARD_FEEDBACK.md`） | 待作者在本地 Windows 桌面端打开工程补录官方插件截图完成最终 1:1 存证 |
