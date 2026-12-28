'use strict';
const $=id=>document.getElementById(id);
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const names=['投板预检','三例对照','阴阳拼板','工艺复核','工程副本','验证记录','报价对照'];
const cases=['间距与环宽','钢网与丝印','基线对照'];
const titles={clearance_pad_pad:'焊盘间距',via_annular_ring:'过孔环宽',trace_width:'线宽',silk_on_pad:'丝印压焊盘',paste_aperture:'钢网开窗比'};
const state={stage:0,tools:[],scan:null,pick:-1,fix:[],plan:null,review:null,qty:30,copper:.39,edge:5,limit:100,writes:{},photo:'canvas',final:false,busy:false};
let data;
const inputValue=n=>Number.isFinite(n)?String(n):'';
const validQuantity=()=>Number.isInteger(state.qty)&&state.qty>=1&&state.qty<=99999;
const validMargins=()=>[state.copper,state.edge].every(n=>Number.isFinite(n)&&n>=0&&n<=100);
const actualResults=()=>!!(state.scan||state.fix.some(Boolean)||state.plan||state.review||Object.keys(state.writes).length);
function syncSave(){ $('save').disabled=state.busy||!actualResults() }
function saveResults(){
 if(!actualResults()||state.busy)return;
 // Only allow public per-case figures. Never copy CLI paths, stderr, environment or archived scores.
 const fixes=data.cases.map((name,i)=>{
  const run=state.fix[i]?.data;
  if(!run)return null;
  return {name,before:run.summary.before,after:run.summary.after,applied:run.summary.applied,
          regressions:run.summary.regressions,remaining:run.summary.remaining};
 }).filter(Boolean);
 const g=state.plan?.data,r=state.review;
 const result={
  kind:'dfm-guard-public-workbench',engine:data.engine,source_commit:data.revision||null,exported_at:new Date().toISOString(),
  scope:'公开样例本次运行结果，不含历史模型、价格记录或制造终审。null 表示尚未执行或已失效。',
  input_sha256:data.hashes,scan_01:state.scan,fixes,
  plan:g?{quantity:g.quantity,width_mm:g.panel_w,height_mm:g.panel_h,axis:g.symmetry_axis}:null,
  strict:r?{quantity:r.data.quantity,guide:r.data.dfm_check.guide,blocked:r.blocked,zip_written:r.zip}:null,
  generated:Object.values(state.writes).map(v=>({name:v.name,pcb_sha256:v.output,
   matched:v.matched,only_panelize:v.safe,format_ok:v.data.generated_validation.ok}))
 };
 const a=document.createElement('a');
 a.href=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
 a.download='DFM-Guard-'+result.exported_at.replace(/[:.]/g,'-')+'.json';
 document.body.appendChild(a);a.click();a.remove();
 setTimeout(()=>URL.revokeObjectURL(a.href),30000);
 log('已请求保存本次结果，请查看浏览器下载列表。');
}
function scale(){
 if(matchMedia('(max-width: 1399px), (max-height: 720px)').matches){
  $('screen').removeAttribute('style');return;
 }
 const k=Math.min(innerWidth/1920,innerHeight/1080);
 Object.assign($('screen').style,{transform:'scale('+k+')',top:(innerHeight-1080*k)/2+'px',left:(innerWidth-1920*k)/2+'px'});
}
addEventListener('resize',scale);scale();
const b=(id,label,kind='',disabled=false)=>'<button id="'+id+'" class="'+kind+'" '+(disabled?'disabled':'')+'>'+label+'</button>';
function pill(t,cls=''){return '<span class="pill '+cls+'">'+t+'</span>'}
function metric(rows){return '<div class="metric">'+rows.map(([s,n,cls])=>'<div><span>'+s+'</span><strong class="'+(cls||'')+'">'+esc(n)+'</strong></div>').join('')+'</div>'}
function line(key,val){return '<div class="summary-line"><span class="muted">'+key+'</span><strong>'+val+'</strong></div>'}
function head(label,title,buttons,kind=''){
 $('view').className=kind;$('kicker').textContent=label;$('title').textContent=title;$('actions').innerHTML=buttons;
}
function log(text,color='ok',duration=''){
 $('trace').textContent=text;$('trace').title=text;$('time').textContent=duration;$('indicator').className=color;
}
function paint(){
 $('nav').innerHTML=names.map((t,i)=>b('nav'+i,'<b>0'+(i+1)+'</b>'+t,'navbutton '+(state.stage===i?'active':''))).join('');
 $('dot').className=state.tools.length?'on':'';$('hosttext').textContent=state.tools.length?'MCP 已列出 '+state.tools.length+' 个工具':'本机离线 · '+(data.revision?.slice(0,7)||data.engine);
 $('nav'+state.stage).setAttribute('aria-current','page');
 [scanner,compare,plan,review,render,scores,prices][state.stage]();
 syncSave();
}
const text=(x,y,t,fill='#b6ddd6',size=22,anchor='start',weight=500)=>'<text x="'+x+'" y="'+y+'" fill="'+fill+'" font-size="'+size+'" font-family="Microsoft YaHei, sans-serif" text-anchor="'+anchor+'" font-weight="'+weight+'">'+esc(t)+'</text>';
const ln=(x1,y1,x2,y2,c,w=2,dash='')=>'<line x1="'+x1+'" y1="'+y1+'" x2="'+x2+'" y2="'+y2+'" stroke="'+c+'" stroke-width="'+w+'" stroke-dasharray="'+dash+'"/>';
const rect=(x,y,w,h,f,s='none',r=0)=>'<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="'+r+'" fill="'+f+'" stroke="'+s+'" stroke-width="1.5"/>';
const svg=(inside,cls='board')=>'<svg class="'+cls+'" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 810 500">'+inside+'</svg>';
function drawing(){
 const g=data.geometry[0],s=14.1,w=s*g.board.width,h=s*g.board.height,x=68,y=21;
 const X=q=>x+s*q,Y=q=>y+h-s*q;
 let p='<defs><pattern id="dotgrid" width="18" height="18" patternUnits="userSpaceOnUse"><circle cx="4" cy="4" r="1.1" fill="#366961"/></pattern></defs>';
 p+=rect(x,y,w,h,'#164f48','#73bfaa',9)+rect(x,y,w,h,'url(#dotgrid)');
 for(const t of g.tracks){
  p+='<polyline points="'+t.pts.map(a=>[X(a[0]),Y(a[1])].join(',')).join(' ')+'" style="fill:none;stroke:'+(t.layer==='top'?'#6cedbd':'#83d9ff')+';stroke-width:'+t.width*s+';stroke-linecap:round;stroke-linejoin:round"/>';
 }
 for(const t of g.pads)p+=rect(X(t.x-t.w/2),Y(t.y+t.h/2),s*t.w,s*t.h,'#ffda83','none',.7);
 for(const t of g.silks)p+=rect(X(t.x-t.w/2),Y(t.y+t.h/2),s*t.w,s*t.h,'#e6f1dc');
 for(const t of g.vias)p+='<circle cx="'+X(t.x)+'" cy="'+Y(t.y)+'" r="'+s*t.pad/2+'" fill="#f8d384"/><circle cx="'+X(t.x)+'" cy="'+Y(t.y)+'" r="'+s*t.drill/2+'" fill="#0c2726"/>';
 p+=ln(x,y+h+21,x+w,y+h+21,'#76b3ad',1.5)+ln(x,y+h+13,x,y+h+30,'#76b3ad')+ln(x+w,y+h+13,x+w,y+h+30,'#76b3ad')+rect(x+w/2-46,y+h+7,96,35,'#0a2e32')+text(x+w/2,y+h+30,g.board.width+' mm','#c6ded8',23,'middle');
 p+='<g transform="translate(37,232) rotate(-90)">'+text(0,0,g.board.height+' mm','#c6ded8',23,'middle')+'</g>';
 p+=text(X(2),Y(26.6),'R1   /   LED A','#91c5b6',19)+text(X(25),Y(23.5),'J1','#bfdfd4',21);
 const points=state.scan?state.scan.issues:[];
 const focus=state.pick;
 if(!points.length||focus<0){
  let m=g.pads.slice(0,2), gap=Math.abs(m[0].y-m[1].y)-(m[0].h+m[1].h)/2;
  p+=ln(X(5)+14,Y(4.66),355,352,'#a3e8d7',2,'5 5')+ln(355,352,520,352,'#a3e8d7',2,'5 5');
  p+=rect(511,273,272,156,'#082c31','#699b96',13)+text(530,308,'R1  局部放大','#c0efdb',22);
  const z=64, top=320;
  p+=rect(531,top,m[0].w*z,m[0].h*z,'#ffcf73','none',3)+rect(531,top+(m[0].h+gap)*z,m[1].w*z,m[1].h*z,'#ffcf73','none',3);
  p+=ln(600,top+m[0].h*z+gap*z/2,630,top+m[0].h*z+gap*z/2,'#ff9177',3)+text(637,369,gap.toFixed(2)+' mm','#ffc8ad',26,'start',700);
 }
 if(points.length){
  const pos={clearance_pad_pad:[65,304],via_annular_ring:[92,140],trace_width:[331,147]};
  points.forEach((v,i)=>{
    const pt=v.focus_location??v.location;
    const xx=X(pt.x),yy=Y(pt.y),[u,z]=pos[v.rule],active=focus===i;
    const col=active?'#ffbe72':'#ff8f75';
    p+='<circle cx="'+xx+'" cy="'+yy+'" r="18" fill="none" stroke="'+col+'" stroke-width="3"/>'+ln(xx,yy-18,u+70,z+9,col,1.8);
    p+=rect(u,z-26,151,40,active?'#864222':'#702e27',col,8)+text(u+75,z+2,(i+1)+'  '+titles[v.rule],'#fff5dc',21,'middle',600);
  });
 }
 if(focus>=0&&points[focus]){
   const v=points[focus];p+=rect(385,296,376,125,'#0a3033','#a7dcce',13)+text(405,337,titles[v.rule]+'  ·  '+v.objects[0],'#b6ddd6',22)+text(405,388,v.measured.toFixed(3)+' < '+v.limit.toFixed(3)+' mm','#ffbc94',31,'start',700)
 }
 return svg(p);
}
function scanner(){
 const has=state.tools.length>0,r=state.scan;
 const after=state.fix[0]?.data;
 const buttons=(has?b('connect','重新连接','secondary'):b('connect','连接 MCP  →'))+(has?b('scan0','扫描样板 01',r?'secondary':''):'')+(r?b('fix0','内存修复并复扫  →'):'');
 head('01   /   '+(has?'dfm_scan   ·   jlc_default':'PCB   /   Preflight'),after?'复扫后，还剩几项风险？':r?r.fatal+' 处致命风险，具体在哪？':'这块板能直接投产吗？',buttons,'scan');
 const board='<div class="panel dark col tight"><div class="between"><h2>01　双层小板</h2>'+pill('40 × 30 mm')+'</div>'+drawing()+'<div class="boardnote between"><span>原板几何投影 · 两层合视</span><span class="mono">SHA-256　'+data.hashes[data.cases[0]].slice(0,12)+'</span></div></div>';
 let a='';
 if(!has){
  const g=data.geometry[0];a='<div><div class="between"><h2>投板前自检</h2>'+pill('第一方合成案例')+'</div><p class="intro" style="margin-top:23px">给画板工程师和 AI 助手，先检查焊盘、过孔和走线，再决定哪里需要改。</p></div><div class="fileline">cases/case1_clearance/extracted.json</div>'+metric([['焊盘',g.pads.length],['过孔',g.vias.length],['走线',g.tracks.length],['内置规则',data.rules,'green']])+'<div class="item"><div class="between"><b>输入</b><span>毫米制快照 · jlc_default</span></div><div class="between" style="margin-top:14px"><b>输出</b><span>分级、位置、阈值和修复建议</span></div></div><div class="hint">本地执行。复扫只改内存副本，源文件保持原样。</div>'
 }else if(!r){
  a='<div class="between"><h2>发现 '+state.tools.length+' 个工具</h2>'+pill('stdio · JSON-RPC')+'</div><div class="tools">'+state.tools.map(t=>'<div class="'+(t==='dfm_scan'?'active':'')+'">'+esc(t)+'</div>').join('')+'</div><p class="hint">本次选择 dfm_scan，先只读扫描，再核对修复效果。</p>'
 }else if(!after){
  a='<div class="between"><h2>原板扫描</h2>'+pill('需修改','negative')+'</div>'+metric([['总计',r.total],['致命',r.fatal,'red'],['加价',r.cost],['拖延',r.delay]])+r.issues.map((v,i)=>b('issue'+i,'<span class="between"><span>'+(i+1)+'　'+titles[v.rule]+'</span><span class="mono red">'+v.measured.toFixed(3)+' &lt; '+v.limit.toFixed(3)+' mm</span></span><span class="subnote">'+esc(v.fix_hint)+'</span>','issue '+(i===state.pick?'picked':''))).join('')+'<div class="small">点击任一项定位到原始坐标。红字为实测值和工艺下限。</div>'
 }else{
  const s=after.summary;
  a='<div class="between"><h2>内存预演结果</h2>'+pill('原始快照未改写')+'</div>'+metric([['修前致命',s.before.fatal,'red'],['已应用',s.applied],['修后致命',s.after.fatal,'green'],['新增回归',s.regressions]])+
  '<div>'+after.applied_fixes.map(x=>{
    const p=x.params;
    const desc=x.action==='move_pad'?'移动 Y '+p.dy.toFixed(2)+' mm':x.action==='widen_trace'?'线宽 '+p.old_width+' → '+p.new_width.toFixed(2)+' mm':'外径 '+p.old_pad+' → '+p.new_pad.toFixed(2)+' mm';
    return line(esc(x.target),desc)
  }).join('')+'</div><div class="callout">本轮复扫剩余 '+s.remaining+' 项，检测到 '+s.broken_nets.length+' 条断裂网络。<br>这些结果只覆盖当前规则和输入。</div>'+b('goto1','比较另外两块板  →')
 }
 $('view').innerHTML=board+'<div class="panel col">'+a+'</div>';
}
function compare(){
 head('02   /   CLI   ·   scan --apply','哪块板还需要人工处理？',b('fix0','复扫 01','secondary')+b('fix1','复扫 02','secondary')+b('fix2','复扫 03'),'wide');
 const rows=data.cases.map((c,i)=>{
  const s=state.fix[i]?.data?.summary;
  let cols=s?[s.before.fatal,s.before.cost,s.before.delay,s.applied,s.after.total]:['—','—','—','—','—'];
  let flag=!s?pill('待运行','neutral'):s.after.total?pill('需复核','cost'):s.applied?pill('已消除'):pill('未检出');
  return '<tr><td><strong>0'+(i+1)+'　'+cases[i]+'</strong><br><small class="mono">'+esc(c)+'</small></td>'+cols.map((n,j)=>'<td class="number '+(s&&n?(j===0?'red':(j===1||j===4)?'amber':''):'')+'">'+n+'</td>').join('')+'<td>'+flag+'</td></tr>'
 }).join('');
 const remain=state.fix[1]?.data?.after?.violations?.[0];
 const detail=remain?'<div class="callout warn"><strong>02　'+titles[remain.rule]+'仍需复核</strong>　实测 '+remain.measured+'，建议上限 '+remain.limit.toFixed(2)+'。'+esc(remain.fix_hint)+'。</div>':'<div class="callout">每个结果都来自本次真实运行，尚未执行的案例显示空白。</div>';
 $('view').innerHTML='<div class="panel col"><div class="between"><h2>三块公开样板 · 同一套预设</h2>'+pill('内存副本 · 修复后复扫')+'</div><table><thead><tr><th>样板</th><th>修前致命</th><th>修前加价</th><th>修前拖延</th><th>执行动作</th><th>修后剩余</th><th>状态</th></tr></thead><tbody>'+rows+'</tbody></table>'+detail+'<p class="hint">“未检出”只适用于已执行的检查。缺少载流等输入时，相关物理约束仍需单独核实。</p></div>';
}
function grid(g){
 const S=Math.min(605/g.panel_w,443/g.panel_h),W=g.panel_w*S,H=g.panel_h*S,X=(810-W)/2,Y=(492-H)/2;
 let p=rect(X,Y,W,H,'#17494a','#7ebaa5',5);
 for(const q of g.slots){
  const x=X+q.x*S,y=Y+H-(q.y+q.h)*S,w=q.w*S,h=q.h*S,t=q.side==='TOP';
  p+=rect(x+2,y+2,w-4,h-4,t?'#134d43':'#153e59',t?'#6ee1b0':'#6bb9e4',3);
  const [a,b,tx,c,d,ty]=q.transform;
  const px=g.board_w*.13,py=g.board_h*.16;
  p+='<circle cx="'+(X+(a*px+b*py+tx)*S)+'" cy="'+(Y+H-(c*px+d*py+ty)*S)+'" r="5" fill="'+(t?'#83ebbb':'#81cfff')+'"/>';
  p+=text(x+w/2,y+h/2-3,'#'+q.index+(t?'  TOP':'  BOT'),t?'#a3f7cd':'#afe2ff',26,'middle',700)+text(x+w/2,y+h/2+28,'配对  #'+q.mate,t?'#7cceb0':'#9ecbea',19,'middle');
 }
 if(g.symmetry_axis==='vertical')p+=ln(405,Y-20,405,Y+H+20,'#edbb70',3,'8 6')+text(X+W+20,249,g.panel_h+' mm','#c4eae0',22);
 else p+=ln(X-15,246,X+W+15,246,'#edbb70',3,'8 6');
 p+=text(X-16,250,g.panel_w+' mm','#c4eae0',22,'end');
 return svg(p,'sheet')
}
function plan(){
 const g=state.plan?.data;
 head('03   /   Panelize   ·   100 × 100 mm','正反面如何成对排布？','<div class="inputs"><label for="qty">需求片数　</label><input type="number" required id="qty" min="1" max="99999" value="'+inputValue(state.qty)+'">'+b('solve','求解阴阳拼  →')+'</div>');
 const left='<div class="panel dark col tight"><div class="between"><h2>'+(g?'阴阳拼 · '+g.pairs+' 对':'01　使用原板尺寸')+'</h2>'+pill(g?(g.symmetry_axis==='vertical'?'沿竖轴翻面':'沿横轴翻面'):'矩形双层板')+'</div>'+(g?grid(g):drawing())+'<div class="boardnote between"><span>'+(g?'绿色 TOP　蓝色 BOTTOM　圆点示朝向':'只使用第一块板的外形做排布演示')+'</span><span class="mono">'+(g?g.panel_w+' × '+g.panel_h:'40 × 30')+' mm</span></div></div>';
 let right='';
 if(!g){
  right='<h2>拼板条件</h2><div>'+line('单板','40 × 30 mm')+line('整拼上限','100 × 100 mm')+line('工艺边','四周各 5 mm')+line('分板方式','直线 V 割 · 间距 0 mm')+'</div><div class="callout">逐位计算正反面、翻转轴与配对坐标。<br>数量变化后需要重新求解。</div><p class="hint">规划包包含机械外框与钻孔信息，完整生产层需在 EDA 中核对。</p>'
 }else{
  const q=g.quantity;
  right='<div class="between"><h2>整拼供料</h2>'+pill('要求 '+q.requested+' 片')+'</div>'+metric([['每张片数',g.total_units],['整拼张数',q.panels,'green'],['整拼总片数',q.delivered],['多出片数',q.surplus,q.surplus?'amber':'green']])+
  '<div>'+line('整拼尺寸',g.panel_w+' × '+g.panel_h+' mm')+line('工艺边 / 间隙',g.rail+' / '+g.spacing+' mm')+line('板面利用率',(g.utilization*100).toFixed(1)+'%')+'</div>'+
  '<div class="callout">按整张向上取整。'+q.panels+' 张 × '+g.total_units+' 片 = '+q.delivered+' 片。<br>未计损耗、起订量和价格档。</div>'+b('goto3','查看 18 项工艺复核  →')
 }
 $('view').innerHTML=left+'<div class="panel col">'+right+'</div>';
 $('qty').addEventListener('input',e=>{const n=e.target.valueAsNumber;
  if(Object.is(state.qty,n))return;
  state.qty=n;state.plan=null;state.review=null;syncSave();
  log(validQuantity()?'片数已改变，请重新求解。':'请输入 1 至 99999 的整数。','work');
  if(g){$('view').innerHTML='<div class="panel dark col"><h2>需求已改变</h2><div class="giant">旧排布已失效<br>请重新求解</div><p class="hint small">新结果生成前不会沿用旧数量。</p></div><div class="panel col"><h2>重新求解后更新</h2><div>'+line('整拼张数','—')+line('整拼总片数','—')+line('多出片数','—')+'</div><div class="callout">单板尺寸和工艺条件保持不变。</div></div>';}});
}
function review(){
 const r=state.review,g=r?.data||state.plan?.data,a=g?.dfm_check?.guide;
 const labels={pass:'符合',review:'待核',na:'不适用',advice:'建议',fail:'冲突'};
 head('04   /   Panel guide   ·   18 checks','资料不足时，能拦住导出吗？',b('precheck','读取原始方案','secondary')+b('strict','执行严格检查  →'),'checks');
 const rows=a?a.items.map(i=>'<button type="button" class="check '+i.status+'" id="detail-'+i.id+'" aria-haspopup="dialog"><b>'+i.id+'</b>'+esc(i.title)+'<em>'+labels[i.status]+'</em></button>').join(''):'';
 const counts=a?a.counts:{};
 const left='<div class="panel col tight"><div class="between"><h2>'+(r?'严格复核':'原始方案')+'</h2>'+(a?pill('符合 '+counts.pass+'　待核 '+counts.review+'　冲突 '+counts.fail+'　建议 '+counts.advice+'　不适用 '+counts.na,counts.fail?'negative':'neutral'):'')+'</div>'+(a?'<div class="guide">'+rows+'</div>':'<div class="callout">点击「读取原始方案」加载 18 项。填入模拟测量值后，请执行严格检查。</div>')+'<p class="small">点选条目查看依据。未提供的条件保留为待核。</p></div>';
 const fields='<div class="between"><h2>边界测试</h2>'+pill('模拟输入 · 波峰焊','cost')+'</div><div><label class="summary-line">P06　V 割中心线至铜 <span><input id="copper" type="number" min="0" max="100" step="0.01" value="'+inputValue(state.copper)+'"> mm</span></label><label class="summary-line">P15　元件至板边 <span><input id="edge" type="number" min="0" max="100" step="0.01" value="'+inputValue(state.edge)+'"> mm</span></label></div>';
 const out=r?'<div class="callout '+(r.exit===1?'fail':'')+'"><b>'+(r.exit===1?'阻止导出':'检查完成')+'</b>　退出码 '+r.exit+'<br>'+(r.zip?'已写出 strict.zip':'未写出 strict.zip')+'</div>':'<div class="callout">严格模式下，存在冲突、待核或建议时，工具会在导出前停止。</div>';
 $('view').innerHTML=left+'<div class="panel col">'+fields+'<div class="hint">P06　铜距应 ≥ 0.40 mm。<br>P15　波峰焊要求元件距板边 &gt; 5.00 mm，恰好等于 5 仍不满足。</div><div id="check-result">'+out+'</div><p class="small">这些条件只用于验证边界，未作为真板实测值。</p></div>';
 for(const key of ['copper','edge']){
  $(key).required=true;
  $(key).step='any';
  $(key).oninput=e=>{
   state[key]=e.target.valueAsNumber;
   state.review=null;syncSave();
   const ok=validMargins();
   $('check-result').innerHTML='<div class="callout warn">'+(ok?'参数已变化，请重新执行严格检查。':'两个距离都需要填写，范围 0–100 mm。')+'</div>';
   document.querySelector('#view>.panel').innerHTML='<h2>拼板工艺复核</h2><div class="callout warn">旧判定已清除，请按新条件复核。</div>';
   log(ok?'参数已变化，请重新检查。':'请填写 0–100 mm 的有效距离。','work');
  };
 }
}
function render(){
 const x=state.limit,key=x===100?'c100':'c130',rec=data.cam[key],v=state.writes[x],a=v?.data;
 const sw='<div class="switch">'+b('limit100','100 mm',x===100?'selected':'')+b('limit130','130 mm',x===130?'selected':'')+'</div>';
 head('05   /   DualLDO   ·   LCEDA Pro   4.1.140','在嘉立创 EDA 工程副本里验证翻面',sw+b('write','生成并校验副本  →','',!data.can_write),'render');
 const seen=state.photo==='preview',asset=key+'-'+state.photo+'.png';
 const left='<div class="panel photo '+(seen?'zoom':'')+'"><img alt="已存档的编辑器原图" src="'+asset+'"><div class="label">已存档 · 嘉立创 EDA '+(seen?'2D 预览':'编辑画布')+'　/　'+rec.columns+' 列 × '+rec.rows+' 行</div></div>';
 const sw2='<div class="switch">'+b('canvas','编辑画布',!seen?'selected':'')+b('preview','2D 预览',seen?'selected':'')+'</div>';
 const info='<div class="between"><h2>双层公开样板 C</h2>'+sw2+'</div><div class="small">SpecGuard-EDA · DualLDO · MIT 许可</div>';
 let middle='';
 if(!v)middle='<div>'+line('原板','37.084 × 28.448 mm')+line('整拼上限',x+' × '+x+' mm')+line('目标',rec.axis==='vertical'?'左右翻面':'上下翻面')+'</div><div class="callout">'+(data.can_write?'点击生成按钮，在新目录写入工程副本，再由官方 CLI 复核文件格式。':'当前仅查看存档。指定公开 C 板工程后可生成新副本。')+'</div><div class="small">已存档 PCB 摘要　<span class="mono">'+rec.pcb_sha256.slice(0,20)+'</span></div>';
 else {
  const f=a.generated_validation,verified=v.matched&&v.safe&&f.clean&&f.ok===true;
  middle='<div>'+line('本次生成',a.panel_w+' × '+a.panel_h+' mm　'+a.total_units+' 片')+line('翻面方式',a.symmetry_axis==='vertical'?'偶数列翻面 · 竖轴':'偶数行翻面 · 横轴')+line('格式校验',f.after.errors+' 错误　'+f.after.warnings+' 警告　'+f.after.info+' 信息')+line('工艺复核',a.dfm_check.guide.counts.pass+' 符合　'+a.dfm_check.guide.counts.review+' 待核　'+a.dfm_check.guide.counts.fail+' 冲突　'+a.dfm_check.guide.counts.advice+' 建议')+'</div>'+
  '<div class="callout '+(verified?'':'warn')+'"><b>'+(verified?'PCB 摘要与存档一致':'证据需复核')+'</b>　<span class="mono">'+v.output.slice(0,14)+'</span><br>'+(v.safe?'原板未改，仅更改副本的 PANELIZE 记录。':'请检查工程差异。')+'</div>'
 }
 $('view').innerHTML=left+'<div class="panel col">'+info+middle+'<div class="hint">格式与翻面已有证据。钢网光点、贴装干涉和实际报价仍需厂商复核。</div></div>';
}
function scores(){
 const d=data.scores,rows=d.local;
 const scored=list=>'<span class="mono '+(list.every(Boolean)?'green':'amber')+'">'+list.map(v=>v?'✓':'×').join('　')+'</span>　<b>'+list.filter(Boolean).length+'/3</b>';
 head('06   /   Evidence   ·   Public development',state.final?'怎样在自己的电脑上复现？':'模型接入工具后，回答都对了吗？',b('scores','实测记录',state.final?'secondary':'')+b('final','复现与边界',state.final?'':'secondary'),state.final?'':'wide');
 if(!state.final){
  $('view').innerHTML='<div class="panel col"><div class="between"><h2>四家模型 · 相同公开三题</h2>'+pill('历史回执复放 · '+esc(d.protocol.slice(0,12)),'neutral')+'</div><table><thead><tr><th>本地量化版本</th><th>无工具</th><th>指定工具</th><th>严格 stdio 核对</th></tr></thead><tbody>'+
   rows.map(o=>'<tr class="modelrow"><td><strong>'+esc(o.vendor)+'</strong>　<small class="mono">'+esc(o.model)+'</small></td><td>'+scored(o.without_tool)+'</td><td>'+scored(o.with_tool)+'</td><td>'+scored(o.stdio)+'</td></tr>').join('')+
   '</tbody></table><div class="callout"><b>TRAE CN 终端转录</b>　3 个案例，'+d.trae_terminal.reduce((s,r)=>s+r.fields,0)+' 个字段逐项吻合。单独列示，不计作原生 MCP。</div><p class="hint">每列依次为 Q1、Q2、Q3。配对组考核规则和复扫数字，stdio 组另核分级、实测值与建议。均为公开开发样例。</p></div>'
 }else{
  $('view').innerHTML='<div class="panel dark col"><div class="between"><h2>DFM Guard</h2>'+pill('源码分支 · '+data.engine)+'</div><div class="audience">克隆仓库后，在源码根目录执行以下命令。写回另需 C 板样例和官方校验器。</div><div class="darkcode">python -m pip install -e .\npython scripts/screen_demo/client.py</div><div class="mono" style="font-size:30px">github.com/mcw147w/dfm-guard</div><div class="topic">#嘉立创EDA AI生态热身赛</div></div><div class="panel col"><h2>这次验证了什么</h2><div>'+line('预检与复扫','三例 · 原板保留')+line('阴阳拼与条件变化','整拼数量 · 严格拦截')+line('公开 C 板','六拼与十二拼 · 编辑器原图')+'</div><div class="callout warn">制造前还需厂商 DFM、钢网和装配复核。<br>当前没有六拼正式报价或独立盲测成绩。</div><p class="hint">复现说明见 docs/PANEL-GUIDE.md<br>完整测试口径见 docs/MODEL-TRIALS.md</p></div>';
 }
}
function prices(){
 const p=data.prices;
 if(!p||p.tier!=='parameter_prequote_only'||p.currency!=='CNY'||p.test_mode!=='full')
  throw Error('当前没有可展示的全测参数预估');
 const money=n=>'¥'+(n/100).toFixed(2);
 const rows=[...p.C,...p.D];
 const active=state.priceIndex??(rows.length-1);
 const entry=rows[active], [a,d]=entry.alternatives;
 const label=r=>r.sets?'D · '+r.sets+' 套':'C · '+r.alternatives[0].requested_qty+' 片 · '+(r.comparison==='stamp'?'邮票孔':'V 割');
 const delta=a.known_subtotal_fen-d.known_subtotal_fen;
 const equal=entry.same_delivery_qty&&a.delivered_qty===d.delivered_qty;
 const judgement=!equal?'交付片数不同，不能直接比较':delta===0?'两种方案小计相同':
  '拼板小计'+(delta<0?'高 ':'低 ')+money(Math.abs(delta));
 head('07   /   2026-12-24   ·   历史参数预估','拼板一定更便宜吗？',
  '<label for="priceCase">选择场景</label><select id="priceCase">'+rows.map((r,i)=>
    '<option value="'+i+'" '+(active===i?'selected':'')+'>'+esc(label(r))+'</option>').join('')+'</select>','pricing');
 const bar=(name,o,color)=>{
  const w=100*o.known_subtotal_fen/Math.max(a.known_subtotal_fen,d.known_subtotal_fen);
  return '<div class="quote-bar"><div class="between"><span>'+name+'</span><strong>'+money(o.known_subtotal_fen)+'</strong></div><div class="rail"><div style="width:'+w+'%;background:'+color+'"></div></div><div class="small">交付 '+o.delivered_qty+' 片 · 每片约 '+money(o.per_delivered_piece_fen)+'</div></div>';
 };
 const explanation=entry.sets?'每套三款板，各一片。混拼小计含 40 元款数费。前两款板尺寸相同，分开报价时仍按两笔计算。':
  '每张六拼，按整张计。请注意起订档和多交数量，实际工艺及附加费仍需审单。';
 $('view').innerHTML='<div class="panel dark col"><div class="between"><h2>'+esc(label(entry))+'</h2>'+pill('同为全测')+'</div>'+
   bar(entry.sets?'分开下单合计':'单板小计',a,'#7de7c5')+bar(entry.sets?'三款混拼':'六拼小计',d,'#ffca7a')+
   '<div class="small">历史录入的小计 · 人民币 · 不含未知费用</div></div>'+
   '<div class="panel col"><div class="between"><h2>计价条件</h2>'+pill('非正式报价','cost')+'</div>'+
   '<div>'+line('需求',a.requested_qty+' 片')+line('拼板多交',d.surplus_pieces+' 片')+
   line('未知费用','税、运费、钢网及其他')+'</div>'+
   '<div class="callout '+(!equal||delta<0?'warn':'')+'"><b>'+judgement+'</b><br>'+explanation+'</div>'+
   '<p class="hint">切换场景对照订单档位。未请求厂商、上传工程或下单。该页历史金额不会写入本次运行结果。</p></div>';
 $('priceCase').onchange=e=>{state.priceIndex=Number(e.target.value);prices();$('priceCase').focus()};
}
function showDetail(id){
 const item=(state.review||state.plan)?.data?.dfm_check?.guide?.items.find(v=>v.id===id);
 if(!item)return;
 $('detailTitle').textContent=item.id+'　'+item.title;
 $('detailText').textContent=item.detail;
 $('info').showModal();
}
function setWorking(busy){
 state.busy=busy;document.body.dataset.busy=String(busy);
 $('stage').setAttribute('aria-busy',String(busy));
 // Lock input as well as navigation until the result is bound to the visible parameters.
 for(const node of document.querySelectorAll('button,input,select')){
  if(busy&&!node.disabled){node.dataset.locked='1';node.disabled=true}
  else if(!busy&&node.dataset.locked){delete node.dataset.locked;node.disabled=false}
 }
 syncSave();
}
async function run(op,args,command,save){
 if(state.busy)return;
 setWorking(true);document.body.dataset.error='';
 const t=performance.now();
 const tick=setInterval(()=>{$('time').textContent='执行中　'+((performance.now()-t)/1000).toFixed(1)+' s'},130);
 log(command,'work');
 try{
  const r=await fetch('run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({op,...args})});
  const a=await r.json();
  if(!r.ok||a.error)throw Error(a.error||'无法读取结果');
  if(a.op!==op||!a.source_ok||(a.exit!==0&&!(op==='strict'&&a.exit===1&&a.blocked===true&&a.zip===false)))throw Error(a.stderr||'无法确认本次操作结果');
  if((op==='plan'||op==='strict')&&a.data?.quantity?.requested!==args.qty)throw Error('计算结果数量与本次需求不符');
  save(a);paint();
  log(command+'　·　'+(op==='strict'&&a.exit===1?'已拦截':'完成')+'　·　输入未变',a.exit?'block':'ok',a.elapsed.toFixed(3)+' s');
 }catch(e){
  // Never leave a previous success in place after a failed rerun.
  if(op==='plan'){state.plan=null;state.review=null}
  if(op==='strict')state.review=null;
  if(op==='connect')state.tools=[];
  if(op==='scan'||op==='connect'){state.scan=null;state.pick=-1;state.fix[0]=null}
  if(op==='fix')state.fix[args.i]=null;
  if(op==='write')delete state.writes[args.limit];
  document.body.dataset.error='true';paint();
  log('未完成　'+(e instanceof TypeError?'本地服务或结果数据异常。请检查终端提示并重新连接。':e.message),'block');
 }
 finally{clearInterval(tick);setWorking(false)}
}
function planCall(then){
 return run('plan',{qty:state.qty},'dfm-guard panelize --yin-yang --qty '+state.qty+' --panel-w 100 --panel-h 100 --json',a=>{state.plan=a;state.review=null;if(then)then()})
}
function action(id){
 if(state.busy)return;
 if(id==='save')return saveResults();
 if(id.startsWith('detail-'))return showDetail(id.slice(7));
 if(/^(nav|goto)\d$/.test(id)){
  state.stage=Number(id.slice(-1));paint();
  return log(['公开样例 01  ·  本机离线','需逐例执行　·　未运行数据留空','按需求片数计算整拼供料','点选复核项查看判定依据。未提供的条件不算通过。','已载入原图存档　·　生成时核对新 PCB 摘要','历史评测回执　·　未发起模型请求','历史计价参数 · 无需联网 · 无下单操作'][state.stage]);
 }
 if(id==='connect')return run('connect',{},'python -m dfm_agent mcp　·　initialize → tools/list',a=>{state.tools=a.data;state.scan=null;state.pick=-1;state.fix[0]=null});
 if(id==='scan0')return run('scan',{i:0},'MCP  tools/call　·　dfm_scan　·　case1_clearance　·　apply_fixes=false',a=>{state.scan=a.data;state.pick=0;state.fix[0]=null});
 if(id.startsWith('issue')){
  state.pick=Number(id.slice(-1));const v=state.scan.issues[state.pick],pt=v.focus_location??v.location;
  paint();return log(v.rule+'　·　'+v.objects.join(' / ')+'　·　X '+pt.x+' mm　Y '+pt.y+' mm');
 }
 if(/^fix\d$/.test(id)){
  const i=Number(id.slice(-1));
  return run('fix',{i},'dfm-guard scan --geometry cases/'+data.cases[i]+'/extracted.json --apply --deterministic --json',a=>{state.fix[i]=a});
 }
 if(['solve','precheck','strict'].includes(id)&&!validQuantity()){
  log('请在「阴阳拼板」填写 1 至 99999 的整数片数。','block');
  $('qty')?.focus();return;
 }
 if(id==='solve'||id==='precheck')return planCall();
 if(id==='strict'&&!validMargins()){
  log('请填写 0–100 mm 的有效距离。','block');
  document.querySelector('input:invalid')?.focus();return;
 }
 if(id==='strict')return run('strict',{qty:state.qty,copper:state.copper,edge:state.edge},'dfm-guard panelize --yin-yang --panel-facts facts.json --strict-panel --pack-zip strict.zip',a=>{state.review=a});
 if(id==='write')return run('write',{limit:state.limit},'dfm-guard panelize --project DualLDO --yin-yang --all-objects --generate panel　·　format validate',a=>{state.writes[state.limit]=a});
 if(id==='limit100'||id==='limit130'){state.limit=Number(id.slice(-3));state.photo='canvas';paint();return log('整拼上限 '+state.limit+' × '+state.limit+' mm　·　已切换到对应画布存档')}
 if(id==='canvas'||id==='preview'){state.photo=id;paint();return log('嘉立创 EDA 专业版　·　已存档 PNG 原图　·　与 CAM 清单 SHA-256 一致')}
 if(id==='scores'||id==='final'){state.final=id==='final';paint();return log(state.final?'mcw147w/dfm-guard　·　工具生态赛道　·　main':'历史评测记录　·　公开开发集')}
}
document.addEventListener('keydown',e=>{
 if(e.key!=='Enter'||e.isComposing||state.busy)return;
 if(['qty','copper','edge'].includes(e.target.id)){
  e.preventDefault();action(e.target.id==='qty'?'solve':'strict');
 }
});
document.addEventListener('click',e=>{const el=e.target.closest('button');if(el&&!el.disabled)action(el.id)});
async function main(){
 const response=await fetch('settings');
 if(!response.ok)throw Error('本地会话已失效，请重新启动并打开新地址。');
 data=await response.json();paint();
 log('cases/case1_clearance/extracted.json　·　jlc_default　·　几何快照只读');
 document.body.dataset.ready='true';document.body.dataset.busy='false';
}
main().catch(e=>{log('载入失败　'+e.message,'block');document.body.dataset.error='true'});
