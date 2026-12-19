// Run with Node >=18. No network, credentials, or external processes.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import { webcrypto } from 'node:crypto';
const src=fs.readFileSync(new URL('../../static/js/client.js',import.meta.url),'utf8');
const origin='http://mathbank.test';
const b64=x=>Buffer.from(typeof x==='string'?x:JSON.stringify(x),'utf8').toString('base64');
const res=(status,body,headers={'content-type':'application/json'})=>({status,body:b64(body),headers});
const calls=[];let fake,enabled=true;
const w={__mathbankDesktop:true,__TAURI__:{core:{invoke:async (_, {payload:p})=>{
    calls.push(p);return fake(p);
}}},fetch:()=>{throw Error('unexpected network')},MathBankNativeLab:{enabled:()=>enabled}};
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
calls.length=0;enabled=false;fake=async p=>{assert.equal(p.path,'/api/ai/solve');return res(200,'',{'content-type':'text/event-stream'});};await (await f()).text();assert.equal(calls.length,1);
console.log('passed: early SSE before POST settles, terminal frame ordering, multipage 388 events, abort/one cancel, no resend, compatibility opt-out');