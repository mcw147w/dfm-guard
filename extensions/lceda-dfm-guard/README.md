# lceda-dfm-guard · 嘉立创 EDA 专业版伴侣扩展（内部候选 v0.8.0-rc.1，包内版本 0.8.0）

本扩展通过零依赖本地轻桥 `dfm-guard serve`（仅监听 `127.0.0.1:18765`，零外网依赖）把 `dfm-guard` 的 15 条内置规则（13 工艺几何 + 2 物理查表）、违例局部拓扑改板建议与 `≤100×100 mm` 特价框拼板求解直接集成到立创 EDA 专业版侧边栏。

## 1. 启动本地轻桥（零额外 Python 依赖）

```bash
pip install -e .
dfm-guard serve              # 默认监听 http://127.0.0.1:18765
```

## 2. 构建与打包 `.eext` 扩展

```bash
cd extensions/lceda-dfm-guard
npm install
npm run typecheck
npm run build

# 离线零依赖：语法校验 + 编译 dist/index.js + 宿主 API 冒烟 + 清单校验 + 打包 .eext
npm run build:offline
# 产物：dist/lceda-dfm-guard-<version>.eext
```

`build:offline` 会校验 `extension.json` 的 32 位 `uuid`、`images.logo` 图标与 `entry` 产物是否齐全，然后把 `extension.json`、`dist/index.js`、`iframe/panel.html`、`images/logo.png` 和完整的 `LICENSE` 压缩为 `.eext`（ZIP 格式），在嘉立创 EDA 专业版 **设置 → 扩展 → 扩展管理器 → 导入扩展** 即可安装。在本仓库中构建时，脚本会核对扩展目录内的许可证与根目录原文一致。

LCEDA Pro 4.1.128 的扩展主线程禁用 `fetch`。在扩展管理器中为本扩展启用「外部交互」，让 `SYS_ClientUrl.request` 访问本机轻桥。扩展和轻桥请从同一份源码构建，旧版轻桥会把客户端分块发送的请求误读为空。若健康检查正常、扫描却提示缺少工程路径，请先核对运行中的轻桥版本和来源。

多板工程先在编辑器打开目标 PCB，再在面板填写同一份已保存的 `.epcb2`。例如在 RA6E2 工程中选中 `PCB1_1` 并指定 `pcb/PCB1_1.epcb2` 的实际路径。点击违例后可对照网络名、选中图元与焊盘位置。丝印有图元 ID 而焊盘仅有位号时，面板保留丝印选择并将焊盘中心纳入视口。

> 面板内嵌地址策略：仅在 `127.0.0.1` / `localhost` 托管时复用同源轻桥，其余宿主（含 `https://pro.lceda.cn` 网页版）一律回落到 `http://127.0.0.1:18765`，不会把 `/api/scan` 误发到远端站点。

## 3. 菜单功能

| 菜单项 | 功能 |
|---|---|
| `打开 DFM & 拼板工作台面板` | 打开内嵌 IFrame 面板（连接 `127.0.0.1:18765`），支持一键扫描、点击违例选中并缩放、拼板 TOP-3 预览 |
| `快速扫描当前板（连接本地轻桥）` | 显示当前 PCB 名称。轻桥在线时打开面板，请选择对应的已保存文件，多板工程请直接指定目标 `.epcb2`。离线时提供 CLI 命令模板。 |
| `拼板降本求解（≤100×100 特价框）` | 直达拼板 TOP-3 方案与面积参考估算 |
| `6 层免费盘中孔 / SMT 预审指引` | 速查 2026 嘉立创 6 层免费盘中孔与半孔禁 V-CUT 红线 |
