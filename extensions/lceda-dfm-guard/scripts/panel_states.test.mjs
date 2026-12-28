// Run directly with Node. The real iframe script runs against in-memory DOM and transport stubs.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { Script } from 'node:vm';
import { stripTypeScriptTypes } from 'node:module';

const html = readFileSync(new URL('../iframe/panel.html', import.meta.url), 'utf8');
const script = new Script(html.match(/<script>([\s\S]*?)<\/script>/)[1]);
const clean = {ok:true, summary:{total:0, fatal:0, cost:0, delay:0}, violations:[]};

async function openPanel({native = true, offline = false} = {}) {
  const fields = {};
  const field = id => fields[id] ??= {
    value:'', style:{}, innerHTML:'', classList:{toggle() {}},
    set textContent(text) { this.innerHTML = text; },
  };
  field('profile').value = 'jlc_default';
  field('geoPath').value = 'synthetic.json';
  const calls = [], messages = [];
  const state = {offline, result: clean, boards: []};
  async function request(channel, url, method, body) {
    calls.push({channel, url, method, body:body && JSON.parse(body)});
    if (state.offline) throw new Error(native ? 'permission denied' : 'connection refused');
    if (url.endsWith('/api/health') && state.healthReply) return state.healthReply();
    if (url.endsWith('/api/boards') && state.boardsReply) return state.boardsReply();
    if (url.endsWith('/api/health')) return {json:async () => ({
      ok:true, service:'dfm-guard', version:'0.7.3', rules_count:15,
    })};
    if (url.endsWith('/api/boards')) return {json:async () => ({ok:true, boards:state.boards})};
    if (state.reply) return state.reply();
    if (state.pending) {
      const reply = Promise.withResolvers();
      state.pending.push(reply);
      return {json:() => reply.promise};
    }
    if (url.endsWith('/api/scan')) return {json:async () => state.result};
    throw new Error('unexpected route');
  }
  const panel = {
    document:{getElementById:field},
    window:{
      location:{}, addEventListener(type, fn) { if (type === 'message') state.receive = fn; },
      parent:{postMessage:message => messages.push(message)},
      eda:native ? {sys_ClientUrl:{request:(...args) => request('host', ...args)}} : undefined,
    },
    fetch:(url, options) => request('fetch', url, options?.method ?? 'GET', options?.body),
  };
  await script.runInNewContext(panel);
  return {state, field, calls, messages, panel, scan:panel.runScan, view:() => field('pane-scan').innerHTML};
}

for (const native of [true, false]) {
  test(native ? 'host denies permission without fallback' : 'service stopped with manual reconnect', async () => {
    const {state, field, calls, view, panel, scan} = await openPanel({native, offline:true});
    assert.match(field('status').innerHTML, /未连接/);
    assert.match(field('boardPreset').innerHTML, /重连/);
    await scan();
    assert.match(view(), /dfm-guard serve/);
    assert.match(view(), /权限/);
    assert.doesNotMatch(view(), /扫描完成|0 项违例/);
    assert.deepEqual(calls.map(c => c.channel), Array(2).fill(native ? 'host' : 'fetch'));
    state.offline = false;
    assert.equal(await panel.checkHealth(), true);
    assert.match(field('status').innerHTML, /在线.*15 规则/);
    assert.deepEqual(calls.map(c => c.method), ['GET', 'POST', 'GET', 'GET']);
    assert.ok(calls.every(c => c.url.startsWith('http://127.0.0.1:18765/api/')));
  });
}

test('empty path never requests a scan', async () => {
  const {field, calls, view, scan} = await openPanel();
  field('geoPath').value = '   ';
  await scan();
  assert.match(view(), /请先选板.*\.epcb2/);
  assert.ok(calls.every(c => c.method === 'GET'));
});

test('representative finding displays guidance and sends focus, bad path clears stale targets', async () => {
  const {state, messages, field, calls, view, panel, scan} = await openPanel();
  const objects = ['V3_3', 'V3_4'];
  state.result = {
    ok:true, summary:{total:1, fatal:1, cost:0, delay:0},
    violations:[{rule:'clearance_via_via', severity:'fatal', message:'短路风险',
      objects, location:{x:12.675, y:12.4}, raw_location_mil:[499, 488]}],
    local_contexts:[{objects, agent_guidance_summary:'禁止自动移动或缩孔。'}],
  };
  await scan();
  assert.match(view(), /focusViolationByIndex\(0\)/);
  assert.match(view(), /禁止自动移动/);
  await panel.focusViolationByIndex(0);
  assert.equal(messages[0].type, 'dfm-guard:focus');
  assert.deepEqual(messages[0].objects, objects);
  assert.deepEqual(messages[0].raw_location_mil, [499, 488]);
  field('geoPath').value = 'missing.epcb2';
  state.result = {ok:false, error:'工程或快照文件不存在 <demo>'};
  await scan();
  assert.equal(calls.at(-1).body.geometry_path, 'missing.epcb2');
  assert.match(view(), /扫描失败.*&lt;demo&gt;/);
  assert.doesNotMatch(view(), /<demo>|短路风险|扫描完成|0 项违例/);
  await panel.focusViolationByIndex(0);
  assert.deepEqual(messages.map(m => m.type), ['dfm-guard:focus', 'dfm-guard:cancel-focus']);
});

