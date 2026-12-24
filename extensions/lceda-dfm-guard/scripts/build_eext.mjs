/**
 * 零依赖构建与校验脚本（Node.js 22.x 需 22.13+，23.x 需 23.2+，推荐 24 LTS）。
 * 无需联网 npm install 即可：
 *   1. 校验 iframe/panel.html 内嵌 JavaScript 语法；
 *   2. 将 src/index.ts 编译为嘉立创 EDA 专业版兼容的 dist/index.js (IIFE)；
 *   3. 模拟立创 EDA 宿主 API 冒烟测试全部导出入口函数；
 *   4. 校验 extension.json（32 位 uuid / logo 图标 / entry 产物）并打包可导入的 .eext（ZIP）。
 */

import fs from 'node:fs';
import assert from 'node:assert/strict';
import path from 'node:path';
import vm from 'node:vm';
import zlib from 'node:zlib';
import { fileURLToPath } from 'node:url';
import { stripTypeScriptTypes } from 'node:module';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.resolve(__dirname, '..');

const UUID_RE = /^[0-9a-f]{32}$/i;

function validateManifest() {
  const manifestPath = path.join(EXT_ROOT, 'extension.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const problems = [];
  if (!UUID_RE.test(String(manifest.uuid || ''))) {
    problems.push(`extension.json uuid 必须是 32 位十六进制，当前="${manifest.uuid}"`);
  }
  const logo = manifest.images && manifest.images.logo;
  if (!logo) {
    problems.push('extension.json 缺少 images.logo');
  } else if (!fs.existsSync(path.join(EXT_ROOT, logo))) {
    problems.push(`extension.json 声明的图标不存在：${logo}`);
  }
  if (!manifest.entry) {
    problems.push('extension.json 缺少 entry');
  } else if (!fs.existsSync(path.join(EXT_ROOT, `${manifest.entry}.js`))) {
    problems.push(`extension.json entry 未构建：${manifest.entry}.js`);
  }
  if (problems.length) {
    throw new Error(`扩展清单校验失败：\n  - ${problems.join('\n  - ')}`);
  }
  console.log(`[PASS] extension.json 清单校验通过（uuid=${manifest.uuid} / logo=${logo}）`);
  return manifest;
}

async function verifyPanelHtml() {
  const htmlPath = path.join(EXT_ROOT, 'iframe', 'panel.html');
  const html = fs.readFileSync(htmlPath, 'utf8');
  const match = html.match(/<script>([\s\S]*?)<\/script>/);
  if (!match) {
    throw new Error('iframe/panel.html 缺少内嵌 <script> 标签');
  }
  const script = new vm.Script(match[1], { filename: 'iframe/panel.html' });
  assert.doesNotMatch(html, /<input id="geoPath"[^>]+value="[^"]+"/);
  for (const origin of ['https://pro.lceda.cn', 'http://localhost:19765']) {
    const urls = [];
    const panel = {
      window: { location: new URL(origin), addEventListener() {} },
      document: { getElementById: () => ({}) },
      fetch: async (url) => { urls.push(url); return { json: async () => ({ ok: true }) }; },
    };
    await script.runInNewContext(panel);
    const bridge = origin.startsWith('https:') ? 'http://127.0.0.1:18765' : origin;
    assert.deepEqual(urls, [bridge + '/api/health', bridge + '/api/boards']);
    assert.ok(panel.bridgeError().includes(bridge + '/panel'));
    if (origin.startsWith('https:')) {
      await verifyScanInputs(panel, bridge);
      const messages = [];
      panel.window.parent = { postMessage: (msg) => messages.push(msg.type) };
      panel.window.eda = {};
      await verifyFocusFallbacks(panel.window.eda, panel.focusOnCanvas);
      assert.deepEqual(messages, ['dfm-guard:focus']);
    }
  }
  await verifyBoardMemory(script);
  console.log('[PASS] iframe/panel.html 内嵌 JS、本地轻桥地址、选板记忆及定位回退校验通过');
}

// 纯内存替身，不访问真实板、存储或轻桥。
async function verifyBoardMemory(script) {
  const local = 'http://127.0.0.1:18765/panel';
  const storage = new Map();
  const open = async (url = local, blocked = false) => {
    const fields = { profile: { value: 'jlc_default', options: [{ value: 'jlc_default' }, { value: 'jlc_4layer' }] } };
    const requests = [];
    let reads = 0;
    const panel = {
      window: {
        location: new URL(url), addEventListener() {},
        get localStorage() {
          reads++;
          if (blocked) throw new Error('storage denied');
          return { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v), removeItem: k => storage.delete(k) };
        },
      },
      document: { getElementById: id => fields[id] ??= { value: '', style: {}, classList: { toggle() {} } } },
      fetch: async (target) => {
        requests.push(new URL(target).pathname);
        return { json: async () => ({ ok: true, service: 'dfm-guard', boards: [],
          summary: { total: 1, fatal: 1, cost: 0, delay: 0 },
          violations: [{ severity: 'fatal', objects: ['e10'], location: [1, 2] }] }) };
      },
    };
    await script.runInNewContext(panel);
    assert.deepEqual(requests, ['/api/health', '/api/boards']);
    return { panel, fields, reads };
  };
  const first = await open();
  first.fields.geoPath.value = 'test/one.epcb2';
  first.fields.profile.value = 'jlc_4layer';
  first.panel.document.getElementById('netCurrents').value = 'VBAT=2';
  first.panel.document.getElementById('netVoltages').value = 'VBAT=5,GND=0';
  await first.panel.runScan();
  assert.equal(storage.size, 1);
  const [key, saved] = [...storage][0];
  assert.deepEqual(JSON.parse(saved), { path: 'test/one.epcb2', profile: 'jlc_4layer' });
  const { panel, fields } = await open();
  assert.equal(fields.geoPath.value, 'test/one.epcb2');
  assert.equal(fields.profile.value, 'jlc_4layer');
  assert.match(fields['pane-scan'].textContent, /重新扫描/);
  let clicks = 0;
  panel.focusOnCanvas = () => clicks++;
  panel.focusViolationByIndex(0);
  assert.equal(clicks, 0);
  await panel.runScan();
  panel.focusViolationByIndex(0);
  fields.profile.onchange();
  panel.focusViolationByIndex(0);
  assert.equal(clicks, 1);
  for (const url of ['https://pro.lceda.cn/panel', 'http://localhost:19765/other']) {
    const other = await open(url);
    assert.equal(other.reads, 0);
    other.panel.document.getElementById('geoPath').value = 'test/other.epcb2';
    await other.panel.runScan();
    assert.equal(storage.get(key), saved);
  }
  const denied = await open(local, true);
  assert.match(denied.fields.memoryHint.textContent, /存储不可用/);
  denied.panel.document.getElementById('geoPath').value = 'test/manual.epcb2';
  await denied.panel.runScan();
  assert.match(denied.fields['pane-scan'].innerHTML, /扫描完成/);
  let finish;
  panel.fetch = () => new Promise(resolve => { finish = resolve; });
  const late = panel.runScan();
  panel.forgetBoard();
  finish({ json: async () => ({ ok: true, summary: { total: 1, fatal: 1, cost: 0, delay: 0 },
    violations: [{ severity: 'fatal', objects: ['e10'], location: [1, 2] }] }) });
  await late;
  panel.focusViolationByIndex(0);
  assert.equal(clicks, 1);
  assert.equal(storage.size, 0);
  assert.equal(fields.geoPath.value, '');
  assert.equal(fields.profile.value, 'jlc_default');
  storage.set(key, '{bad');
  assert.equal((await open()).fields.geoPath.value, '');
  assert.equal(storage.size, 0);
}

