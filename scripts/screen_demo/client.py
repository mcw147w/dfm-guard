"""DFM Guard local demonstration client. No writable paths or commands come from HTTP."""
from __future__ import annotations
import argparse, hashlib, json, os, secrets, subprocess, sys, tempfile, time, webbrowser
from threading import Lock
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT/'scripts'),str(ROOT/'src')]
if sys.version_info < (3,10):
    raise SystemExit("请使用 Python 3.10 或更新版本。")
try:
    import yaml
except ImportError as exc:
    raise SystemExit("缺少 PyYAML。请完整解压离线工作台，或在源码目录用当前 Python 执行 "
                     "python -m pip install -e .") from exc
import local_stdio as v
from dfm_agent import __version__
from dfm_agent.scanner import available_rules
from dfm_agent.config import load_config

RENDER=ROOT/'docs/validation/render'
BOARDS = {100: 'c100', 130: 'c130'}
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def dump(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')

class Demo:
    def __init__(self, dest, c_project=None):
        self.base=Path(dest).resolve()
        self.base.mkdir(exist_ok=True,parents=True)
        self.cases=list(v.CASES)
        self.snapshots={c:ROOT/v.PUBLIC[c] for c in self.cases}
        self.hashes={c:sha(p) for c,p in self.snapshots.items()}
        manifest=ROOT/'WORKBENCH.json'
        revision=None
        if manifest.is_file():
            bundle=load(manifest)
            revision=bundle['commit']
            for c,p in self.snapshots.items():
                if self.hashes[c]!=bundle['sha256'][v.PUBLIC[c]]:
                    raise ValueError('公开样例与便携包清单不一致，请重新完整解压。')
        self.cam=load(RENDER/'cam-evidence.json')
        self.source=self.cam['c100']['input_sha256']
        self.cboard=self.cpcb=None
        if c_project:
            base=Path(c_project).resolve()
            self.cboard=base/'Case1_Industrial_DualLDO_Board.eprj3'
            self.cpcb=base/'pcb/PCB1.epcb2'
            if not self.cboard.is_file() or sha(self.cpcb)!=self.source:
                raise ValueError('请指定未经修改的公开 DualLDO 样例目录')
        for key,record in self.cam.items():
            prefix='' if key=='same' else key+'-'
            for image in ['canvas','preview']:
                if sha(RENDER/(prefix+image+'.png'))!=record[image+'_sha256']:
                    raise ValueError('原图与 CAM 摘要不一致')
        self.versions=dict(engine=__version__,revision=revision,rules=len(available_rules(load_config(profile='jlc_default'))),
                           hashes=self.hashes,source=self.source,can_write=self.cboard is not None)
    def settings(self):
        return dict(self.versions,cases=self.cases,geometry=[load(p) for p in self.snapshots.values()],
                    scores=load(RENDER.parent/'model-results.json'),cam=self.cam,
                    prices=load(RENDER.parent/'prequotes-20261224.json'))
    def cli(self,folder,*args):
        cmd=[sys.executable,'-B','-X','utf8','-m','dfm_agent',*args]
        r=subprocess.run(cmd,cwd=folder,env={**os.environ,'PYTHONUTF8':'1','PYTHONPATH':str(ROOT/'src')},
                         capture_output=True,timeout=135)
        (folder/'stdout.txt').write_bytes(r.stdout)
        (folder/'stderr.txt').write_bytes(r.stderr)
        out=json.loads(r.stdout) if r.stdout.strip().startswith(b'{') else {}
        return dict(data=out,exit=r.returncode,stderr=r.stderr.decode('utf-8','replace').strip())
    def act(self,args):
        if not isinstance(args,dict):raise ValueError('参数错误')
        op=args['op'];i=args.get('i',0)
        if op not in ('connect','scan','fix','plan','strict','write') or type(i)!=int or not 0<=i<3:
            raise ValueError('无效操作')
        case=self.cases[i];p=self.snapshots[case]
        if sha(p)!=self.hashes[case]:raise ValueError('快照变动，请重新载入')
        d=Path(tempfile.mkdtemp(prefix=op+'-',dir=self.base))
        t=time.perf_counter()
        if op=='connect':
            result=dict(data=list(v.rpc()),exit=0)
        elif op=='scan':
            raw=v.rpc('dfm_scan',dict(v.arguments(case),apply_fixes=False))
            result=dict(data={**{k:raw['summary'][k] for k in v.FIELDS},'issues':raw['violations']},exit=0)
        elif op=='fix':
            result=self.cli(d,'scan','--geometry',str(p),'--apply','--deterministic','--out','report','--json')
        elif op in ('plan','strict'):
            qty=args.get('qty',30)
            if type(qty)!=int or not 1<=qty<=99999:raise ValueError('数量应为 1 到 99999 的整数')
            base=['panelize','--geometry',str(p),'--panel-w','100','--panel-h','100','--rail','5',
                  '--qty',str(qty),'--yin-yang','--json']
            if op=='plan':
                result=self.cli(d,*base,'--html','plan.html','--pack-zip','mechanical.zip')
            else:
                copper=args.get('copper');edge=args.get('edge')
                if not all(type(x) in (int,float) and 0<=x<=100 for x in (copper,edge)):
                    raise ValueError('边距数值无效')
                dump(d/'facts.json',dict(vcut_eligible=True,copper_to_cut_mm=copper,
                                          component_edge_mm=edge,wave_solder=True))
                base+=['--panel-facts','facts.json']
                preview=self.cli(d,*base)
                if preview['exit']:raise ValueError(preview['stderr'][:220])
                dump(d/'preview.json',preview['data'])
                result=self.cli(d,*base,'--strict-panel','--pack-zip','strict.zip')
                exported=(d/'strict.zip').is_file()
                blocked=(result['exit']==1 and '严格拼板复核未通过' in result['stderr'])
                if (blocked and exported) or (result['exit']==0 and not exported):
                    raise ValueError('导出文件与检查状态不一致，请停止使用此方案')
                if not blocked and result['exit']!=0:
                    raise ValueError(result['stderr'][:220] or '检查未完成，无法判断是否允许导出')
                result.update(data=preview['data'],zip=exported,blocked=blocked)
        else:
            if not self.cboard:raise ValueError('本次未指定公开 C 板样例')
            side=args['limit']
            if type(side)!=int or side not in BOARDS:raise ValueError('未知工程规格')
            if sha(self.cpcb)!=self.source:raise ValueError('原始 PCB 发生变化')
            name=BOARDS[side]
            expected=self.cam[name]['pcb_sha256']
            result=self.cli(d,'panelize','--project',str(self.cboard),'--panel-w',str(side),
                            '--panel-h',str(side),'--rail','5','--qty','30','--generate','panel',
                            '--yin-yang','--all-objects','--json')
            if result['exit'] or not result['data'].get('ok'):
                raise ValueError(result['data'].get('generated_validation',{}).get('summary') or result['stderr'][:240] or '无法生成副本')
            new=d/'panel/pcb/PCB1.epcb2'
            orig,newlines=[q.read_text(encoding='utf8').splitlines() for q in (self.cpcb,new)]
            changed=[(a,b) for a,b in zip(orig,newlines) if a!=b]
            result.update(output=sha(new),name=name,
                          matched=sha(new)==expected,records=len(changed),
                          safe=sha(self.cpcb)==self.source and len(orig)==len(newlines)
                          and len(changed)==1 and all('"PANELIZE"' in s for s in changed[0]))
            validation=result['data'].get('generated_validation') or {}
            if not result['safe'] or validation.get('ok') is not True or not validation.get('clean'):
                raise ValueError('副本差异或官方格式校验未通过，不能确认写回结果')
        result.update(case='DualLDO' if op=='write' else case,source_ok=sha(self.cpcb)==self.source if op=='write' else sha(p)==self.hashes[case],op=op,
                      elapsed=round(time.perf_counter()-t,3))
        if not result['source_ok']:raise ValueError('原始输入发生变化')
        dump(d/'receipt.json',result)
        return result

def start(client):
    route='/'+secrets.token_urlsafe(18)+'/'
    operation=Lock()
    assets={'':'index.html','app.js':'app.js','style.css':'style.css'}
    images={f.name:f for f in RENDER.glob('*.png')}
    class App(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)
        def log_message(self,*args):pass
        def reply(self,ct,data,status=200):
            self.send_response(status)
            self.send_header('Content-Type',ct)
            self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'")
            self.end_headers();self.wfile.write(data)
        def send_obj(self,obj,status=200):
            self.reply('application/json; charset=utf-8',json.dumps(obj,ensure_ascii=False,allow_nan=False).encode(),status)
        def do_GET(self):
            if not self.path.startswith(route) or self.headers.get('Host')!=address:return self.send_error(404)
            path=self.path[len(route):]
            if path=='settings':return self.send_obj(client.settings())
            if path in assets:
                f=HERE/assets[path]
                return self.reply({'.html':'text/html','.js':'application/javascript','.css':'text/css'}[f.suffix]+'; charset=utf-8',f.read_bytes())
            if path in images:return self.reply('image/png',images[path].read_bytes())
            self.send_error(404)
        def do_POST(self):
            if (self.path!=route+'run' or self.headers.get('Host')!=address
                or self.headers.get('Origin')!='http://'+address
                or self.headers.get('Content-Type')!='application/json'):
                return self.send_error(403)
            try:
                n=int(self.headers.get('Content-Length','0'))
                if not 1<=n<=512:raise ValueError('输入长度错误')
                args=json.loads(self.rfile.read(n))
                if not operation.acquire(blocking=False):
                    return self.send_obj(dict(error='另一个窗口正在计算，请稍后再试'),409)
                try:
                    result=client.act(args)
                finally:
                    operation.release()
                self.send_obj(result)
            except subprocess.TimeoutExpired:
                self.send_obj(dict(error='本机任务超时，未确认结果。请检查本地工具状态后重试。'),504)
            except Exception as exc:self.send_obj(dict(error=str(exc)[:230]),400)
    class LocalServer(ThreadingHTTPServer):
        # Finish current work before removing its temporary directory.
        daemon_threads=False
    http=LocalServer(('127.0.0.1',0),App)
    address='127.0.0.1:'+str(http.server_port)
    return http,'http://'+address+route

if __name__=='__main__':
    ap=argparse.ArgumentParser(description='本地 DFM Guard 演示客户端')
    ap.add_argument('--c-project',type=Path,help='可选，固定版本的公开 DualLDO 样例目录')
    ap.add_argument('--no-browser',action='store_true')
    args=ap.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix='dfm-public-demo-') as dest:
            http,url=start(Demo(dest,args.c_project))
            with http:
                print('DFM Guard · 本地工作台\n如果浏览器未打开，请在本机访问',url,
                      '\n保留当前窗口。按 Ctrl+C 关闭服务并清理临时副本。',flush=True)
                if not args.no_browser:
                    try:webbrowser.open(url)
                    except (OSError,webbrowser.Error):pass
                http.serve_forever()
    except KeyboardInterrupt:
        print('已关闭本地工作台。')
    except FileNotFoundError as exc:
        raise SystemExit(f'缺少文件 {exc.filename}，请将整个压缩包解压到新目录。')
    except (ValueError,OSError) as exc:
        raise SystemExit(f'工作台无法启动：{exc}')