test('valid baseline shows zero and no clickable findings or write request', async () => {
  const {calls, view, scan} = await openPanel();
  await scan();
  assert.match(view(), /0 项违例/);
  assert.match(view(), /Fatal 0 \/ Cost 0 \/ Delay 0/);
  assert.doesNotMatch(view(), /focusViolationByIndex|扫描失败/);
  const posts = calls.filter(c => c.method === 'POST');
  assert.equal(posts.length, 1);
  assert.ok(posts[0].url.endsWith('/api/scan'));
  assert.equal(posts[0].body.profile, 'jlc_default');
  assert.equal(posts[0].body.apply_fixes, undefined);
});

const finding = {ok:true, summary:{total:1, fatal:0, cost:1, delay:0},
  violations:[{rule:'trace_width', severity:'cost', objects:['e12'], location:[1,2], message:'trace'}]};

test('missing, malformed and contradictory scan results never show green or keep a target', async () => {
  const {state, scan, panel, view, messages} = await openPanel();
  for (const invalid of [
    {ok:true}, {ok:true, summary:clean.summary}, {ok:true, violations:[]},
    {...clean, violations:{}}, {...clean, summary:{total:0}},
    {...clean, summary:{...clean.summary, total:'0'}}, {...clean, ok:1},
    {...clean, summary:{...clean.summary, delay:1}}, {...finding, summary:clean.summary},
    {...finding, summary:{total:1, fatal:1, cost:0, delay:0}},
    {...finding, violations:[null]}, {...finding, violations:[{severity:'other', objects:[]}]},
  ]) {
    state.result = finding;
    await scan();
    assert.match(view(), /focusViolationByIndex/);
    state.result = invalid;
    await scan();
    assert.match(view(), /扫描失败.*违例列表/);
    assert.doesNotMatch(view(), /扫描完成|0 项违例|focusViolationByIndex/);
    await panel.focusViolationByIndex(0);
    assert.equal(messages.length, 0);
  }
});

const boardPlan = {ok:true, board_w:40, board_h:30, layers:2, qty:31, plans:[{
  title:'grid', rank:1, cols:2, rows:2, per_panel:4, panel_w:90, panel_h:70,
  utilization_pct:76.2, unit_cost_cny:null, within_100x100:true, svg:'<svg/>',
}]};
const mixed = {ok:true, panel_w:98, panel_h:77, placed_count:5, utilization_pct:70,
  within_100x100:true, full_vcut_feasible:true, recommended_cut:'vcut', svg:'<svg/>'};
const smt = {ok:true, board_name:'latest', readiness_score:93, warnings:[],
  recommended_stencil_mm:0.12, stencil_reason:'test', fiducial_count:1, edge_clamp_risk_count:0,
  via_in_pad_count:0, micro_drill_via_count:0};

