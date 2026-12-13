# `lceda-dfm-guard` · 嘉立创 EDA 专业版（`.eext`）轻量伴随扩展

本目录为 `dfm-guard` 的立创 EDA 专业版扩展脚手架，遵循官方 [`easyeda/pro-api-sdk`](https://github.com/easyeda/pro-api-sdk) 与 `extension.json` 规范，用于在 PCB 编辑器顶部菜单中快速唤起 `dfm-guard` 扫描指引与 2026 嘉立创 6 层免费盘中孔 / SMT 预审核对项。

## 菜单项

在立创 EDA 专业版 PCB 界面顶部菜单 `dfm-guard` 下提供 3 项快捷入口：

1. **导出当前板并生成 DFM 扫描命令**（`scanCurrentPcb`）：读取当前 PCB 名称并生成 `dfm-guard scan --smt-audit` 与 `dfm-guard fix` 命令。
2. **6 层免费盘中孔 / SMT 预审指引**（`auditSmt6Layer`）：展示 `jlc_6layer` 核心红线（内外层孔到铜、POFV-PTH > 1.0 mm、L 形 Mark 点、半孔边禁 V-CUT）。
3. **关于 dfm-guard**（`aboutDfmGuard`）：展示版本、仓库链接与赛事话题信息。

## 本地构建与导入

> 本扩展为可选生态配套，不影响主仓库纯 Python 零重依赖运行。

```bash
cd extensions/lceda-dfm-guard
npm install
npm run typecheck
npm run build
```

如需打包为 `.eext` 并导入立创 EDA 专业版：

1. 按官方文档补充自定义图标 `images/logo.png` 并通过官方 `easyeda-api-sdk` 执行 `npm run build` 生成 `uuid` 与 `.eext` 压缩包；
2. 打开立创 EDA 专业版 → **设置** → **扩展管理器** → **导入本地扩展（`.eext`）** 即可启用。

## 与主仓库 CI / 规则注册表协同

- 支持 `--profile jlc_2026q1` 季度锁定预设与 `dfm-guard rules --json` 机器可读规则注册表。
- CI 流水线可搭配 `scan/ci --junit` 与仓库根目录 `.pre-commit-hooks.yaml`（`dfm-guard-scan`）。
