"""Measure private mobile UI operations on synthetic data through TestOverlay.

Example: python3 scripts/benchmark_phone.py --delay 120 --runs 7 --name after
Delay is extra round trip time per API fetch, never a simulated faster clock.
The same script can run on an earlier client. No payloads are written to the report.
"""
import argparse
import json
import os
from pathlib import Path
import statistics
from playwright.sync_api import sync_playwright, expect
from lab import admin, cfg, host, out, track

parser = argparse.ArgumentParser()
parser.add_argument('--delay', type=int, default=0, choices=range(0, 2001), metavar="MS")
parser.add_argument('--runs', type=int, default=5)
parser.add_argument('--name', required=True)
parser.add_argument('--engine', choices=['webkit','chrome'], default='webkit')
args = parser.parse_args()
fixture=Path(os.environ["MATHBANK_LINK_FIXTURE"]).resolve()
assert str(fixture).startswith('/private/tmp/mbl.') and fixture.name=='mobile-link'
assert cfg["web"].startswith("127.0.0.1:") and admin()["library"]
assert args.name.isalnum() and 1 <= args.runs <= 100

OBSERVE = """
let delay=DELAY, requests=[], first=null;
window.started=()=>first!==null;
const sleep=t=>new Promise(done=>setTimeout(done,t));
const fetchReal=window.fetch.bind(window);
window.fetch=async (path,opts)=>{
  if(!path.startsWith('/v1/'))return fetchReal(path,opts);
  const start=performance.now();
  if(first===null)first=start;
  const action=path==='/v1/library'?JSON.parse(opts.body).action:path.split('?')[0].slice(4);
  requests.push(action);
  if(delay)await sleep(delay/2);
  const res=await fetchReal(path,opts);
  if(delay)await sleep(delay/2);
  return res;
};
const sel=q=>document.querySelector(q);
window.timed=async (action, ready)=>{
 const count=action?requests.length:0;
 const start=action?performance.now():first;
 const done=new Promise((resolve,reject)=>{
  const timeout=setTimeout(()=>{clean();reject(new Error('Did not render the expected content'))},12000);
  const observer=new MutationObserver(check);
  const clean=()=>{clearTimeout(timeout);observer.disconnect();document.removeEventListener('load',check,true)};
  function check(){if(ready()){clean();resolve(performance.now())}}
  document.addEventListener('load',check,true);
  observer.observe(document.body,{subtree:true,childList:true,attributes:true,characterData:true});
  if(action)action();
  check();
 });
 const dom=await done;
 await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
 return {dom:dom-start,frames:performance.now()-start,requests:requests.slice(count)};
};
window.runSequence=async ()=>{
 const row={};
 const list=()=>sel('.bk-question .bk-math') && document.querySelectorAll('.bk-question').length===12;
 const detail=()=>sel('[data-scene=detail] .bk-math') && sel('[data-scene=detail] h2');
 const click=q=>()=>sel(q).click();
 const button=t=>()=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===t).click();
 const back=async()=>{await timed(()=>window.mbBack('button'),list)};
 const text=()=>document.querySelectorAll('.bk-question .bk-stem')[1].click();
 const image=()=>{const img=sel('.bk-body .bk-picture');return detail() && img && img.complete && img.naturalWidth>0 && !img.hidden};
 const openImage=click('.bk-question .bk-stem');
 row.startup=await timed(null,list);
 const count=sel('.bk-meta span').textContent.replace(/[^0-9]/g,'');
 if(count!=='134967')throw Error('benchmark requires the 134967-row synthetic library');
 row.firstText=await timed(text,detail);
 const textTitle=sel('.bk-body h2').textContent;
 row.nextText=await timed(button('下一题'),()=>detail() && sel('.bk-body h2').textContent!==textTitle);
 row.back=await timed(()=>window.mbBack('button'),list);
 row.reopenText=await timed(text,()=>detail() && sel('.bk-body h2').textContent===textTitle);
 await back();
 const card=document.querySelectorAll('.bk-question')[1];
 if(card.querySelector('.bk-toggle')){
   const toggle=()=>card.querySelector('.bk-toggle').click();
   row.expand=await timed(toggle,()=>card.querySelector('.bk-full .bk-math'));
   row.answer=await timed(()=>card.querySelector('.bk-toggle-answer').click(),()=>card.querySelector('.bk-solution .bk-math'));
   row.collapse=await timed(toggle,()=>!card.querySelector('.bk-full .bk-math'));
   scrollTo(0,0);
 }
 // Same dwell for both builds. This separates visible-page prefetch from cold taps.
 await sleep(delay+420);
 row.picture=await timed(openImage,image);
 await back();
 row.reopenPicture=await timed(openImage,image);
 await back();
 const firstCard=sel('.bk-question strong').textContent;
 sel('.bk-pager').scrollIntoView({block:'center'});
 await sleep(delay+420);
 row.nextPage=await timed(button('下一页'),()=>list() && sel('.bk-question strong').textContent!==firstCard);
 row.previousPage=await timed(button('上一页'),()=>list() && sel('.bk-question strong').textContent===firstCard);
 const search=()=>{sel('.bk-search input').value='集合';sel('.bk-search-btn').click()};
 const results=()=>list() && sel('.bk-meta span').textContent.replace(/[^0-9]/g,'')==='16067';
 row.search=await timed(search,results);
 row.repeatSearch=await timed(search,results);
 const query=sel('.bk-search input');
 query.focus();
 query.value='余弦定理';
 query.dispatchEvent(new Event('input',{bubbles:true}));
 await sleep(delay+780);
 row.typedSearch=await timed(click('.bk-search-btn'),()=>list() &&
   sel('.bk-meta span').textContent.replace(/[^0-9]/g,'')!=='16067' &&
   sel('.bk-question .bk-stem').textContent.includes('求边'));
 sel('.bk-search input').value='#134967';
 row.numberWithImage=await timed(click('.bk-search-btn'),image);
 await back();
 row.ping=await timed(click('#ping'),()=>!sel('#ping').disabled&&sel('#path').textContent.includes('ms'));
 row.operations=requests.slice();
 return row;
};
"""
def summary(rows):
    output={}
    for key in rows[0]:
        if key=='operations':continue
        output[key]={}
        for field in ['dom','frames']:
            values=[row[key][field] for row in rows]
            output[key][field]=round(statistics.median(values),2)
        output[key]['api']=round(statistics.median(len(row[key]['requests']) for row in rows),2)
    return output