async function verifyScanInputs(panel, bridge) {
  assert.equal(panel.parseNetValues('HV:1=48，GND：0', '网络电压')['HV:1'], 48);
  const boards = [
    { path: 'cases/case4_physics_current/extracted.json' },
    { path: 'cases/case5_physics_creepage/extracted.json' },
    { path: 'pcb/PCB1_1.epcb2' },
  ];
  const fields = {};
  panel.document.getElementById = (id) => fields[id] ??= { value: '', style: {}, classList: { toggle() {} } };
  const scans = [];
  panel.fetch = async (url, options) => {
    if (options) scans.push([url, JSON.parse(options.body)]);
    return { json: async () => ({ ok: true, boards }) };
  };
  await panel.loadBoards();
  await panel.runScan();
  assert.match(fields['pane-scan'].textContent, /请先选板/);
  const choose = (idx) => { fields.boardPreset.value = String(idx); panel.applyPreset(); };
  choose(0);
  assert.equal(fields.netCurrents.value, 'VBAT=2.0');
  fields.netCurrents.value = 'VBAT=2A';
  await panel.runScan();
  assert.match(fields['pane-scan'].textContent, /网络电流/);
  choose(1);
  fields.netVoltages.value = 'HV=Infinity, GND=0';
  await panel.runScan();
  assert.match(fields['pane-scan'].textContent, /网络电压/);
  assert.equal(scans.length, 0);
  choose(1);
  await panel.runScan();
  assert.equal(scans[0][0], bridge + '/api/scan');
  assert.deepEqual(scans[0][1].net_voltages, { HV_48V: 48, GND: 0 });
  assert.equal(scans[0][1].voltage_surface_class, 'B2');
  choose(2);
  await panel.runScan();
  assert.equal(scans[1][1].geometry_path, boards[2].path);
  assert.deepEqual(scans[1][1].net_voltages, {});
  assert.equal(scans[1][1].voltage_surface_class, 'B4');
  const native = [];
  panel.window.eda = { sys_ClientUrl: { request: async (...args) => {
    native.push(args);
    return { json: async () => ({ ok: true, boards }) };
  } } };
  assert.equal(await panel.checkHealth(), true);
  await panel.runScan();
  assert.deepEqual(native.map(([url, method]) => [url, method]), [
    [bridge + '/api/health', 'GET'], [bridge + '/api/boards', 'GET'], [bridge + '/api/scan', 'POST'],
  ]);
  assert.equal(JSON.parse(native[2][2]).geometry_path, boards[2].path);
  assert.equal(native[2][3].headers['Content-Type'], 'application/json');
  panel.window.eda.sys_ClientUrl.request = async () => { throw new Error('no permission'); };
  assert.equal(await panel.checkHealth(), false);
  delete panel.window.eda;
  boards.length = 0;
  assert.equal(await panel.checkHealth(), true);
  assert.match(fields.boardPreset.innerHTML, /未发现板文件/);
  panel.fetch = async () => { throw new Error('offline'); };
  assert.equal(await panel.checkHealth(), false);
  assert.match(fields.boardPreset.innerHTML, /重连/);
}