for (const [action, id, success, label, malformed] of [
  ['runSmtAudit', 'pane-smt', smt, /latest.*93/, [{warnings:null}, {readiness_score:101}]],
  ['runMultiPanel', 'multi-result', mixed, /98×77/, [{placed_count:0}, {panel_w:'98'}]],
  ['runPanelize', 'pane-panel', boardPlan, /目标 31 片/, [{plans:null}, {plans:[{}]}]],
  ['runScan', 'pane-scan', finding, /trace_width/, [{violations:null}, {summary:clean.summary}]],
]) {
  test(action + ' bridge: host and fetch transport failures give recovery steps', async () => {
    for (const native of [true, false]) {
      const {state, panel, field, calls} = await openPanel({native});
      state.boards = [{label:'previous', path:'previous.epcb2'}];
      const goodBody = async () => success;
      for (const reply of [
        () => { throw new Error('offline'); }, () => null, () => ({}),
        () => ({json:async () => null}), () => ({json:async () => ({})}),
        () => ({json:async () => { throw new SyntaxError('not JSON'); }}),
        () => ({ok:false, json:goodBody}), () => ({status:503, json:goodBody}),
        () => ({status:0, json:async () => ({ok:false, error:'network'})}),
        () => ({ok:false, status:502, json:async () => ({ok:false})}),
      ]) {
        assert.equal(await panel.checkHealth(), true);
        assert.match(field('boardPreset').innerHTML, /previous/);
        state.reply = reply;
        await panel[action]();
        const html = field(id).innerHTML;
        assert.match(html, /dfm-guard serve.*权限/);
        assert.match(field('status').innerHTML, /未连接/);
        assert.match(field('boardPreset').innerHTML, /重连/);
        field('boardPreset').value = '0';
        panel.applyPreset();
        assert.equal(field('geoPath').value, 'synthetic.json');
        assert.doesNotMatch(html, /格式错误|扫描完成|目标 31|混拼尺寸|SMT 准备度|无 SMT/);
      }
      assert.ok(calls.every(c => c.channel === (native ? 'host' : 'fetch')));
    }
  });

  test(action + ' bridge: service errors survive HTTP 400 and successful transport', async () => {
    const {state, panel, field} = await openPanel();
    const statusBefore = field('status').innerHTML, boardsBefore = field('boardPreset').innerHTML;
    for (const status of [400, 200]) {
      state.reply = () => ({status, ok:status === 200, json:async () => ({ok:false, error:'无效 <item>'})});
      await panel[action]();
      assert.match(field(id).innerHTML, /失败：无效 &lt;item&gt;/);
      assert.doesNotMatch(field(id).innerHTML, /<item>|dfm-guard serve|格式错误/);
      assert.equal(field('status').innerHTML, statusBefore);
      assert.equal(field('boardPreset').innerHTML, boardsBefore);
    }
    if (action === 'runMultiPanel') {
      state.reply = () => ({json:async () => ({ok:false, reason:'空间不足'})});
      await panel[action]();
      assert.match(field(id).innerHTML, /混拼失败：空间不足/);
      assert.equal(field('status').innerHTML, statusBefore);
    }
  });

  test(action + ' bridge: invalid success never renders results and a valid reply recovers', async () => {
    const {state, panel, field} = await openPanel();
    for (const data of [{}, {ok:true}, ...[{ok:1}, {error:'contradiction'}, ...malformed].map(x => ({...success, ...x}))]) {
      state.reply = () => ({ok:true, status:200, json:async () => data});
      await panel[action]();
      assert.match(field(id).innerHTML, /失败.*格式错误/);
      assert.doesNotMatch(field(id).innerHTML, /dfm-guard serve|<strong>|无 SMT/);
      assert.match(field('status').innerHTML, /在线/);
    }
    state.reply = () => ({ok:true, status:200, json:async () => success});
    await panel[action]();
    assert.match(field(id).innerHTML, label);
  });

  test(action + ' direct retry recovers without probing, replaying or claiming a verified version', async () => {
    for (const native of [true, false]) {
      const {state, panel, field, calls} = await openPanel({native});
      const [other, otherId] = id === 'pane-scan' ? ['runSmtAudit','pane-smt'] : ['runScan','pane-scan'];
      state.offline = true;
      await panel[other]();
      await panel[action]();
      assert.match(field('status').innerHTML, /未连接/);
      assert.match(field(otherId).innerHTML, /dfm-guard serve/);
      state.offline = false;
      const count = calls.length;
      state.reply = () => transport(success);
      await panel[action]();
      assert.match(field(id).innerHTML, label);
      assert.match(field('status').innerHTML, /轻桥已响应/);
      assert.doesNotMatch(field('status').innerHTML, /未连接|在线 v|15 规则/);
      assert.match(field('boardPreset').innerHTML, /重连.*刷新板列表/);
      assert.match(field(otherId).innerHTML, /手动/);
      assert.doesNotMatch(field(otherId).innerHTML, /dfm-guard serve|权限|正在/);
      assert.deepEqual(calls.slice(count).map(c => [c.channel, c.method]), [[native ? 'host' : 'fetch', 'POST']]);
      assert.equal(await panel.checkHealth(), true);
      assert.match(field('status').innerHTML, /在线 v0\.7\.3.*15 规则/);
      assert.match(field(id).innerHTML, label);
    }
  });

  test(action + ' render failure stays local, clears targets and permits a manual retry', async () => {
    for (const native of [true, false]) {
      const {state, panel, field, calls, messages} = await openPanel({native});
      state.boards = [{label:'retained', path:'retained.epcb2'}];
      await panel.loadBoards();
      const status = field('status').innerHTML, choices = field('boardPreset').innerHTML;
      const box = field(id);
      let html = box.innerHTML, fail = true;
      Object.defineProperty(box, 'innerHTML', {
        get() { return html; },
        set(value) {
          if (fail && label.test(value)) {
            fail = false;
            throw new Error('synthetic render error');
          }
          html = value;
        },
      });
      state.reply = () => transport(success);
      const count = calls.length;
      await panel[action]();
      assert.equal(fail, false);
      assert.match(html, /结果显示失败.*重试/);
      assert.doesNotMatch(html, /synthetic|权限|dfm-guard serve|正在|focusViolation/);
      assert.equal(field('status').innerHTML, status);
      assert.equal(field('boardPreset').innerHTML, choices);
      await panel.focusViolationByIndex(0);
      assert.deepEqual(messages, []);
      assert.equal(calls.length, count + 1);
      await panel[action]();
      assert.match(html, label);
    }
  });

  test(action + ' never restores pre-reconnect results, errors or loading state', async () => {
    for (const native of [true, false]) {
      for (const outcome of ['success', 'business', 'reject']) {
        const {state, panel, field, calls, messages} = await openPanel({native});
        field('netCurrents').value = 'VBAT=2';
        field('qty').value = '31';
        state.pending = [];
        const old = panel[action]();
        state.boardsReply = () => transport(boardsReply('fresh'));
        state.healthReply = () => transport(healthReply('new'));
        assert.equal(await panel.checkHealth(), true);
        assert.deepEqual(calls.slice(-2).map(c => new URL(c.url).pathname), ['/api/health', '/api/boards']);
        const after = field(id).innerHTML;
        assert.doesNotMatch(after, /正在|无法连接/);
        if (outcome === 'reject') state.pending[0].reject(new Error('old'));
        else state.pending[0].resolve(outcome === 'success' ? success : {ok:false, error:'obsolete'});
        await old;
        assert.equal(field(id).innerHTML, after);
        assert.match(field('status').innerHTML, /在线 vnew/);
        assert.match(field('boardPreset').innerHTML, /fresh/);
        assert.equal(field('netCurrents').value, 'VBAT=2');
        assert.equal(field('qty').value, '31');
        assert.equal(calls.filter(c => c.method === 'POST').length, 1);
        await panel.focusViolationByIndex(0);
        assert.deepEqual(messages, []);
      }
    }
  });

  test(action + ' ignores late success, error and rejection on the same board', async () => {
    const {state, panel, field} = await openPanel();
    field('qty').value = '31';
    for (const outcome of ['success','error','reject']) {
      state.pending = [];
      const first = panel[action]();
      const second = panel[action]();
      const [old, latest] = state.pending;
      latest.resolve(success);
      await second;
      const shown = field(id).innerHTML;
      assert.match(shown, label);
      if (outcome === 'reject') old.reject(new Error('late'));
      else old.resolve(outcome === 'error' ? {ok:false,error:'late'} : clean);
      await first;
      assert.equal(field(id).innerHTML, shown);
      assert.match(field('status').innerHTML, /在线/);
    }
    const late = Promise.withResolvers();
    state.reply = () => late.promise;
    const oldRequest = panel[action]();
    state.reply = () => ({ok:true, status:200, json:async () => success});
    await panel[action]();
    const latest = field(id).innerHTML;
    assert.match(latest, label);
    late.resolve({ok:false, status:503, json:async () => success});
    await oldRequest;
    assert.equal(field(id).innerHTML, latest);
  });
}

