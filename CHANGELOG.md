# Changelog

## [Unreleased] - S-Tier Deep Engineering & R3 Spec Audit Closure

### Added
- **铺铜（Copper Pour / Zone / Fill）全链路支持**：`models.Zone`、`epcb2.py` 离线解析铜层 `POUR` / `FILL` / `COPPERAREA` 多边形（含弧段离散），并在 `clearance_pad_pad` 中执行铺铜到同层异网焊盘/过孔/走线铜距检查（同网铺铜 0 误报）。
- **孔到孔全形态 2×2 矩阵**：`clearance_via_via` 补齐 `Via ↔ PTH/槽孔`、`PTH/槽孔 ↔ PTH/槽孔` 机械孔边距检测（≥0.20 mm），支持圆孔与旋转胶囊槽孔精确距离。
- **无人闭环一键修复命令 `dfm-guard fix --project <eprj3> --out <dir>`**：一条命令串联离线加载 → 事务安全修复 → copy-first 写回 `run.applied` → `lceda-pro format validate` 校验 → 磁盘复扫 `diff.html` + `fix_summary.json`。
- **改板前后对比 `dfm-guard diff <before> <after>` & MCP `dfm_diff`**：通吃 `.json` / `.epcb2` / `.eprj3`，输出单文件 HTML 与回归门禁退出码（新增 fatal 返回 `1`）。
- **SMT 产线工艺边规划 `plan_smt_craft_rails`**：5 mm 工艺边自动生成 3 枚非对称光学 Mark 点、4 枚 2.0 mm NPTH 定位孔及四边邮票孔避铜安全区间。
- **GitHub Action & 3×3 CI 矩阵**：新增 `action.yml`、`.github/workflows/ci.yml`（Ubuntu/Windows/macOS × Python 3.10/3.11/3.12）、`docs/DIFFERENTIATION.md`、`docs/OFFICIAL_PARITY.md` 与 `scripts/run_judge_demo.py`。

### Fixed
- **P0 嘉立创官方工艺口径重构**：单边过孔环宽 `0.10 → 0.050 mm`（官网最小 `0.15/0.25` 与推荐 `0.30/0.45` 均 0 误报）；阻焊桥对齐 2025-06 LDI 1:1 开窗（`expansion=0.00 mm`，官方 4 层参考板 0 误报）；`trace_width` 升为 `fatal`；全部 13 条规则 `format_basis(cfg)` 单一真源动态渲染。
- **事务安全门防短路 & 防已有违例恶化**：`pipeline.py` 逐条试跑复扫，新增违例、已有违例 `measured` 恶化或 fatal 上升均立即回滚为 `MANUAL`；`--write-project` 修正为仅写回 `run.applied`。
- **Windows GBK 编码兼容性**：`run_judge_demo.py` 与测试子进程统一显式指定 UTF-8 编码，彻底消除标准中文 Windows 控制台解码崩溃。
- **文档与代码一致性审计**：收紧 `scripts/doc_consistency_audit.py`，清理 `README.md`、`SKILL.md`、`SHOWCASE_DATA.md`、`case1` 注释中的全部过期数字。

## [0.1.0] - 2026-12-08
- 初始参赛版本：DFM 预检引擎、单板/多板混拼 Guillotine 求解器、交互式 SVG 报告、CAD/CAM 导出与 stdio MCP Server。