with sync_playwright() as pw:
    proxy={"server":"http://"+cfg["web"]}
    if args.engine=='chrome':
        browser=pw.chromium.launch(channel='chrome', proxy=proxy)
    else:
        browser=pw.webkit.launch(proxy=proxy)
    entry=None
    try:
        p=browser.new_page(viewport={"width":390,"height":844},has_touch=True,is_mobile=True,
                           device_scale_factor=2, ignore_https_errors=True)
        track("speed-"+args.name)
        p.set_default_timeout(13000)
        errors=[]
        p.on("pageerror",lambda exc:errors.append(str(exc)))
        admin("open")
        p.goto("https://"+host+"/")
        p.locator('#request').tap()
        expect(p.locator('#number')).to_be_visible()
        code=p.locator('#number').inner_text().replace(" ","")
        entry=next(x for x in admin()['pending'] if x['client']=='Web' and x['code']==code)
        admin("allow",entry['id'])
        admin("grant",entry['id'],"read")
        expect(p.locator('.bk-question').first).to_be_visible()
        p.add_init_script(OBSERVE.replace('DELAY',str(args.delay)))
        rows=[]
        for i in range(args.runs):
            p.reload(wait_until='domcontentloaded')
            p.wait_for_function('typeof window.runSequence==="function" && window.started()')
            data=p.evaluate('runSequence()')
            assert not errors,errors
            rows.append(data)
            print(i+1, {k:round(v['dom'],1) for k,v in data.items() if k!='operations'},flush=True)
        result=dict(engine=args.engine,extra_rtt_ms=args.delay,rows=rows,median_ms=summary(rows))
        path=out/f"speed-{args.name}-{args.engine}-{args.delay}.json"
        path.write_text(json.dumps(result,indent=2))
        print("medians:",result['median_ms'])
    except Exception:
        print('page errors',errors)
        print('test screen',p.locator('body').inner_text()[:320])
        raise
    finally:
        browser.close()
        if entry:admin("revoke",entry["id"])
