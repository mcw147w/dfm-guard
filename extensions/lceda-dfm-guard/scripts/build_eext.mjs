/**
 * 零依赖构建与校验脚本（Node.js 22.6+ / 24 LTS 原生支持 TypeScript 剥离）。
 * 无需联网 npm install 即可：
 *   1. 校验 iframe/panel.html 内嵌 JavaScript 语法；
 *   2. 将 src/index.ts 编译为嘉立创 EDA 专业版兼容的 dist/index.js (IIFE)；
 *   3. 模拟立创 EDA 宿主 API 冒烟测试全部导出入口函数；
 *   4. 校验 extension.json（32 位 uuid / logo 图标 / entry 产物）并打包可导入的 .eext（ZIP）。
 */

import fs from 'node:fs';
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

function verifyPanelHtml() {
  const htmlPath = path.join(EXT_ROOT, 'iframe', 'panel.html');
  const html = fs.readFileSync(htmlPath, 'utf8');
  const match = html.match(/<script>([\s\S]*?)<\/script>/);
  if (!match) {
    throw new Error('iframe/panel.html 缺少内嵌 <script> 标签');
  }
  new vm.Script(match[1], { filename: 'iframe/panel.html' });
  console.log('[PASS] iframe/panel.html 内嵌 JS 语法校验通过');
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
    `var edaExtension = (function () {\n` +
    `  'use strict';\n` +
    `${body}\n` +
    `  return { ${exportedNames.join(', ')} };\n` +
    `})();\n` +
    `if (typeof module !== 'undefined' && module.exports) { module.exports = edaExtension; }\n`;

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
      sys_Dialog: { showInformationMessage: (msg, title) => calls.push(['dialog', title]) },
      sys_IFrame: { openIFrame: async (u, w, h, id) => { calls.push(['iframe', u, id]); return true; } },
      dmt_Pcb: { getCurrentPcbInfo: async () => ({ name: 'RA6E2_MCU' }) },
      pcb_Document: { zoomToRegion: (l, r, t, b) => calls.push(['zoom', l, r, t, b]) },
    },
  };
  vm.runInNewContext(bundle, sandbox, { filename: 'dist/index.js' });
  const api = sandbox.module.exports;

  // 验证 extension.json 中声明的每个菜单函数均已导出
  for (const menu of manifest.headerMenus.pcb) {
    for (const item of menu.menuItems) {
      if (typeof api[item.registerFn] !== 'function') {
        throw new Error(`extension.json 声明的入口函数未导出: ${item.registerFn}`);
      }
    }
  }

  api.activate();
  api.focusCoordinate(12.5, 8.0);
  await api.openWorkbenchPanel();
  await api.scanCurrentPcb();
  await api.panelizeCurrentPcb();
  await api.auditSmt6Layer();
  api.aboutDfmGuard();
  console.log(`[PASS] 模拟立创 EDA 宿主 API 冒烟测试通过（触发 ${calls.length} 次宿主调用）`);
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

verifyPanelHtml();
const { bundle } = buildIndexJs();
await smokeTestBundle(bundle);
const manifest = validateManifest();
packEext(manifest);
