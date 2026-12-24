/**
 * dfm-guard 嘉立创 EDA 专业版（.eext）伴侣扩展入口（v0.7.3）。
 *
 * 设计原则：
 * 1. 通过本地零依赖轻桥 `dfm-guard serve`（仅监听 127.0.0.1:18765）在立创 EDA 内嵌 IFrame 面板中
 *    完成 15 条内置规则（13 工艺几何 + 2 物理查表）扫描、违例定位高亮（pcb_SelectControl + dmt_EditorControl）、局部物理拓扑改板建议与 ≤100×100mm 特价框拼板求解。
 * 2. 若本地轻桥未启动或运行在旧版沙箱，自动优雅降级为一键可复制的 CLI 命令指引。
 */

const BRIDGE_URL = 'http://127.0.0.1:18765';
const EXT_VERSION = '0.7.3';

type HostResult<T> = T | void | Promise<T | void>;
type Viewport = { left: number; right: number; top: number; bottom: number };

declare const eda: {
  sys_Message?: {
    showToastMessage: (message: string, type?: string, timer?: number) => void;
  };
  sys_Dialog?: {
    showInformationMessage: (content: string, title?: string, mainButtonTitle?: string) => void;
  };
  sys_IFrame?: {
    openIFrame?: (url: string, width?: number, height?: number, id?: string) => HostResult<boolean>;
  };
  sys_ClientUrl?: {
    request?: (url: string, method: 'GET') => Promise<Response>;
  };
  dmt_Pcb?: {
    getCurrentPcbInfo?: () => Promise<{ name?: string; uuid?: string } | undefined>;
  };
  dmt_EditorControl?: {
    zoomToRegion?: (left: number, right: number, top: number, bottom: number) => HostResult<boolean>;
    zoomTo?: (x: number, y: number, scaleRatio: number) => HostResult<Viewport | false>;
    zoomToSelectedPrimitives?: () => HostResult<Viewport | false>;
  };
  pcb_SelectControl?: {
    clearSelected?: () => HostResult<boolean>;
    doSelectPrimitives?: (primitiveIds: string[]) => HostResult<boolean>;
    getAllSelectedPrimitives_PrimitiveId?: () => HostResult<string[]>;
  };
};

async function probeBridge(): Promise<{ ok: boolean; version?: string; rules_count?: number }> {
  try {
    // LCEDA 4.1.128 的扩展主线程暴露 fetch，但调用会抛错。优先使用授权的宿主接口。
    const url = `${BRIDGE_URL}/api/health`;
    const client = eda.sys_ClientUrl;
    const resp = typeof client?.request === 'function' ? await client.request(url, 'GET') : await fetch(url);
    if (!resp?.ok) {
      return { ok: false };
    }
    return (await resp.json()) as { ok: boolean; version?: string; rules_count?: number };
  } catch {
    return { ok: false };
  }
}

async function resolveCurrentPcbName(): Promise<string> {
  try {
    const info = await eda.dmt_Pcb?.getCurrentPcbInfo?.();
    if (info?.name) {
      return info.name;
    }
  } catch {
    // 非 PCB 画布或旧版 API 时不猜测本地路径
  }
  return '当前 PCB';
}

function extractPrimitiveIds(objects?: string[]): string[] {
  const out: string[] = [];
  if (!Array.isArray(objects)) return out;
  for (const raw of objects) {
    if (typeof raw !== 'string') continue;
    // ATTR 位号沿用完整的 16 位父 ID + e数字，不能截成父元件或语义焊盘名。
    const seg = /^(?:[a-z][\w.-]*:)?(e\d+|[0-9a-f]{16}(?:e\d+)?)$/i.exec(raw.trim())?.[1];
    if (seg && !out.includes(seg)) out.push(seg);
  }
  return out;
}

