/**
 * 零依赖构建与校验脚本（Node.js 22.6+ / 24 LTS 原生支持 TypeScript 剥离）。
 * 无需联网 npm install 即可：
 *   1. 校验 iframe/panel.html 内嵌 JavaScript 语法；
 *   2. 将 src/index.ts 编译为嘉立创 EDA 专业版兼容的 dist/index.js (IIFE)；
 *   3. 模拟立创 EDA 宿主 API 冒烟测试全部导出入口函数。
 */

import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { stripTypeScriptTypes } from 'node:module';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const EXT_ROOT = path.resolve(__dirname, '..');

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

verifyPanelHtml();
const { bundle } = buildIndexJs();
await smokeTestBundle(bundle);