// 同一组模拟宿主返回值覆盖面板直接调用和扩展消息入口。
async function verifyFocusFallbacks(eda, focus) {
  const calls = [];
  let notice;
  const id = '6c557123ec54a229'; // case1-blink-baseline 的真实 VIA
  const run = async () => {
    calls.length = 0;
    await focus(1, 2, [id, id, 'PAD_R1_2'], [300, -400]);
  };
  eda.sys_Message = { showToastMessage: (msg) => { notice = msg; calls.push('toast'); } };
  eda.pcb_SelectControl = {
    clearSelected() { return true; },
    doSelectPrimitives(ids) { calls.push(...ids); }, // 旧版允许 void
  };
  eda.dmt_EditorControl = {
    zoomToSelectedPrimitives() { calls.push('zoom'); },
    zoomToRegion(...coords) { calls.push(...coords); },
  };
  await run();
  assert.deepEqual(calls, [180, 420, -280, -520, 'toast']);
  assert.match(notice, /宿主未确认.*按坐标缩放/);
  // 确认丝印 ID 后，焊盘中心不在自动缩放视口内时保留两者。
  eda.pcb_SelectControl.getAllSelectedPrimitives_PrimitiveId = async () => [id];
  eda.dmt_EditorControl.zoomToSelectedPrimitives = async () => ({ left: 0, right: 100, top: -250, bottom: -420 });
  await run();
  assert.deepEqual(calls, [id, 0, 420, -250, -520, 'toast']);
  // 当前客户端 zoomTo 的输入为 mil，但返回的边界缩小了 10 倍。
  eda.dmt_EditorControl.zoomTo = (x, y, scale) => {
    calls.push([x, y, scale]);
    return { left: 0, right: 42, top: -24.5, bottom: -52.5 };
  };
  await run();
  assert.deepEqual(calls, [id, [210, -385, 30], 'toast']);
  eda.dmt_EditorControl.zoomTo = (x, y, scale) => {
    calls.push([x, y, scale]);
    return { left: 105, right: 315, top: -315, bottom: -455 };
  };
  await run();
  assert.deepEqual(calls, [id, [210, -385, 30], [210, -385, 13.5], 'toast']);
  delete eda.dmt_EditorControl.zoomTo;
  eda.dmt_EditorControl.zoomToSelectedPrimitives = async () => ({ left: 0, right: 400, top: -250, bottom: -420 });
  await run();
  assert.deepEqual(calls, [id, 'toast']);
  eda.dmt_EditorControl.zoomToSelectedPrimitives = async () => false;
  await run();
  assert.deepEqual(calls, [id, 180, 420, -280, -520, 'toast']);
  delete eda.dmt_EditorControl.zoomToSelectedPrimitives;
  await run();
  assert.deepEqual(calls, [id, 180, 420, -280, -520, 'toast']);
  const control = eda.pcb_SelectControl;
  const attr = '119fa4d33c18849ce3';
  const wanted = ['e10', id, attr, 'e1234'];
  const invalid = ['LED6.1', 'PAD_R1_2', 'e', ':e10', 'a:b:e10', 'x e10', 'e10!', attr + 'x',
                   id + 'e', id + '0', id.slice(1), '', null, 42, {}];
  control.doSelectPrimitives = async ids => { calls.push(...ids); return true; };
  eda.dmt_EditorControl.zoomToSelectedPrimitives = () => { calls.push('zoom'); };
  control.getAllSelectedPrimitives_PrimitiveId = async () => [...wanted].reverse();
  calls.length = 0;
  await focus(1, 2, ['e10', id, attr, 'U1:e1234', attr, ...invalid], [300, -400]);
  assert.deepEqual(calls, [...wanted, 'zoom', 'toast']);
  assert.ok(notice.includes('宿主确认选中') && notice.includes(attr));
  for (const actual of [[], ['e10'], ['119fa4d33c18849c'], [attr, 'e10']]) {
    calls.length = 0;
    control.getAllSelectedPrimitives_PrimitiveId = async () => actual;
    await focus(1, 2, [attr, 'LED6.1'], [300, -400]);
    assert.deepEqual(calls, [attr, 180, 420, -280, -520, 'toast']);
    assert.match(notice, /不符.*按坐标缩放/);
  }
  control.getAllSelectedPrimitives_PrimitiveId = async () => { throw new Error('unsupported'); };
  await run();
  assert.match(notice, /宿主未确认.*按坐标缩放/);
  delete control.getAllSelectedPrimitives_PrimitiveId;
  await run();
  assert.match(notice, /宿主未确认/);
  for (const bad of [invalid, 'e10', {}, null]) {
    calls.length = 0;
    await focus(1, 2, bad, [300, -400]);
    assert.deepEqual(calls, [180, 420, -280, -520, 'toast']);
    assert.doesNotMatch(notice, /选中/);
  }
  eda.pcb_SelectControl.doSelectPrimitives = async () => false;
  eda.dmt_EditorControl.zoomToSelectedPrimitives = () => calls.push('zoom');
  eda.dmt_EditorControl.zoomToRegion = async () => false;
  await run();
  assert.deepEqual(calls, []); // 不应误报定位成功
}

