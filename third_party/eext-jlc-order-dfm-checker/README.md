# eext-jlc-order-dfm-checker（官方开源 DFM 规则扩展，vendored bundle）

本目录保留**可复现的构建产物、说明与许可通知**，用于 `dfm-guard` 的真实板官方规则复核，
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
npm ci --ignore-scripts
npx --no-install esbuild src/index.ts --bundle --format=iife --global-name=jlcDfmExt \
  --outfile=build/dfm-ext.js --loader:.json=json
```

## 发行时应保留的通知

EasyEDA 发布，固定版 [源码](https://github.com/easyeda/eext-jlc-order-dfm-checker/tree/a384a0f42dcd9a2305ca348106b9cf03fba3ae67/src) 和 [依赖锁](https://github.com/easyeda/eext-jlc-order-dfm-checker/blob/a384a0f42dcd9a2305ca348106b9cf03fba3ae67/package-lock.json) 对应 Apache-2.0，未见独立 NOTICE。本地用 esbuild **0.24.2** 将 TypeScript、清单和内置 JSZip 浏览器包转为 IIFE，未手改上游源文件。2026-12-23 从固定 Git 源文件、清单及校验过摘要的 npm 包隔离重建，得到与仓库相同的 Git blob `b03d5047c5b19315811d1da73b2b888e3aaeb857`。这是构建后的代码，不能冒称原始源码。若再次修改，应在修改文件中显著标记。

保留 JS 尾部版权注释，并随副本一并提供本说明、[LICENSE](LICENSE) 和以下原文。下表按实际浏览器包核查，未把构建工具的整棵依赖树视作发行物。

| 组件和来源 | 保留原文 | 核对依据 |
|---|---|---|
| [JSZip 3.10.1](https://registry.npmjs.org/jszip/-/jszip-3.10.1.tgz) | [双许可全文](licenses/jszip-3.10.1.txt)，此处选用 MIT 选项 | `dist/jszip.min.js` 参与重建，包尾列明版本及 pako。以下模块编号在同一发行包的 `dist/jszip.js` 中复核。 |
| [immediate 3.0.6](https://registry.npmjs.org/immediate/-/immediate-3.0.6.tgz) | [LICENSE.txt](licenses/immediate-3.0.6.txt) | 模块 36 命中 `lib/browser.js` |
| [lie 3.3.0](https://registry.npmjs.org/lie/-/lie-3.3.0.tgz) | [license.md](licenses/lie-3.3.0.txt) | 模块 37 命中 `lib/browser.js` |
| [pako 1.0.5](https://registry.npmjs.org/pako/-/pako-1.0.5.tgz) | [MIT](licenses/pako-1.0.5.txt) 和 [zlib 源码头](licenses/pako-zlib.txt) | 模块 38–53 与该版 16 个非 dist 源文件内容匹配（去外围空白）。锁文件另列的安装版 1.0.11 仅命中 7/16，不能直接代表预打包版本。 |
| [setimmediate 1.0.5](https://registry.npmjs.org/setimmediate/-/setimmediate-1.0.5.tgz) | [LICENSE.txt](licenses/setimmediate-1.0.5.txt) | 模块 54 命中 `setImmediate.js` |

组件版本是内容匹配证据，可能存在共用相同代码的版本。`readable-stream` 引用指向模块 16 的 JSZip 适配代码，`stream` 映射为 `undefined`，未见其实现打入。校验值见 [SHA256SUMS](SHA256SUMS)，统一以 LF 计算。打包器、省略注释的压缩过程和后续修改均不取消原通知。本目录不随 DFM Guard wheel、sdist 或 `.eext` 分发。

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