// 4.1.128 的 zoomToRegion 可能返回 true 却退回全板。优先用能回读视口的中心缩放。
async function fitFocus(editor: NonNullable<typeof eda.dmt_EditorControl>, x: number, y: number, view: Viewport | undefined, current: () => boolean) {
  const left = Math.min(x - 120, view?.left ?? x);
  const right = Math.max(x + 120, view?.right ?? x);
  const top = Math.max(y + 120, view?.top ?? y);
  const bottom = Math.min(y - 120, view?.bottom ?? y);
  if (typeof editor.zoomTo === 'function') {
    const cx = (left + right) / 2, cy = (top + bottom) / 2;
    try {
      const probe = await editor.zoomTo(cx, cy, 30);
      if (!current()) return false;
      if (probe) {
        // 部分版本的 zoomTo 输入为 mil，返回边界为 0.01 英寸。用目标中心识别单位。
        const mx = (probe.left + probe.right) / 2, my = (probe.top + probe.bottom) / 2;
        const unit = Math.hypot(mx * 10 - cx, my * 10 - cy) < Math.hypot(mx - cx, my - cy) ? 10 : 1;
        const fit = unit * Math.min((probe.right - probe.left) / (right - left),
                                   (probe.top - probe.bottom) / (top - bottom));
        if (fit >= 1 && fit <= 1.6) return true;
        if (Number.isFinite(fit) && fit > 0 && await editor.zoomTo(cx, cy, 30 * fit * 0.9)) return true;
      }
    } catch {
      // 旧版客户端继续用矩形范围定位。
    }
  }
  return current() && typeof editor.zoomToRegion === 'function' && await editor.zoomToRegion(left, right, top, bottom) !== false;
}

let focusNumber = 0;
let focusQueue = Promise.resolve();
let listening = false;

export async function focusCoordinate(
  xMm: number,
  yMm: number,
  spanMm = 4.0,
  objects?: string[],
  rawLocMil?: [number, number],
): Promise<void> {
  void spanMm;
  const request = ++focusNumber;
  const current = () => request === focusNumber;
  // 等待无法取消的宿主调用完成，跳过已被更新的排队目标。
  focusQueue = focusQueue.then(() => {
    if (current()) return focusTarget(xMm, yMm, objects, rawLocMil, current);
  }).catch(() => { /* 宿主不可用时不能阻塞下一次请求。 */ });
  return focusQueue;
}

async function confirmSelection(
  control: typeof eda.pcb_SelectControl, ids: string[], current: () => boolean,
): Promise<boolean | undefined> {
  if (typeof control?.clearSelected !== 'function' ||
      typeof control.doSelectPrimitives !== 'function' ||
      typeof control.getAllSelectedPrimitives_PrimitiveId !== 'function') return;
  try {
    const cleared = await control.clearSelected();
    if (!current()) return;
    if (cleared === undefined) {
      // 旧版返回 void 时，先读回空选区，避免将目标叠加到残留选区。
      const old = await control.getAllSelectedPrimitives_PrimitiveId();
      if (!current() || !Array.isArray(old) || old.length) return;
    } else if (cleared !== true) return;
    const selected = await control.doSelectPrimitives([...ids]);
    if (!current() || selected === false) return;
    const actual = await control.getAllSelectedPrimitives_PrimitiveId();
    if (Array.isArray(actual)) return actual.length === ids.length && ids.every(id => actual.includes(id));
  } catch { /* 无法确认时只允许按坐标定位。 */ }
}