test('only dependent results expire, including requests already in flight', async () => {
  const {panel, field, state, view, messages} = await openPanel();
  state.pending = [];
  const smt = panel.runSmtAudit(), multi = panel.runMultiPanel(), grid = panel.runPanelize();
  for (const key of ['netCurrents', 'netVoltages', 'tempRise', 'surfaceClass']) {
    const input = field(key);
    const edit = key === 'surfaceClass' ? input.onchange : input.oninput;
    for (const early of [true,false]) {
      const scan = panel.runScan();
      const reply = state.pending.at(-1);
      if (early) {
        reply.resolve(finding);
        await scan;
        assert.match(view(), /trace_width/);
      }
      input.value = key === 'surfaceClass' ? 'B2' : key === 'tempRise' ? '25' : 'VCC=2';
      edit();
      if (!early) {
        reply.resolve(finding);
        await scan;
      }
      assert.match(view(), /重新扫描/);
      await panel.focusViolationByIndex(0);
      assert.equal(messages.length, 0);
    }
  }
  assert.match(field('pane-smt').innerHTML, /正在执行/);
  field('profile').value = 'jlc_4layer';
  field('profile').onchange();
  field('multiSpec').oninput();
  state.pending[0].resolve({ok:true, board_name:'stale'});
  state.pending[1].reject(new Error('stale'));
  state.pending[2].resolve({...boardPlan, qty:30, plans:[]});
  await Promise.all([smt, multi, grid]);
  assert.match(field('pane-smt').innerHTML, /重新执行/);
  assert.match(field('multi-result').innerHTML, /重新求解/);
  assert.match(field('pane-panel').innerHTML, /目标 30 片/);
  assert.equal(field('netCurrents').value, 'VCC=2');
});

test('manual, preset and host board switches clear declarations and pending scan/SMT', async () => {
  const {state, panel, field, scan, calls, view} = await openPanel();
  state.boards = [{path:'other.epcb2'}, {path:'cases/case5_physics_creepage/extracted.json'}];
  await panel.loadBoards();
  for (const switchBoard of [
    () => { field('geoPath').value = 'manual.json'; panel.detachPreset(); },
    () => { field('boardPreset').value = '0'; panel.applyPreset(); },
    () => state.receive({data:{type:'dfm-guard:set-board',path:'host.epcb2'}}),
  ]) {
    state.pending = [];
    field('netCurrents').value = 'VBAT=3';
    field('netVoltages').value = 'HV=48';
    field('tempRise').value = '40';
    field('surfaceClass').value = 'B3';
    const s = scan(), m = panel.runSmtAudit();
    switchBoard();
    state.pending[0].resolve(finding);
    state.pending[1].reject(new Error('late'));
    await Promise.all([s,m]);
    assert.match(view(), /重新扫描/);
    assert.match(field('pane-smt').innerHTML, /重新执行/);
    state.pending = null;
    await scan();
    const body = calls.at(-1).body;
    assert.deepEqual([body.net_currents,body.net_voltages,body.current_temp_rise_c,body.voltage_surface_class],
                     [{},{},20,'B4']);
  }
  field('boardPreset').value = '1';
  panel.applyPreset();
  assert.equal(field('surfaceClass').value, 'B2');
  assert.match(field('netVoltages').value, /HV_48V/);
});

// Exercise both implementations without bundling or loading the extension.
const hostSource = readFileSync(new URL('../src/index.ts', import.meta.url), 'utf8');
const hostScript = new Script(stripTypeScriptTypes(hostSource, {mode:'transform'})
  .replace(/^export (?=(?:async )?function )/gm, '') + '\nglobalThis.drain = () => focusQueue;');

function openHost(eda) {
  const listeners = [];
  const host = {eda, addEventListener(type, fn) { if (type === 'message') listeners.push(fn); }};
  hostScript.runInNewContext(host);
  return {host, listeners};
}

async function focusEntry(entry, eda) {
  if (entry === 'host') {
    const {host} = openHost(eda);
    return (ids, x = 300) => host.focusCoordinate(1, 2, 4, ids, [x,400]);
  }
  const {panel} = await openPanel();
  Object.assign(panel.window.eda, eda);
  return (ids, x = 300) => panel.focusOnCanvas(1, 2, ids, [x,400]);
}