function buildIndexJs() {
  const tsPath = path.join(EXT_ROOT, 'src', 'index.ts');
  const tsSrc = fs.readFileSync(tsPath, 'utf8');
  const stripped = stripTypeScriptTypes(tsSrc, { mode: 'transform' });

  const exportedNames = [];
  const body = stripped
    .replace(/export\s+async\s+function\s+(\w+)/g, (_, name) => {
      exportedNames.push(name);
      return `async function ${name}`;
    })
    .replace(/export\s+function\s+(\w+)/g, (_, name) => {
      exportedNames.push(name);
      return `function ${name}`;
    });

  const bundle =
    `/* Auto-built from src/index.ts (zero-dependency IIFE bundle for EasyEDA Pro .eext) */\n` +
    `var edaEsbuildExportName = (function () {\n` +
    `  'use strict';\n` +
    `${body}\n` +
    `  return { ${exportedNames.join(', ')} };\n` +
    `})();\n` +
    `var edaExtension = edaEsbuildExportName;\n` +
    `if (typeof module !== 'undefined' && module.exports) { module.exports = edaEsbuildExportName; }\n`;

  const distDir = path.join(EXT_ROOT, 'dist');
  fs.mkdirSync(distDir, { recursive: true });
  const outPath = path.join(distDir, 'index.js');
  fs.writeFileSync(outPath, bundle, 'utf8');
  console.log(`[PASS] 已编译输出 ${path.relative(EXT_ROOT, outPath)} (${bundle.length} bytes, ${exportedNames.length} exports)`);
  return { outPath, bundle, exportedNames };
}

