"""Local test client for the isolated network created by TestOverlay. Never uses production endpoints."""
import os,sys,json,urllib.request,subprocess,time
from pathlib import Path
from urllib.parse import urlsplit
root=Path(__file__).resolve().parents[1]
cfg=json.loads((root/'build/lab/runtime.json').read_text())
host=cfg['host']
target=urlsplit(cfg['admin'])
assert target.hostname=='127.0.0.1' and host=='mb-desk.mobile-test.ts.net'
out=root/'build/check'
out.mkdir(exist_ok=True,parents=True)
def admin(op='status',device='',scope=''):
    url='http://'+target.netloc+'/admin/'+op
    payload=None if op=='status' else json.dumps({'id':device,'scope':scope}).encode()
    req=urllib.request.Request(url,data=payload,headers={'X-Link-Admin':target.fragment,'Content-Type':'application/json'})
    return json.load(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=5))
def report():
    state=admin()
    for key in ['pending','devices']:
        print(key,[(p['name'],p['os'],p['client'],p['route'],p.get('code',''),(p.get('last') or {}).get('bytes')) for p in state[key]])
def processes():
    return [s.strip().split(None,2) for s in subprocess.check_output(['ps','-axo','pid=,ppid=,comm='],text=True).splitlines() if s.strip()]
def track(label):
    current={str(os.getpid())}
    rows=processes()
    for i in range(6):
        current.update([pid for pid,ppid,_ in rows if ppid in current])
    msg='mb-link-'+label+' '+','.join(sorted(current))+' : test browser tree'
    print(msg,flush=True)
    with (out/'processes.log').open('a') as fd:print(msg,file=fd)
if __name__=='__main__':
    op=sys.argv[1]
    if op in ['open','close','stop']:admin(op)
    if op in ['allow','deny','revoke']:
        rows=admin()['devices' if op=='revoke' else 'pending']
        (d,)=[d for d in rows if d['client']==sys.argv[2]]
        admin(op,d['id'])
    if op!='stop':report()