for (const entry of ['iframe','host']) {
  test(entry + ' only zooms to the exact read-back set, including legacy clear semantics', async () => {
    const ids = ['e10','119fa4d33c18849ce3'];
    const calls = [], notices = [], control = {};
    const focus = await focusEntry(entry, {
      sys_Message:{showToastMessage:m => notices.push(m)},
      pcb_SelectControl:control,
      dmt_EditorControl:{
        zoomToSelectedPrimitives() { calls.push('selected'); },
        zoomToRegion(left) { calls.push(left); },
      },
    });
    const throws = () => { throw new Error('unsupported'); };
    for (const [clear, read, expected] of [
      [undefined, () => ids, [180]],
      [throws, () => ids, [180]],
      [() => false, () => ids, [180]],
      [() => undefined, () => ['old'], [180]],
      [() => true, undefined, [180]],
      [() => true, throws, ['select',180]],
      [() => true, () => undefined, ['select',180]],
      [() => true, () => [...ids, 'old'], ['select',180]],
      [() => true, () => ['e10','e10'], ['select',180]],
      [() => true, () => [...ids].reverse(), ['select','selected']],
      [() => undefined, () => calls.length ? ids : [], ['select','selected']],
    ]) {
      calls.length = notices.length = 0;
      control.clearSelected = clear;
      control.doSelectPrimitives = selected => {
        calls.push(Array.from(selected).join() === ids.join() ? 'select' : 'wrong');
      };
      control.getAllSelectedPrimitives_PrimitiveId = read;
      await focus(['e10','119fa4d33c18849ce3','e10']);
      assert.deepEqual(calls, expected);
      assert.equal(notices.length, 1);
      assert.match(notices[0], expected.includes('selected') ? /宿主确认选中/ : /未确认|不符/);
    }
  });

  test(entry + ' serializes issued zoom, skips superseded targets and suppresses stale toast', async () => {
    const started = Promise.withResolvers(), finish = Promise.withResolvers();
    const calls = [], notices = [];
    const focus = await focusEntry(entry, {
      sys_Message:{showToastMessage:m => notices.push(m)},
      dmt_EditorControl:{
        zoomTo(x) {
          calls.push(x);
          if (x === 100) { started.resolve(); return finish.promise; }
          return false;
        },
        zoomToRegion(left) { calls.push(left); },
      },
    });
    const first = focus([], 100);
    await started.promise;
    const middle = focus([], 200);
    const last = focus([], 300);
    assert.deepEqual(calls, [100]);
    // A stale probe would trigger a second zoom or a stale region fallback.
    finish.resolve({left:90,right:110,top:410,bottom:390});
    await Promise.all([first, middle, last]);
    assert.deepEqual(calls, [100,300,180]);
    assert.equal(notices.length, 1);
    assert.match(notices[0], /300\.0/);
  });
}

test('switching boards during direct selection prevents all follow-up actions and messages', async () => {
  const {panel, messages} = await openPanel();
  const started = Promise.withResolvers(), finish = Promise.withResolvers();
  const calls = [];
  panel.window.eda.pcb_SelectControl = {
    clearSelected() { started.resolve(); return finish.promise; },
    doSelectPrimitives() { calls.push('select'); },
    getAllSelectedPrimitives_PrimitiveId:() => ['e10'],
  };
  panel.window.eda.dmt_EditorControl = {zoomToRegion() { calls.push('region'); }};
  const pending = panel.focusOnCanvas(1,2,['e10'],[300,400]);
  await started.promise;
  panel.detachPreset();
  finish.resolve(true);
  await pending;
  assert.deepEqual([calls,messages], [[],[]]);
});

test('forwarded focus is cancelled on a board switch, even if activation is repeated', async () => {
  const {panel} = await openPanel({native:false});
  const started = Promise.withResolvers(), finish = Promise.withResolvers(), calls = [];
  const {host,listeners} = openHost({
    pcb_SelectControl:{
      clearSelected:() => true, doSelectPrimitives:() => true,
      getAllSelectedPrimitives_PrimitiveId() { started.resolve(); return finish.promise; },
    },
    sys_Message:{showToastMessage:() => calls.push('toast')},
    dmt_EditorControl:{
      zoomToSelectedPrimitives() { calls.push('selected'); },
      zoomToRegion() { calls.push('region'); },
    },
  });
  host.activate();
  host.activate();
  assert.equal(listeners.length, 1);
  panel.window.parent.postMessage = data => listeners[0]({data, source:panel.window});
  await panel.focusOnCanvas(1,2,['e10'],[300,400]);
  await started.promise;
  panel.detachPreset();
  finish.resolve(['e10']);
  await host.drain();
  assert.deepEqual(calls, []);
  await panel.focusOnCanvas(1,2,[],[800,400]);
  await host.drain();
  assert.deepEqual(calls, ['region','toast']);
});

test('missing location is not the origin, while real zero and raw mil remain usable', async () => {
  const {state, panel, scan, view} = await openPanel();
  const actions = [], hints = [];
  panel.window.eda.sys_Message = {showToastMessage:msg => hints.push(msg)};
  panel.window.eda.dmt_EditorControl = {zoomToRegion:left => actions.push(left)};
  for (const [location, raw] of [[null, null], [{x:0, y:0}, null], [null, [300,400]]]) {
    state.result = {...finding, violations:[{...finding.violations[0], location, raw_location_mil:raw}]};
    await scan();
    if (!location) assert.match(view(), /坐标: 未提供/);
    await panel.focusViolationByIndex(0);
  }
  assert.match(hints[0], /无法按坐标定位/);
  assert.deepEqual(actions, [-120,180]);
});

