// Run with node scripts/panel_qty.test.mjs. No builder, host, bridge or board files.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { Script } from 'node:vm';

const html = readFileSync(new URL('../iframe/panel.html', import.meta.url));
const script = new Script(html.toString().match(/<script>([\s\S]*?)<\/script>/)[1]);

test('the bundled panel has the same bytes', () => {
  assert.ok(html.equals(readFileSync(new URL('../../../src/dfm_agent/_bundled/panel.html', import.meta.url))));
});

async function openPanel() {
  const fields = {};
  const field = id => fields[id] ??= {
    value: '', style: {}, classList: { toggle() {} }, innerHTML: '',
    set textContent(text) { this.innerHTML = text; },
  };
  const qty = field('qty');
  qty.value = '30';
  field('geoPath').value = 'synthetic-only.json';
  const requests = [];
  const panel = {
    window: { location: {}, addEventListener() {} },
    document: { getElementById: field },
    fetch: async (url, options) => {
      if (url.endsWith('/api/health')) return { json: async () => ({ ok: false }) };
      assert.ok(url.endsWith('/api/panelize'));
      const { promise, resolve, reject } = Promise.withResolvers();
      requests.push({ qty: JSON.parse(options.body).qty, resolve, reject });
      return { json: () => promise };
    },
  };
  await script.runInNewContext(panel);
  function input(value) {
    qty.value = value;
    qty.oninput?.();
  }
  return {
    field, input, requests, run: panel.runPanelize, changeBoard: panel.detachPreset,
    result: () => field('pane-panel').innerHTML,
  };
}

const success = qty => ({ ok: true, qty, board_w: 40, board_h: 30, layers: 2, plans: [] });

test('30 → 31 invalidates only the single-board result immediately, then waits for a click', async () => {
  const { field, input, requests, run, result } = await openPanel();
  const other = ['pane-scan', 'pane-smt', 'multi-result'];
  for (const id of other) field(id).innerHTML = id;
  const first = run();
  requests[0].resolve(success(30));
  await first;
  assert.match(result(), /目标 30 片/);
  input('31');
  assert.match(result(), /重新计算/);
  assert.doesNotMatch(result(), /目标 30 片/);
  assert.equal(requests.length, 1);
  for (const id of other) assert.equal(field(id).innerHTML, id);
  const second = run();
  assert.deepEqual(requests.map(r => r.qty), [30, 31]);
  requests[1].resolve(success(31));
  await second;
  assert.match(result(), /目标 31 片/);
  for (const id of other) assert.equal(field(id).innerHTML, id);
});

test('same input preserves the service label, clearing the field invalidates it', async () => {
  const { input, requests, run, result } = await openPanel();
  const pending = run();
  input('30');
  requests[0].resolve(success(32)); // Deliberately distinct from the input.
  await pending;
  assert.match(result(), /目标 32 片/);
  input('30.0');
  assert.match(result(), /目标 32 片/);
  input('');
  assert.match(result(), /重新计算/);
  assert.doesNotMatch(result(), /目标 32 片/);
  assert.equal(requests.length, 1);
});

test('clearing 30 invalidates a pending request before the manual default applies', async () => {
  const { input, requests, run, result } = await openPanel();
  const first = run();
  input('');
  requests[0].resolve(success(30));
  await first;
  assert.match(result(), /重新计算/);
  assert.equal(requests.length, 1);
  const next = run();
  assert.equal(requests[1].qty, 30);
  requests[1].resolve(success(30));
  await next;
  assert.match(result(), /目标 30 片/);
});

test('changing the board still invalidates a pending calculation', async () => {
  const { changeBoard, field, requests, run, result } = await openPanel();
  const pending = run();
  field('geoPath').value = 'synthetic-other.json';
  changeBoard();
  requests[0].resolve(success(30));
  await pending;
  assert.match(result(), /重新计算/);
});

test('editing during a request discards its response even after changing back', async () => {
  const { input, requests, run, result } = await openPanel();
  const pending = run();
  input('31');
  input('30');
  requests[0].resolve(success(30));
  await pending;
  assert.match(result(), /重新计算/);
  assert.equal(requests.length, 1);
});

for (const outcome of ['success', 'error', 'reject']) {
  test('late ' + outcome + ' cannot replace the recalculated result', async () => {
    const { input, requests, run, result } = await openPanel();
    const first = run();
    input('31');
    const second = run();
    requests[1].resolve(success(31));
    await second;
    assert.match(result(), /目标 31 片/);
    if (outcome === 'reject') requests[0].reject(new Error('simulated failure'));
    else requests[0].resolve(outcome === 'success' ? success(30) : { ok: false, error: 'old' });
    await first;
    assert.match(result(), /目标 31 片/);
  });
}
