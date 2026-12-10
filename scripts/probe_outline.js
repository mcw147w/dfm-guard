// 读真实板框：从板框图元或 PCB 文档属性取，而不是用对象包围盒猜
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
if (args.docUuid) {
  const r = await eda.dmt_EditorControl.openDocument(args.docUuid);
  await eda.dmt_EditorControl.waitForDocumentReady(r);
}

const out = { layers: null, outline: null, bbox: null, docMethods: [] };

function safe(fn) { try { const v = fn(); return v === undefined ? null : v; } catch (e) { return null; } }

// 1) 板框图元（通常在 Board Outline 层）
try {
  // PCB_Primitive 可能有 getBoardOutline 之类
  const pr = eda.pcb_Primitive;
  out.docMethods = Object.getOwnPropertyNames(Object.getPrototypeOf(pr))
    .filter((m) => /outline|board|bbox/i.test(m));
} catch (e) {}

// 2) 直接问 PCB_Document
try {
  const doc = eda.pcb_Document;
  const names = Object.getOwnPropertyNames(Object.getPrototypeOf(doc));
  out.docMethods = names.filter((m) => !m.startsWith('_'))
    .filter((m) => /outline|board|bbox|size|region|size/i.test(m));
} catch (e) {}

// 3) 取 Board 层信息
try {
  const layers = await eda.pcb_Layer.getLayers();
  out.layers = (layers || []).map((l) => ({
    id: safe(() => l.getId ? l.getId() : l.id),
    name: safe(() => l.getName ? l.getName() : l.name),
    type: safe(() => l.getType ? l.getType() : l.type),
  })).filter((l) => /outline|board|框/i.test(String(l.name) + String(l.type)));
} catch (e) {
  out.layers = { err: String(e) };
}

// 4) 用 zoomToBoardOutline 后读视口？不现实。改用 getPrimitivesInRegion 全板查询
try {
  const all = await eda.pcb_Primitive.getAll();
  out.totalPrimitives = Array.isArray(all) ? all.length : null;
} catch (e) {}

return out;
