# 差异定位：为什么有了官方免费检查器，还需要 `dfm-guard`？

嘉立创官方已提供开源插件 [`eext-jlc-order-dfm-checker`](https://github.com/easyeda/eext-jlc-order-dfm-checker)（编辑器内下单前检查）。`dfm-guard` 不是重造一个编辑器弹窗，而是把制造前端能力延伸到 **离线自动化、事务安全修复、拼板降本求解与 CI/Agent 生态**。

## 能力逐项对比（一页表，每项可当场验证）

| 维度 | 官方 `eext-jlc-order-dfm-checker` | `dfm-guard` | 现场核验方式 |
|---|---|---|---|
| **运行环境** | 需打开嘉立创 EDA 专业版桌面端 | **纯离线 CLI + 零依赖 stdio MCP Server**，无需桌面端即可直读 `.epcb2`（含内嵌封装库展开、6 层铜层、弧线板框与铺铜） | `dfm-guard scan --geometry cases/case1_clearance/extracted.json` |
| **只报不修 vs 事务安全闭环** | 只提示违例，人工逐条手改 | **事务安全修复 + 无人闭环 `dfm-guard fix`**：逐条在副本试跑复扫，引入新增违例或已有违例恶化立即回滚，且 `--write-project` 仅落盘 `run.applied` | `dfm-guard fix --project <eprj3> --out out/fixed` / `tests/test_adversarial_jlc_spec.py` |
| **改板前后回归门禁** | 无 | **`dfm-guard diff <old> <new>`**：离线比对两版 `.epcb2/.eprj3/.json`，区分已解决/新增回归/持续存在，输出单文件 HTML，新增 fatal 退出码 `1` | `dfm-guard diff cases/case3_baseline/extracted.json cases/case1_clearance/extracted.json` |
| **拼板降本 + DFM 联动** | 无（免费代拼仅支持同款同向） | **单板精确枚举 + 多板 Guillotine 混拼 + 双面 SMT 阴阳拼**，联动板边 `<0.40mm` 冲突自动切换邮票孔、卡 `≤100×100mm` 特价框、自动规划 5mm SMT 工艺边（3 非对称 Mark 点 + 4 定位孔 + 邮票孔避铜区） | `dfm-guard panelize --geometry cases/case1_clearance/extracted.json --qty 30 --html out/panel.html` |
| **CAD / CAM 生产包导出** | 无拼板图纸导出 | 一键导出 AutoCAD R12 `.DXF`、RS-274X `.GKO`、Excellon `.DRL` 与双语工艺单 ZIP | `dfm-guard panelize ... --pack-zip out/fab.zip` |
| **GitHub CI & Code Scanning** | 无 | 原生 **SARIF v2.1.0** + `action.yml` + 3 OS × 3 Python CI 矩阵 + 文档-代码一致性自动审计 | `action.yml` / `.github/workflows/ci.yml` |
| **AI Agent 协议** | 无 | **13 工具零依赖 stdio MCP Server**（JSON-RPC 2.0，支持 NDJSON 与 Content-Length 帧）+ 契约测试守住的 `SKILL.md` | `dfm-guard mcp` / `pytest tests/test_mcp_server.py` |
