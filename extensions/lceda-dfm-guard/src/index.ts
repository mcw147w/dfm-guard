/**
 * dfm-guard 嘉立创 EDA 专业版（.eext）轻量级伴随扩展入口。
 *
 * 设计原则：
 * 1. 遵循立创 EDA Pro 沙箱限制，仅调用官方 `eda.*` API，不依赖 DOM 或外部网络请求。
 * 2. 读取当前 PCB 文档基础信息，一键生成本地 `dfm-guard` CLI / MCP 扫描与 6 层 SMT 预审指令。
 */

declare const eda: {
  sys_Message?: {
    showToastMessage: (message: string, type?: string, timer?: number) => void;
  };
  sys_Dialog?: {
    showInformationMessage: (content: string, title?: string, mainButtonTitle?: string) => void;
  };
  dmt_Pcb?: {
    getCurrentPcbInfo?: () => Promise<{ name?: string; uuid?: string } | undefined>;
  };
};

export function activate(): void {
  // 扩展按 headerMenus 菜单项按需触发，无需常驻轮询
}

export async function scanCurrentPcb(): Promise<void> {
  let pcbName = 'board.eprj3';
  try {
    const info = await eda.dmt_Pcb?.getCurrentPcbInfo?.();
    if (info?.name) {
      pcbName = `${info.name}.eprj3`;
    }
  } catch {
    // 非 PCB 画布或旧版 API 时安全回退默认文件名
  }

  const cmd = `dfm-guard scan --project "${pcbName}" --profile jlc_default --smt-audit --out out/scan`;
  eda.sys_Message?.showToastMessage(`已生成 dfm-guard 扫描指令（${pcbName}）`, 'info', 4);
  eda.sys_Dialog?.showInformationMessage(
    `请在终端中对已保存的工程目录执行：\n\n${cmd}\n\n` +
      `• 4 层板可切换：--profile jlc_4layer\n` +
      `• 6 层免费盘中孔：--profile jlc_6layer\n` +
      `• 一键事务安全修复写回副本：dfm-guard fix --project "${pcbName}" --out out/fixed`,
    'dfm-guard · 嘉立创 DFM 扫描指引',
    '知道了',
  );
}

export async function auditSmt6Layer(): Promise<void> {
  eda.sys_Dialog?.showInformationMessage(
    '嘉立创 2026 6 层板 + SMT 核心核对项：\n' +
      '1. 6 层板（--profile jlc_6layer）支持免费盘中孔（POFV），内层孔到铜放宽至 0.17 mm，外层仍须 ≥ 0.20 mm。\n' +
      '2. 盘中孔距相邻插件孔（PTH）孔壁须 > 1.0 mm，防止过波峰/回流焊漏锡。\n' +
      '3. 整板/拼板建议配置 ≥ 3 个 L 形不对称 Mark 点，中心距板边 ≥ 3.85 mm。\n' +
      '4. 含半孔（Castellated）的板边严禁 V-CUT，必须 CNC 锣空或改用邮票孔。\n\n' +
      '执行命令：dfm-guard scan --project "<工程>.eprj3" --profile jlc_6layer --smt-audit',
    'dfm-guard · 6 层免费盘中孔 / SMT 预审',
    '知道了',
  );
}

export function aboutDfmGuard(): void {
  eda.sys_Dialog?.showInformationMessage(
    'dfm-guard v0.1.0\n' +
      '面向嘉立创产线的确定性 PCB DFM 检查、安全自动修复与拼板求解工具。\n' +
      '支持 CLI / MCP / GitHub Action / 离线 .epcb2 解析与 2.5D Playground。\n' +
      '仓库：https://github.com/mcw147w/dfm-guard\n' +
      '#嘉立创EDA AI生态热身赛',
    '关于 dfm-guard',
    '关闭',
  );
}