async function focusTarget(
  xMm: number, yMm: number, objects: string[] | undefined,
  rawLocMil: [number, number] | undefined, current: () => boolean,
): Promise<void> {
  const primitiveIds = extractPrimitiveIds(objects);
  let selectedView: Viewport | undefined;

  let selectionNote = '';
  if (primitiveIds.length) {
    const matched = await confirmSelection(eda.pcb_SelectControl, primitiveIds, current);
    if (!current()) return;
    selectionNote = matched ? `宿主确认选中 ${primitiveIds.join(', ')}。`
      : matched === false ? '选中列表与目标不符。' : '宿主未确认选区，可能仍有旧选中项。';
    const editor = eda.dmt_EditorControl;
    if (matched && typeof editor?.zoomToSelectedPrimitives === 'function') {
      try {
        const view = await editor.zoomToSelectedPrimitives();
        if (!current()) return;
        // 位号与焊盘中心可能不在同一视口，只有已确认的选区才参与扩展范围。
        if (view && [view.left, view.right, view.top, view.bottom].every(Number.isFinite) &&
            rawLocMil && [rawLocMil[0], rawLocMil[1]].every(Number.isFinite) &&
            (rawLocMil[0] < view.left || rawLocMil[0] > view.right ||
             rawLocMil[1] < view.bottom || rawLocMil[1] > view.top)) {
          selectedView = view;
        } else if (view !== false) {
          eda.sys_Message?.showToastMessage(selectionNote + '已请求缩放至选中范围。', 'info', 3);
          return;
        }
      } catch { /* 继续尝试坐标缩放。 */ }
    }
  }
  if (!current()) return;

  // 策略 B（兜底）：原始画布 mil 坐标区域缩放（halfMil=120，约 3 mm 视窗）
  const raw: [number, number] =
    Array.isArray(rawLocMil) &&
    rawLocMil.length >= 2 &&
    Number.isFinite(rawLocMil[0]) &&
    Number.isFinite(rawLocMil[1])
      ? rawLocMil
      : [xMm / 0.0254, yMm / 0.0254];
  try {
    if (!raw.every(Number.isFinite)) {
      eda.sys_Message?.showToastMessage(selectionNote + '未提供有效坐标，无法按坐标定位。', 'info', 3);
      return;
    }
    if (!eda.dmt_EditorControl) return;
    if (await fitFocus(eda.dmt_EditorControl, raw[0], raw[1], selectedView, current) && current()) {
      eda.sys_Message?.showToastMessage(`${selectionNote}已请求按坐标缩放至 (${raw[0].toFixed(1)}, ${raw[1].toFixed(1)}) mil`, 'info', 3);
    }
  } catch {
    // 忽略不支持画布缩放的旧版客户端
  }
}

export function activate(): void {
  if (listening) return;
  let focusSource: unknown;
  // 监听 IFrame 面板发来的点击定位消息（如宿主支持 window）
  try {
    const g = globalThis as unknown as {
      addEventListener?: (
        ev: string,
        fn: (e: {
          source?: unknown;
          data?: { type?: string; x?: number; y?: number; objects?: string[]; raw_location_mil?: [number, number] };
        }) => void,
      ) => void;
    };
    if (!g.addEventListener) return;
    g.addEventListener('message', (ev) => {
      if (ev?.data?.type === 'dfm-guard:cancel-focus' && ev.source === focusSource) {
        ++focusNumber;
      } else if (ev?.data?.type === 'dfm-guard:focus' && typeof ev.data.x === 'number' && typeof ev.data.y === 'number') {
        focusSource = ev.source;
        void focusCoordinate(ev.data.x, ev.data.y, 4.0, ev.data.objects, ev.data.raw_location_mil);
      }
    });
    listening = true;
  } catch {
    // 无 DOM 沙箱忽略
  }
}

async function tryOpenPanel(): Promise<boolean> {
  if (!eda.sys_IFrame?.openIFrame) return false;
  try {
    return await eda.sys_IFrame.openIFrame('/iframe/panel.html', 460, 680, 'dfm-guard-panel') !== false;
  } catch {
    return false;
  }
}

