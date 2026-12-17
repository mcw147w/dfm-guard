# eext-jlc-order-dfm-checker（官方开源 DFM 规则扩展，vendored bundle）

本目录只保留**可复现的构建产物与许可证**，用于 `dfm-guard` 的真实板官方规则复核，
不修改上游源码，也不声称等同于官方 JLCDFM 客户端终判。

| 项 | 值 |
|---|---|
| 上游仓库 | <https://github.com/easyeda/eext-jlc-order-dfm-checker> |
| 上游 commit | `a384a0f42dcd9a2305ca348106b9cf03fba3ae67` |
| 许可证 | Apache-2.0（见 [LICENSE](LICENSE)） |
| 产物 | `dfm-ext.js`（IIFE，`globalName=jlcDfmExt`，由上游 `src/index.ts` 打包） |

## 重新构建

```bash
git clone https://github.com/easyeda/eext-jlc-order-dfm-checker.git
cd eext-jlc-order-dfm-checker
git checkout a384a0f42dcd9a2305ca348106b9cf03fba3ae67
npm install esbuild --no-save
npx esbuild src/index.ts --bundle --format=iife --global-name=jlcDfmExt \
  --outfile=build/dfm-ext.js --loader:.json=json
```

## 覆盖范围（18 项板级 DFM 标准）

板材类型 / 层数 / 纵横尺寸 / 板厚 / 外层铜厚 / 内层铜厚 / 过孔类型 / 钻孔直径 /
过孔与焊盘外径 / 有铜槽孔 / 无铜槽孔 / 最小线宽 / 最小线距 / 焊盘与过孔到线间距 /
有铜插件焊盘焊环 / 无铜插件焊盘焊环 / BGA 焊盘 / 丝印字符。

其中可语义映射到 `dfm-guard` 规则 ID 的只有 4 条：`trace_width`（最小线宽）、
`clearance_track`（最小线距 + 焊盘/过孔到线间距）、`via_annular_ring`（有铜/无铜插件焊盘焊环，近似映射）、
`silk_on_pad`（丝印字符，在 dfm-guard 中为 cost）。官方 18 项**没有**「过孔 ↔ 焊盘」检查，
因此 `via_to_pad` 不纳入映射；其余项目（板材/层数/尺寸/铜厚/槽孔/BGA）在 `dfm-guard` 中没有对应规则，
**不计入**混淆矩阵，避免把“未覆盖”误算成“通过”。

## 为什么不是 JLCDFM 客户端 / pcb_Dfm API

- 独立 `嘉立创DFM客户端 4.3.8` 仅提供 GUI（Gerber 导入 → 分析 → 导出 PDF），无可脚本化 CLI；
- LCEDA Pro 公共版 `eda.pcb_Dfm.getDfmAvailability()` 实测返回
  `{"available": false, "reason": "NOT_PRIVATE"}`，官方文档明确「DFM 仅在私有化构建可用」。

因此采用官方**开源规则扩展**，在 LCEDA Pro 无头命令空间内执行，结果来源如实标注为
`official_open_source_dfm_extension`，不冒充 `official_jlcdfm`。
