// Run with Node >=18. No network, credentials, or external processes.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { webcrypto } from 'node:crypto';
const src=fs.readFileSync(new URL('../../static/js/client.js',import.meta.url),'utf8');
const origin='http://mathbank.test';
const b64=x=>Buffer.from(typeof x==='string'?x:JSON.stringify(x),'utf8').toString('base64');
const res=(status,body,headers={'content-type':'application/json'})=>({status,body:b64(body),headers});
const calls=[];let fake;
const w={__mathbankDesktop:true,__mathbankWriter:'rust',__TAURI__:{core:{invoke:async (_, {payload:p})=>{
    calls.push(p);return fake(p);
}}},fetch:()=>{throw Error('unexpected network')}};
const document={createElement:()=>({}),head:{appendChild(){}},addEventListener(){},documentElement:{classList:{add(){}}}};
vm.runInNewContext(src,{window:w,location:{origin},document,Request,URL,Headers,Response,Uint8Array,
    FormData,DOMException,Promise,ReadableStream,TextEncoder,atob,btoa,setTimeout,clearTimeout,crypto:webcrypto});
const f=(signal)=>{const b=new FormData();b.set('stream','true');b.set('content','fixture');return w.MathBankClient.fetch(origin+'/api/ai/solve',{method:'POST',body:b,signal});};
const has=(p,x)=>p.path.includes(x);
let allowEnd=false,resolvePost,firstRead=false;
fake=async p=>{
    if(has(p,'/events?after=')){
        if(p.path.endsWith('after=0')) return res(200,{events:[{sequence:1,data:{status:'processing',content:'first'}}]});
        if(!allowEnd)return res(200,{events:[]});
        queueMicrotask(()=>resolvePost(res(200,'final',{ 'content-type':'text/event-stream' })));
        return res(200,{events:[{sequence:2,data:{status:'done',answer:'final'}}]});
    }
    assert.equal(p.path,'/api/native-engine/ai/solve');return new Promise(ok=>{resolvePost=ok;});
};
const r=await f();const reader=r.body.getReader();
const first=await reader.read();firstRead=true;assert.match(new TextDecoder().decode(first.value),/processing/);
assert.equal(allowEnd,false);allowEnd=true;
assert.match(new TextDecoder().decode((await reader.read()).value),/"done"/);
assert.equal((await reader.read()).done,true);
assert.equal(calls.filter(p=>p.method==='POST').length,1);assert.ok(firstRead);
// A very fast upstream completion may precede the first browser poll. Drain
// all retained pages without issuing a second billable request or dropping events.
calls.length=0;
fake=async p=>{
    if(p.method==='POST') return res(200,'',{ 'content-type':'text/event-stream' });
    const after=Number(p.path.split('after=').pop());const events=[];
    for(let n=after+1;n<=Math.min(after+128,388);n++){
        events.push({sequence:n,data:n===388?{status:'done'}:{status:'processing',content:String(n)}});
    }
    return res(200,{events});
};
const flood=await (await f()).text();assert.equal((flood.match(/"processing"/g)||[]).length,387);
assert.match(flood,/"done"/);assert.equal(calls.filter(p=>p.method==='POST').length,1);
const controller=new AbortController();calls.length=0;
fake=async p=>{
    if(has(p,'/events?after='))return res(200,{events:[]});
    if(has(p,'/cancel')){resolvePost?.(res(400,{}));return res(200,{});}
    return new Promise(ok=>{resolvePost=ok;});
};
const c=await f(controller.signal);const drain=c.text();
controller.abort();await assert.rejects(drain,e=>e.name==='AbortError');
assert.equal(calls.filter(p=>p.path.endsWith('/cancel')).length,1);
assert.equal(calls.filter(p=>p.path.endsWith('/solve')).length,1);
w.__mathbankNativeOnly=true;
calls.length=0;
fake=async p=>has(p,'/events?after=') ? res(200,{events:[{sequence:1,data:{status:'done'}}]}) : res(200,'',{'content-type':'text/event-stream'});
await (await f()).text();
assert.deepEqual(calls.filter(p=>p.method==='POST').map(p=>p.path),['/api/ai/solve']);

// Native desktop and browser share the same consent and routing rules.
for(const desktop of [true,false]){
    const jobs=[],requests=[];
    const app={__mathbankNativeOnly:true,__mathbankWriter:'rust',__mathbankDesktop:desktop,
        MathBankNativeLab:{remember:(id,kind)=>jobs.push({id,kind})},
        fetch:async req=>{requests.push(req);return new Response('{}');},
        __TAURI__:{core:{invoke:async (_, {payload:p})=>{
            requests.push(new Request(origin+p.path,{method:p.method,headers:p.headers,body:Buffer.from(p.body,'base64')}));
            return res(200,{});
        }}}};
    vm.runInNewContext(src,{window:app,location:{origin},document,Request,URL,Headers,Response,Uint8Array,
        FormData,DOMException,Promise,ReadableStream,TextEncoder,atob,btoa,setTimeout,clearTimeout,crypto:webcrypto});
    const post=(path,body)=>app.MathBankClient.fetch(origin+'/api/'+path,{method:'POST',body,
        headers:{'X-Local-Token':'fixture',...(typeof body==='string'?{'Content-Type':'application/json'}:{})}});
    const path=req=>new URL(req.url).pathname;
    const form=new FormData();form.set('content','fixture');
    assert.equal(requests.length,0);
    await post('paper/local-select','{}');
    assert.equal(path(requests[0]),'/api/paper/local-select');
    assert.deepEqual(await requests[0].json(),{});
    await post('paper/export/tex','{}');
    assert.equal(path(requests[1]),desktop?'/api/native-engine/paper/export/tex':'/api/paper/export/tex');
    app.confirm=()=>false;
    await assert.rejects(post('paper/ai-select','{}'),{name:'AbortError'});
    await assert.rejects(post('ai/classify',form),{name:'AbortError'});
    assert.equal(requests.length,2);
    assert.equal(jobs.length,0);
    app.confirm=()=>true;
    await post('paper/ai-select','{}');
    const selection=await requests[2].json();
    assert.equal(path(requests[2]),'/api/native-engine/paper/ai-select');
    assert.equal(selection.allow_send_candidate_text,true);
    assert.deepEqual(jobs[0],{id:selection.request_id,kind:'ai_select'});
    await post('ai/classify',form);
    assert.equal(path(requests[3]),'/api/native-engine/ai/classify');
    const cls=await requests[3].formData();
    assert.equal(cls.get('text_only'),'true');
    assert.equal(cls.get('approve_model_request'),'true');
    assert.equal(cls.get('request_id'),jobs[1].id);
    for(const action of ['ocr','ai/draw_tikz','ai/draw_tikz_from_image','correct_tikz']){
        await post(action,form);
        assert.equal(path(requests.at(-1)),'/api/native-engine/'+action);
        assert.equal((await requests.at(-1).formData()).get('client_request_id'),jobs.at(-1).id);
    }
    assert.equal(requests.length,8);
    assert.equal(new Set(jobs.map(job=>job.id)).size,6);
    assert(requests.every(req=>req.headers.get('X-Local-Token')==='fixture'));
}
console.log('passed: SSE ordering, abort/one cancel, native defaults, local selection, consent, request IDs and single dispatch over IPC and HTTP');
