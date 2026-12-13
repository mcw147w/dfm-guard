# MCP 兼容实测模板：Claude Code（待真机实测）

> **状态**：`待真机实测`（本文件为标准化复测模板，请勿在未真实运行前填入虚假日志）。

## 1. MCP Server 接入命令

```bash
claude mcp add dfm-guard -- dfm-guard mcp
```

## 2. 固定四步实测提示词

1. 调用 `dfm_scan` 扫描 `cases/case1_clearance/extracted.json`（`apply_fixes=false`），汇报 `fatal` 数量与规则 ID。
2. 调用 `dfm_scan` 对同一文件执行 `apply_fixes=true`，汇报已应用修复数与修复后 `after.summary.fatal`。
3. 调用 `panelize_solve` 对 `40×30 mm`、目标 `30` 片求解 V-CUT 拼板 TOP-3 方案。
4. 输出一份面向画板工程师的简洁修改与拼板结论。

## 3. 实测回填表

| 项 | 填写内容 |
|---|---|
| 测试日期 | `待填写` |
| 模型版本 | `待填写（如 claude-sonnet-4-x）` |
| Claude Code 版本 | `待填写` |
| Step 1–4 实测结果 | `待填写` |
| 实测截图 / 原始 JSON 摘录 | `待填写` |