export async function openWorkbenchPanel(): Promise<void> {
  const health = await probeBridge();
  if (await tryOpenPanel()) {
    if (health.ok) {
      eda.sys_Message?.showToastMessage(
        `dfm-guard 伴侣面板已连接本地轻桥 v${health.version ?? EXT_VERSION}`,
        'info',
        3,
      );
    } else {
      eda.sys_Message?.showToastMessage(
        '伴侣面板已打开。请检查 dfm-guard serve 和扩展的本地网络访问权限。',
        'warn',
        5,
      );
    }
    return;
  }

  eda.sys_Dialog?.showInformationMessage(
    `当前客户端未能打开面板。请在终端运行 dfm-guard serve 后用浏览器打开\n\n` +
      `${BRIDGE_URL}/panel\n\n` +
      `或直接生成单文件离线工作台双击打开：\n` +
      `dfm-guard demo --geometry <工程>.epcb2 --out out/workbench.html`,
    `dfm-guard v${EXT_VERSION} · 工作台指引`,
    '知道了',
  );
}

export async function scanCurrentPcb(): Promise<void> {
  const pcbName = await resolveCurrentPcbName();
  const health = await probeBridge();

  if (health.ok && await tryOpenPanel()) {
    eda.sys_Message?.showToastMessage(`请在面板内选择 ${pcbName} 已保存的 .epcb2 文件再扫描（${health.rules_count ?? 15} 条规则）`, 'info', 5);
    return;
  }

  const cmd = 'dfm-guard scan --geometry "<目标板>.epcb2" --profile jlc_default --smt-audit --out out/scan';
  eda.sys_Message?.showToastMessage(`已生成 dfm-guard 扫描指令（${pcbName}）`, 'info', 4);
  eda.sys_Dialog?.showInformationMessage(
    `未能连接面板。请检查 dfm-guard serve 和扩展的本地网络访问权限。\n` +
      `也可将下方 "<目标板>.epcb2" 换成 ${pcbName} 已保存的文件路径，在终端执行：\n\n${cmd}\n\n` +
      `• 4 层板切换：--profile jlc_4layer\n` +
      `• 6 层免费盘中孔：--profile jlc_6layer\n` +
      `• 离线工作台：dfm-guard demo --geometry "<目标板>.epcb2" --out out/workbench.html`,
    'dfm-guard · 嘉立创 DFM 扫描指引',
    '知道了',
  );
}

export async function panelizeCurrentPcb(): Promise<void> {
  const pcbName = await resolveCurrentPcbName();
  const health = await probeBridge();
  if (health.ok && await tryOpenPanel()) {
    eda.sys_Message?.showToastMessage(`请选择 ${pcbName} 已保存的 .epcb2 文件，再点击“单板拼板”`, 'info', 5);
    return;
  }
  eda.sys_Dialog?.showInformationMessage(
    `请将 "<目标板>.epcb2" 换成 ${pcbName} 已保存的文件路径，在终端执行：\n\n` +
      `dfm-guard panelize --geometry "<目标板>.epcb2" --qty 30 --auto-safe --html out/panel.html\n\n` +
      `若需在 EDA 侧边栏交互查看，请先运行 dfm-guard serve 后再点击菜单。`,
    'dfm-guard · 拼板降本求解',
    '知道了',
  );
}

export async function auditSmt6Layer(): Promise<void> {
  eda.sys_Dialog?.showInformationMessage(
    '嘉立创 2026 6 层板 + SMT 核心核对项：\n' +
      '1. 6 层板（--profile jlc_6layer）支持免费盘中孔（POFV），内层走线孔到铜 0.17 mm，内层焊盘/外层铜 0.20 mm。\n' +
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
    `dfm-guard v${EXT_VERSION}\n` +
      '嘉立创下单前“避坑 + 省钱”双引擎：确定性 15 条 DFM 门禁（13 工艺几何 + 2 物理查表）× .eprj3 原生拼板求解。\n' +
      '支持本地轻桥（dfm-guard serve）、零依赖 MCP Server（14 工具）与离线可视化工作台。\n' +
      '仓库：https://github.com/mcw147w/dfm-guard\n' +
      '#嘉立创EDA AI生态热身赛',
    '关于 dfm-guard',
    '关闭',
  );
}