async function smokeTestBundle(bundle) {
  const manifest = JSON.parse(fs.readFileSync(path.join(EXT_ROOT, 'extension.json'), 'utf8'));
  const calls = [];
  const sandbox = {
    module: { exports: {} },
    globalThis: { addEventListener: (ev) => calls.push(['listen', ev]) },
    fetch: async () => ({
      ok: true,
      json: async () => ({ ok: true, version: manifest.version, rules_count: 15 }),
    }),
    eda: {
      sys_Message: { showToastMessage: (msg) => calls.push(['toast', msg]) },
      sys_Dialog: { showInformationMessage: (msg, title) => calls.push(['dialog', title, msg]) },
      sys_IFrame: { openIFrame: async (u, w, h, id) => { calls.push(['iframe', u, id]); return true; } },
      dmt_Pcb: { getCurrentPcbInfo: async () => ({ name: 'RA6E2_MCU' }) },
      dmt_EditorControl: {
        zoomToRegion: (l, r, t, b) => calls.push(['zoom-region', l, r, t, b]),
        zoomToSelectedPrimitives: () => calls.push(['zoom-selected']),
      },
      pcb_SelectControl: {
        clearSelected: () => { calls.push(['clear-selected']); return true; },
        doSelectPrimitives: (ids) => { calls.push(['select-primitives', ...ids]); return true; },
        getAllSelectedPrimitives_PrimitiveId: async () => ['e1097', 'e1115'],
      },
    },
  };
  vm.runInNewContext(bundle, sandbox, { filename: 'dist/index.js' });
  // 立创 EDA 官方 pro-api-sdk（config/esbuild.common.ts）强制按全局 edaEsbuildExportName 取扩展入口
  if (!sandbox.edaEsbuildExportName || typeof sandbox.edaEsbuildExportName !== 'object') {
    throw new Error('dist/index.js 未按官方加载器约定暴露全局 edaEsbuildExportName');
  }
  if (sandbox.edaEsbuildExportName !== sandbox.module.exports) {
    throw new Error('module.exports 与 edaEsbuildExportName 不一致');
  }
  const api = sandbox.edaEsbuildExportName;

  // 验证 extension.json 中声明的每个菜单函数与 activate 均已由 edaEsbuildExportName 导出
  const requiredFns = new Set(['activate']);
  for (const menu of manifest.headerMenus.pcb) {
    for (const item of menu.menuItems) {
      requiredFns.add(item.registerFn);
    }
  }
  for (const fn of requiredFns) {
    if (typeof api[fn] !== 'function') {
      throw new Error(`edaEsbuildExportName 缺少入口函数: ${fn}`);
    }
  }

  api.activate();

  // 策略 A 冒烟：原生图元 ID（含 U1:e1234 形式）→ clearSelected → doSelectPrimitives → zoomToSelectedPrimitives + Toast
  calls.length = 0;
  await api.focusCoordinate(21.768, 6.477, 4.0, ['e1097', 'U1:e1115'], [4916.63, -2845.0]);
  const namesA = calls.map((c) => c[0]);
  for (const key of ['clear-selected', 'select-primitives', 'zoom-selected']) {
    if (!namesA.includes(key)) throw new Error(`宿主冒烟测试缺少策略 A 调用: ${key}（实际: ${namesA.join(',')}）`);
  }
  const selCall = calls.find((c) => c[0] === 'select-primitives');
  if (!selCall || selCall[1] !== 'e1097' || selCall[2] !== 'e1115') {
    throw new Error(`doSelectPrimitives 未收到原生图元 ID: ${JSON.stringify(selCall)}`);
  }
  if (!calls.some((c) => c[0] === 'toast' && String(c[1]).includes('宿主确认选中 e1097, e1115'))) {
    throw new Error('策略 A 缺少选中列表回读提示');
  }

  // 策略 B 冒烟：无可用原生图元 ID 时使用服务端透传的 raw_location_mil 区域缩放
  calls.length = 0;
  await api.focusCoordinate(21.768, 6.477, 4.0, ['PAD_R1_2'], [4916.63, -2845.0]);
  const zoomB = calls.find((c) => c[0] === 'zoom-region');
  if (!zoomB) throw new Error('宿主冒烟测试缺少策略 B zoomToRegion 调用');
  const [, left, right, top, bottom] = zoomB;
  if (
    Math.abs(left - (4916.63 - 120)) > 1e-6 ||
    Math.abs(right - (4916.63 + 120)) > 1e-6 ||
    Math.abs(top - (-2845.0 + 120)) > 1e-6 ||
    Math.abs(bottom - (-2845.0 - 120)) > 1e-6
  ) {
    throw new Error(`zoomToRegion 视窗坐标不正确: ${JSON.stringify([left, right, top, bottom])}`);
  }

  // 策略 B 回退：无 raw_location_mil 时由 mm / 0.0254 反推原始 mil
  calls.length = 0;
  await api.focusCoordinate(25.4, -25.4, 4.0);
  const zoomB2 = calls.find((c) => c[0] === 'zoom-region');
  if (!zoomB2) throw new Error('宿主冒烟测试缺少 mm 回退 zoomToRegion 调用');
  if (
    Math.abs(zoomB2[1] - (1000 - 120)) > 1e-6 ||
    Math.abs(zoomB2[2] - (1000 + 120)) > 1e-6 ||
    Math.abs(zoomB2[3] - (-1000 + 120)) > 1e-6 ||
    Math.abs(zoomB2[4] - (-1000 - 120)) > 1e-6
  ) {
    throw new Error(`mm 回退 zoomToRegion 坐标不正确: ${JSON.stringify(zoomB2)}`);
  }

  calls.length = 0;
  await api.openWorkbenchPanel();
  await api.scanCurrentPcb();
  await api.panelizeCurrentPcb();
  await api.auditSmt6Layer();
  api.aboutDfmGuard();
  const { fetch, eda } = sandbox;
  delete sandbox.fetch;
  eda.sys_ClientUrl = { request: (url, method) => {
    calls.push(['health', url, method]);
    return fetch();
  } };
  sandbox.fetch = () => { throw new Error('fetch disabled by LCEDA'); };
  calls.length = 0;
  await api.scanCurrentPcb();
  assert.deepEqual(calls.map(([name]) => name), ['health', 'iframe', 'toast']);
  delete sandbox.fetch;
  eda.sys_IFrame.openIFrame = async () => false;
  calls.length = 0;
  await api.openWorkbenchPanel();
  assert.deepEqual(calls[0], ['health', 'http://127.0.0.1:18765/api/health', 'GET']);
  assert.deepEqual(calls.map(([name]) => name), ['health', 'dialog']);
  for (const entry of [api.scanCurrentPcb, api.panelizeCurrentPcb]) {
    await entry();
    const [, , message] = calls.at(-1);
    assert.match(message, /--geometry "<目标板>\.epcb2"/);
    assert.doesNotMatch(message, /RA6E2_MCU\.eprj3/);
  }
  await verifyFocusFallbacks(eda, (x, y, ids, raw) => api.focusCoordinate(x, y, 4, ids, raw));
  console.log('[PASS] 模拟立创 EDA 宿主 API 冒烟测试通过（edaEsbuildExportName 入口 + 策略 A 图元高亮 + 策略 B 区域缩放）');
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buf) {
  let c = 0xffffffff;
  for (const b of buf) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

/** 零依赖 ZIP 打包（.eext 即 ZIP），固定时间戳保证逐字节可复现。 */
function packEext(manifest) {
  const entries = [
    'extension.json',
    'dist/index.js',
    'iframe/panel.html',
    'images/logo.png',
    'LICENSE',
  ];
  const DOS_TIME = 0;
  const DOS_DATE = ((2026 - 1980) << 9) | (1 << 5) | 1;

  const locals = [];
  const centrals = [];
  let offset = 0;

  for (const name of entries) {
    const abs = path.join(EXT_ROOT, name);
    if (!fs.existsSync(abs)) {
      throw new Error(`打包缺少文件：${name}`);
    }
    const raw = fs.readFileSync(abs);
    if (name === 'LICENSE') {
      // 保证独立扩展源码和 .eext 都随附完整许可。在仓库内构建时阻止副本漂移。
      const root = path.resolve(EXT_ROOT, '../..');
      const text = raw.toString('utf8').replaceAll('\r\n', '\n');
      if (fs.existsSync(path.join(root, 'pyproject.toml'))) {
        assert.equal(text, fs.readFileSync(path.join(root, 'LICENSE'), 'utf8').replaceAll('\r\n', '\n'),
          '扩展 LICENSE 与根许可证不一致');
      }
      assert.ok(text.includes('SPDX-License-Identifier: ' + manifest.license),
        '扩展 LICENSE 与清单声明不一致');
    }
    const deflated = zlib.deflateRawSync(raw, { level: 9 });
    const nameBuf = Buffer.from(name, 'utf8');
    const crc = crc32(raw);

    const local = Buffer.alloc(30);
    local.writeUInt32LE(0x04034b50, 0);
    local.writeUInt16LE(20, 4);
    local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(8, 8);
    local.writeUInt16LE(DOS_TIME, 10);
    local.writeUInt16LE(DOS_DATE, 12);
    local.writeUInt32LE(crc, 14);
    local.writeUInt32LE(deflated.length, 18);
    local.writeUInt32LE(raw.length, 22);
    local.writeUInt16LE(nameBuf.length, 26);
    local.writeUInt16LE(0, 28);
    locals.push(local, nameBuf, deflated);

    const central = Buffer.alloc(46);
    central.writeUInt32LE(0x02014b50, 0);
    central.writeUInt16LE(0x0014, 4);
    central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8);
    central.writeUInt16LE(8, 10);
    central.writeUInt16LE(DOS_TIME, 12);
    central.writeUInt16LE(DOS_DATE, 14);
    central.writeUInt32LE(crc, 16);
    central.writeUInt32LE(deflated.length, 20);
    central.writeUInt32LE(raw.length, 24);
    central.writeUInt16LE(nameBuf.length, 28);
    central.writeUInt16LE(0, 30);
    central.writeUInt16LE(0, 32);
    central.writeUInt16LE(0, 34);
    central.writeUInt16LE(0, 36);
    central.writeUInt32LE(0, 38);
    central.writeUInt32LE(offset, 42);
    centrals.push(central, nameBuf);

    offset += local.length + nameBuf.length + deflated.length;
  }

  const centralBuf = Buffer.concat(centrals);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0);
  eocd.writeUInt16LE(0, 4);
  eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8);
  eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralBuf.length, 12);
  eocd.writeUInt32LE(offset, 16);
  eocd.writeUInt16LE(0, 20);

  const outPath = path.join(EXT_ROOT, 'dist', `lceda-dfm-guard-${manifest.version}.eext`);
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, Buffer.concat([...locals, centralBuf, eocd]));
  console.log(`[PASS] 已打包 ${path.relative(EXT_ROOT, outPath)}（${entries.length} 个文件，${fs.statSync(outPath).size} bytes）`);
  return outPath;
}

await verifyPanelHtml();
const { bundle } = buildIndexJs();
await smokeTestBundle(bundle);
const manifest = validateManifest();
packEext(manifest);
