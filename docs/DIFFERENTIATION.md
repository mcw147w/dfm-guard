# 差异定位：为什么有了官方免费 DFM 与客户端拼板，还需要 `dfm-guard`？

嘉立创官方已提供开源插件 [`eext-jlc-order-dfm-checker`](https://github.com/easyeda/eext-jlc-order-dfm-checker)、免费网页版 JLCDFM（Gerber 上传 / DFA / BOM / 3D）以及自带 GUI 拼板（支持行列阵列、阴阳拼、旋转倒扣、邮票孔、V-CUT 与一键下单）的官方 DFM 客户端。

`dfm-guard` **不是替代官方云复核或 GUI 编辑器**，而是定位为 **「PCB 制造前端的可编程 CI 守门员 + 事务安全写回 + 多板混拼成本求解器」**——在提交代码、PR 合并和改板迭代阶段提供**本地离线第一道闸**，与官方云复核形成互补闭环。

## 能力逐项对比（如实边界，每项可现场核验）

| 维度 | 嘉立创官方 DFM 客户端 / 网页版 / 插件 | `dfm-guard` | 现场核验方式 |
|---|---|---|---|
| **定位与运行环境** | 桌面 GUI / 云端上传（强于规则广度、DFA/BOM/3D 与一键下单） | **纯离线 CLI + 零依赖 stdio MCP Server**，无需上传设计文件或打开客户端即可直读 `.epcb2`（含内嵌封装库展开、6 层铜层、丝印、弧线板框与铺铜） | `dfm-guard scan --geometry cases/case1_clearance/extracted.json` |
| **事务安全自动修复与写回** | 只提示违例，需人工在编辑器内逐条手改 | **事务安全修复 + 无人闭环 `dfm-guard fix`**：逐条在副本试跑复扫（大板自动走局部邻域增量门禁），引入新增违例或已有违例恶化立即回滚；支持 `WIDEN_TRACE` / `NARROW_TRACE` / `SHIFT_SILK` / `RESIZE_VIA` / `MOVE_COMPONENT` / 独立 `MOVE_PAD` 落盘写回，封装内焊盘默认出建议补丁单绝不破坏库定义 | `dfm-guard fix --project <eprj3> --out out/fixed` / `tests/test_p0_competitor_gaps.py` |
| **存量基线抑制 + 改板回归门禁** | 每次全量检查，存量旧板难以接入 CI | **`scan --baseline .dfm-baseline.json --fail-on new`** + **`dfm-guard diff <old> <new>`**：存量违例自动在 SARIF 中标记 `suppressions`，老仓库首跑全绿、改坏一处精准红一条 | `dfm-guard scan --geometry ... --baseline .dfm-baseline.json --fail-on new` |
| **拼板求解与成本量化** | 官方 DFM 客户端已提供成熟的 GUI 阵列/阴阳拼与一键下单 | 聚焦 **多板混拼 Guillotine 求解 + ≤100×100mm 特价框优化 + 阶梯成本量化 + DFM 联动**（检测到板边 `<0.40mm` 自动切换邮票孔并规划 5mm SMT 工艺边与避铜区），面向脚本化/CI 批量评估 | `dfm-guard mix-panel --board MCU:50x40:1 --board Key:35x20:2` |
| **工艺参考包导出（透明边界）** | 官方客户端可直接输出全层生产 Gerber 并一键下单 | 离线打包 **工艺参考包 ZIP**（AutoCAD R12 `.DXF` + RS-274X `.GKO` 机械边框 + Excellon `.DRL` 钻孔 + 交互 HTML + 中英工艺单 + SHA-256 `manifest.json`；明确标注不含全层铜/阻焊 Gerber，投板需配合源工程导出铜层） | `dfm-guard panelize ... --pack-zip out/craft_ref.zip` |
| **GitHub CI & Code Scanning** | 无原生 GitHub Action / SARIF | 原生 **SARIF v2.1.0（含基线 suppression）** + `action.yml` + 3 OS × 3 Python CI 矩阵 + 确定性输出 | `action.yml` / `.github/workflows/ci.yml` |
| **AI Agent 协议** | 无 | **14 工具零依赖 stdio MCP Server**（JSON-RPC 2.0，含 `dfm_local_context` 局部拓扑上下文）+ 契约测试守住的 `SKILL.md` | `dfm-guard mcp` / `pytest tests/test_mcp_server.py` |