// Health and board-list RPCs use independent deferred responses, not timer delays.
const healthReply = version => ({ok:true, service:'dfm-guard', version, rules_count:15});
const boardsReply = name => ({ok:true, boards:[{label:name, path:name+'.epcb2'}]});
const transport = data => ({ok:true, status:200, json:async()=>data});
const deferredTransport = reply => ({ok:true, status:200, json:()=>reply.promise});

for (const native of [true, false]) {
  const channel = native ? 'host' : 'fetch';
  test(channel+' older failure cannot disconnect a newer request in a different pane', async () => {
    for (const newest of [smt, {ok:false, error:'invalid profile'}]) {
      const {state, panel, field} = await openPanel({native});
      state.boardsReply = () => transport(boardsReply('current'));
      await panel.loadBoards();
      state.pending = [];
      const older = panel.runScan(), newer = panel.runSmtAudit();
      state.pending[1].resolve(newest);
      await newer;
      const shown = field('pane-smt').innerHTML;
      state.pending[0].reject(new Error('late scan error'));
      await older;
      assert.match(field('status').innerHTML, /在线/);
      assert.match(field('boardPreset').innerHTML, /current/);
      assert.equal(field('pane-smt').innerHTML, shown);
      assert.doesNotMatch(field('pane-scan').innerHTML, /正在/);
    }
  });

  test(channel+' disconnect invalidates outstanding board discovery and earlier scans', async () => {
    const {state, panel, field, calls, messages} = await openPanel({native});
    const boards = Promise.withResolvers(), started = Promise.withResolvers();
    state.boardsReply = () => { started.resolve(); return deferredTransport(boards); };
    const checking = panel.checkHealth();
    await started.promise;
    state.pending = [];
    const oldScan = panel.runScan(), failed = panel.runMultiPanel();
    state.pending[1].reject(new Error('bridge down'));
    await failed;
    assert.match(field('status').innerHTML, /未连接/);
    boards.resolve(boardsReply('stale'));
    state.pending[0].resolve(finding);
    await oldScan;
    assert.equal(await checking, false);
    assert.match(field('boardPreset').innerHTML, /重连/);
    assert.doesNotMatch(field('pane-scan').innerHTML, /正在|扫描完成|focusViolation/);
    await panel.focusViolationByIndex(0);
    assert.deepEqual(messages, []);
    assert.match(field('multi-result').innerHTML, /dfm-guard serve/);
    state.boardsReply = () => transport(boardsReply('new'));
    const count = calls.length;
    assert.equal(await panel.checkHealth(), true);
    assert.deepEqual(calls.slice(count).map(c=>c.method), ['GET','GET']);
    assert.match(field('status').innerHTML, /在线/);
    assert.match(field('boardPreset').innerHTML, /new/);
    assert.doesNotMatch(field('multi-result').innerHTML, /无法连接|正在/);
  });

  test(channel+' stale POST cannot change an outstanding reconnect or a newer failed probe', async () => {
    const {state, panel, field, calls} = await openPanel({native});
    state.pending = [];
    const scan = panel.runScan(), smtRequest = panel.runSmtAudit();
    const health = Promise.withResolvers();
    state.healthReply = () => deferredTransport(health);
    const reconnect = panel.checkHealth();
    state.pending[0].reject(new Error('obsolete'));
    await scan;
    assert.match(field('status').innerHTML, /正在检查/);
    assert.doesNotMatch(field('pane-scan').innerHTML, /无法连接|正在/);
    health.reject(new Error('still down'));
    assert.equal(await reconnect, false);
    state.pending[1].resolve(smt);
    await smtRequest;
    assert.match(field('status').innerHTML, /未连接/);
    assert.match(field('boardPreset').innerHTML, /重连/);
    assert.doesNotMatch(field('pane-smt').innerHTML, /准备度|正在/);
    assert.equal(calls.length, 5);
  });

  test(channel+' board discovery distinguishes a service error from a lost connection', async () => {
    const {state, panel, field} = await openPanel({native});
    for (const data of [{ok:false,error:'no directory'}, {ok:true,boards:[null]}]) {
      state.boardsReply = () => transport(data);
      await panel.loadBoards();
      assert.match(field('status').innerHTML, /在线/);
      assert.match(field('boardPreset').innerHTML, /手动/);
    }
    state.boardsReply = () => { throw new Error('offline'); };
    assert.equal(await panel.checkHealth(), false);
    assert.match(field('status').innerHTML, /未连接/);
    assert.match(field('boardPreset').innerHTML, /重连/);
  });

  test(channel+' a newer manual request supersedes a pending health reply in either direction', async () => {
    for (const action of ['loadBoards', 'runScan']) {
      for (const late of ['resolve', 'reject']) {
        const {state, panel, field, calls} = await openPanel({native});
        const old = Promise.withResolvers();
        state.healthReply = () => deferredTransport(old);
        const checking = panel.checkHealth();
        state.boardsReply = () => transport(boardsReply('current'));
        await panel[action]();
        const status = field('status').innerHTML, choices = field('boardPreset').innerHTML;
        const count = calls.length;
        old[late](late === 'resolve' ? healthReply('old') : new Error('old'));
        assert.equal(await checking, false);
        assert.doesNotMatch(status, /正在检查|未连接/);
        assert.equal(field('status').innerHTML, status);
        assert.equal(field('boardPreset').innerHTML, choices);
        assert.equal(calls.length, count);
        if (action === 'loadBoards') assert.match(choices, /current/);
        else assert.match(field('pane-scan').innerHTML, /0 项违例/);
      }
    }
  });

  test(channel+' newer disconnect beats a delayed healthy probe without fetching boards', async () => {
    const {state, panel, field, calls} = await openPanel({native});
    const health = Promise.withResolvers();
    state.healthReply = () => deferredTransport(health);
    const checking = panel.checkHealth();
    state.offline = true;
    await panel.runPanelize();
    state.offline = false;
    health.resolve(healthReply('old'));
    assert.equal(await checking, false);
    assert.equal(calls.length, 4);
    assert.match(field('status').innerHTML, /未连接/);
    assert.match(field('boardPreset').innerHTML, /重连/);
  });

  test(channel+' an explicit health error displays its reason without a transport warning', async () => {
    const {state, panel, field, calls} = await openPanel({native});
    state.healthReply = () => ({ok:false, status:400, json:async()=>({ok:false,error:'unsupported client'})});
    const count = calls.length;
    assert.equal(await panel.checkHealth(), false);
    assert.equal(calls.length, count + 1);
    assert.match(field('status').innerHTML, /unsupported client/);
    assert.doesNotMatch(field('status').innerHTML, /未连接|dfm-guard serve/);
    assert.match(field('boardPreset').innerHTML, /重连/);
  });

  test(channel+' all four disconnected panes retain guidance until a manual reconnect', async () => {
    const {state, panel, field, calls} = await openPanel({native});
    const panes = ['pane-scan', 'pane-panel', 'multi-result', 'pane-smt'];
    field('profile').value = 'jlc_4layer';
    field('qty').value = '71';
    state.offline = true;
    for (const action of ['runScan', 'runPanelize', 'runMultiPanel', 'runSmtAudit']) await panel[action]();
    for (const id of panes) assert.match(field(id).innerHTML, /dfm-guard serve.*权限/);
    state.offline = false;
    const count = calls.length;
    assert.equal(await panel.checkHealth(), true);
    assert.deepEqual(calls.slice(count).map(c=>[c.method, new URL(c.url).pathname]),
                     [['GET','/api/health'], ['GET','/api/boards']]);
    for (const id of panes) assert.match(field(id).innerHTML, /手动/);
    assert.equal(field('geoPath').value, 'synthetic.json');
    assert.equal(field('profile').value, 'jlc_4layer');
    assert.equal(field('qty').value, '71');
    await panel.runScan();
    assert.equal(calls.length, count + 3);
    assert.match(field('pane-scan').innerHTML, /0 项违例/);
  });

  test(channel+' failed or malformed retries cannot claim recovery; a valid board list can', async () => {
    const {state, panel, field, calls} = await openPanel({native, offline:true});
    state.offline = false;
    for (const reply of [{ok:false,error:'bad path'}, {ok:true,summary:clean.summary}]) {
      state.reply = () => transport(reply);
      await panel.runScan();
      assert.match(field('pane-scan').innerHTML, /扫描失败/);
      assert.match(field('status').innerHTML, /未连接/);
    }
    state.boardsReply = () => transport(boardsReply('recovered'));
    await panel.loadBoards();
    assert.match(field('status').innerHTML, /轻桥已响应/);
    assert.match(field('boardPreset').innerHTML, /recovered/);
    assert.match(field('pane-scan').innerHTML, /扫描失败/);
    assert.deepEqual(calls.map(c => c.method), ['GET','POST','POST','GET']);
    field('boardPreset').value = '0';
    panel.applyPreset();
    assert.equal(field('geoPath').value, 'recovered.epcb2');
  });

  test(channel+' direct recovery leaves other pending requests and input invalidations intact', async () => {
    const {state, panel, field} = await openPanel({native, offline:true});
    field('qty').value = '30';
    await panel.runPanelize();
    field('qty').value = '31';
    field('qty').oninput();
    const notice = field('pane-panel').innerHTML;
    state.offline = false;
    state.pending = [];
    const scan = panel.runScan(), audit = panel.runSmtAudit();
    state.pending[1].resolve(smt);
    await audit;
    assert.match(field('status').innerHTML, /轻桥已响应/);
    assert.match(field('pane-scan').innerHTML, /正在/);
    assert.match(notice, /重新计算/);
    assert.equal(field('pane-panel').innerHTML, notice);
    state.pending[0].resolve(finding);
    await scan;
    assert.match(field('pane-scan').innerHTML, /trace_width/);
    assert.match(field('pane-smt').innerHTML, /93/);
  });

  for (const outcome of ['quantity change', 'business rejection', 'new disconnect']) {
    test(channel+' late scan after panel '+outcome, async () => {
      const {state, field, calls, panel, view} = await openPanel({native});
      field('qty').value = '30';
      field('netCurrents').value = 'VBAT=2.0';
      state.offline = true;
      await panel.runSmtAudit();
      assert.match(field('status').innerHTML, /dot err/);
      state.offline = false;
      state.pending = [];
      const start = calls.length;
      const scan = panel.runScan(), grid = panel.runPanelize();
      const [a, b] = state.pending;
      if (outcome === 'quantity change') {
        field('qty').value = '31';
        field('qty').oninput();
        b.resolve({...boardPlan, qty:30});
      } else if (outcome === 'business rejection') {
        b.resolve({ok:false, error:'invalid dimensions'});
      } else {
        b.reject(new Error('bridge lost again'));
      }
      await grid;
      const notice = field('pane-panel').innerHTML;
      assert.match(notice, outcome === 'quantity change' ? /重新计算/ :
        outcome === 'business rejection' ? /求解失败.*invalid dimensions/ : /无法连接/);
      assert.match(field('status').innerHTML, /dot err/);
      a.resolve(finding);
      await scan;
      assert.equal(field('pane-panel').innerHTML, notice);
      if (outcome === 'new disconnect') {
        assert.match(field('status').innerHTML, /dot err.*未连接/);
        assert.match(view(), /无法连接/);
        assert.doesNotMatch(view(), /trace_width/);
      } else {
        assert.match(view(), /trace_width/);
        assert.match(field('status').innerHTML, /轻桥已响应/);
        assert.doesNotMatch(field('status').innerHTML, /dot err|未连接|在线 v/);
        assert.match(field('pane-smt').innerHTML, /手动/);
      }
      assert.equal(await panel.checkHealth(), true);
      assert.deepEqual(calls.slice(start).map(c => [c.channel, c.method, c.url.split('/').pop()]), [
        [channel,'POST','scan'], [channel,'POST','panelize'],
        [channel,'GET','health'], [channel,'GET','boards'],
      ]);
      assert.equal(field('geoPath').value, 'synthetic.json');
      assert.equal(field('profile').value, 'jlc_default');
      assert.equal(field('netCurrents').value, 'VBAT=2.0');
      assert.equal(field('qty').value, outcome === 'quantity change' ? '31' : '30');
      if (outcome !== 'new disconnect') assert.equal(field('pane-panel').innerHTML, notice);
    });
  }

  test(channel+' cancelled quantity request cannot disconnect or replace an invalidation notice', async () => {
    const {state, panel, field} = await openPanel({native});
    state.pending = [];
    field('qty').value = '30';
    const grid = panel.runPanelize();
    field('qty').value = '31';
    field('qty').oninput();
    const notice = field('pane-panel').innerHTML;
    state.pending[0].reject(new Error('old quantity'));
    await grid;
    assert.match(field('status').innerHTML, /在线/);
    await panel.checkHealth();
    assert.match(notice, /重新计算/);
    assert.equal(field('pane-panel').innerHTML, notice);
  });

  test(channel+' reconnect ordering: only newest health result wins', async () => {
    for (const outcome of ['old-reject','old-success-late','old-error']) {
      const {state, field, panel, calls} = await openPanel({native});
      const older = Promise.withResolvers();
      state.healthReply = () => deferredTransport(older);
      const first = panel.checkHealth();
      const latestOffline = outcome === 'old-success-late';
      state.healthReply = () => {
        if (latestOffline) throw new Error('latest offline');
        return transport(healthReply('0.7.3-new'));
      };
      state.boardsReply = () => transport(boardsReply('new-board'));
      assert.equal(await panel.checkHealth(), !latestOffline);
      const status = field('status').innerHTML, listing = field('boardPreset').innerHTML;
      const boardCalls = calls.filter(c=>c.url.endsWith('/api/boards')).length;
      assert.match(status, latestOffline ? /未连接/ : /在线 v0\.7\.3-new/);
      if (outcome === 'old-reject') older.reject(new Error('obsolete'));
      else older.resolve(outcome === 'old-success-late' ? healthReply('0.7.3-old') : {ok:false,error:'obsolete'});
      await first;
      assert.equal(field('status').innerHTML, status);
      assert.equal(field('boardPreset').innerHTML, listing);
      assert.equal(calls.filter(c=>c.url.endsWith('/api/boards')).length, boardCalls);
    }
  });

  test(channel+' board list ordering: obsolete success and rejection cannot repopulate the list', async () => {
    for (const outcome of ['old-success','old-reject','new-offline']) {
      const {state, field, panel} = await openPanel({native});
      const older = Promise.withResolvers(), started = Promise.withResolvers();
      state.boardsReply = () => { started.resolve(); return deferredTransport(older); };
      const first = panel.checkHealth();
      await started.promise;
      if (outcome === 'new-offline') state.healthReply = () => { throw new Error('latest offline'); };
      state.boardsReply = () => transport(boardsReply('new-board'));
      await panel.checkHealth();
      const status = field('status').innerHTML, listing = field('boardPreset').innerHTML;
      if (outcome === 'old-reject') older.reject(new Error('obsolete'));
      else older.resolve(boardsReply('obsolete-board'));
      await first;
      assert.equal(field('status').innerHTML, status);
      assert.equal(field('boardPreset').innerHTML, listing);
      field('boardPreset').value = '0';
      panel.applyPreset();
      assert.equal(field('geoPath').value, outcome === 'new-offline' ? 'synthetic.json' : 'new-board.epcb2');
    }
  });

  test(channel+' overlapping board refresh: newest list and empty failure cache win', async () => {
    for (const latestFailure of [false,true]) {
      const {state, field, panel} = await openPanel({native});
      const old = Promise.withResolvers();
      state.boardsReply = () => deferredTransport(old);
      const first = panel.loadBoards();
      state.boardsReply = () => latestFailure ? transport({ok:false,error:'latest failed'}) : transport(boardsReply('new-board'));
      await panel.loadBoards();
      const listing = field('boardPreset').innerHTML;
      old.resolve(boardsReply('old-board'));
      await first;
      assert.equal(field('boardPreset').innerHTML, listing);
      field('boardPreset').value = '0';
      panel.applyPreset();
      assert.equal(field('geoPath').value, latestFailure ? 'synthetic.json' : 'new-board.epcb2');
    }
  });
}
