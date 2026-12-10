// edge 提取器 v2：用正确的 API 方法名
// 焊盘外形: getState_Pad()  -> TPCB_PrimitivePadShape
// 孔:       getState_Hole() -> TPCB_PrimitivePadHole
const args = (typeof __CLI__ !== 'undefined' && __CLI__.args) || {};
const target = args.docUuid;

const safe = (fn, fb = null) => { try { const v = fn(); return v === undefined ? fb : v; } catch (e) { return fb; } };

if (target) {
  const r = await eda.dmt_EditorControl.openDocument(target);
  await eda.dmt_EditorControl.waitForDocumentReady(r);
}

const pads = (await eda.pcb_PrimitivePad.getAll()) || [];
const vias = (await eda.pcb_PrimitiveVia.getAll()) || [];
const lines = (await eda.pcb_PrimitiveLine.getAll()) || [];

const outPads = pads.map((p) => ({
  id: safe(() => p.getState_PrimitiveId()),
  net: safe(() => p.getState_Net()),
  x: safe(() => p.getState_X()),
  y: safe(() => p.getState_Y()),
  layer: safe(() => p.getState_Layer()),
  padType: safe(() => p.getState_PadType()),
  rotation: safe(() => p.getState_Rotation()),
  // 关键：焊盘外形对象
  padShape: safe(() => p.getState_Pad()),
  // 孔对象
  hole: safe(() => p.getState_Hole()),
  metallization: safe(() => p.getState_Metallization()),
  maskExpansion: safe(() => p.getState_SolderMaskAndPasteMaskExpansion()),
  padNumber: safe(() => p.getState_PadNumber()),
}));

// 取第一个非空 padShape 和 hole 看结构
const shapeSample =
  outPads.find((p) => p.padShape !== null && p.padShape !== undefined) || null;
const holeSample =
  outPads.find((p) => p.hole !== null && p.hole !== undefined) || null;

return {
  n: outPads.length,
  padShapeNotNull: outPads.filter((p) => p.padShape != null).length,
  holeNotNull: outPads.filter((p) => p.hole != null).length,
  shapeSample: shapeSample
    ? { padShape: shapeSample.padShape, padNumber: shapeSample.padNumber }
    : null,
  holeSample: holeSample ? { hole: holeSample.hole } : null,
  pads: outPads,
  vias: vias.map((v) => ({
    id: safe(() => v.getState_PrimitiveId()),
    net: safe(() => v.getState_Net()),
    x: safe(() => v.getState_X()),
    y: safe(() => v.getState_Y()),
    holeDiameter: safe(() => v.getState_HoleDiameter()),
    diameter: safe(() => v.getState_Diameter()),
  })),
  lines: lines.map((l) => ({
    id: safe(() => l.getState_PrimitiveId()),
    net: safe(() => l.getState_Net()),
    layer: safe(() => l.getState_Layer()),
    x1: safe(() => l.getState_StartX()),
    y1: safe(() => l.getState_StartY()),
    x2: safe(() => l.getState_EndX()),
    y2: safe(() => l.getState_EndY()),
    width: safe(() => l.getState_LineWidth()),
  })),
};
