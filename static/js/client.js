(() => {
    'use strict';
    const http = window.fetch.bind(window);
    const invoke = window.__mathbankDesktop && window.__TAURI__?.core?.invoke;
    if (!invoke) {
        async function save(blob, name) {
            const url = URL.createObjectURL(blob);
            const anchor = document.createElement('a');
            anchor.href = url; anchor.download = name;
            document.body.append(anchor); anchor.click(); anchor.remove();
            setTimeout(() => URL.revokeObjectURL(url), 60000);
            return true;
        }
        window.MathBankClient = Object.freeze({
            desktop: false, fetch: window.__mathbankNativeOnly ? request : http, save
        });
        return;
    }
    function encode(bytes) {
        let value = '';
        for (let i = 0; i < bytes.length; i += 32768)
            value += String.fromCharCode(...bytes.subarray(i, i + 32768));
        return btoa(value);
    }
    // Each paid operation is invoked once. Only read-only event queries repeat.
    // Shared IPC is request/response; indexed events allow live delivery without
    // granting the WebView a new filesystem or network capability.
    const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
    const BoundedSSE = new TextEncoder();
    function decoded(reply, head) {
        const data = [204, 205, 304].includes(reply.status) || head
            ? null : Uint8Array.from(atob(reply.body), c => c.charCodeAt(0));
        return new Response(data, { status: reply.status, headers: reply.headers });
    }
    function liveSolve(id, pending, signal, cancel) {
        let complete=false, finalReply, failure, stopped=false, settled=false;
        pending.then(r=>{finalReply=r; settled=true;},e=>{failure=e;settled=true;});
        const abort=()=>{if(!complete){stopped=true;cancel();}};
        signal.addEventListener('abort',abort,{once:true});
        const stream=new ReadableStream({
            async start(ctrl) {
                let after=0;
                try {
                    while(!stopped) {
                        if (failure) throw failure;
                        const startedAfterCompletion=settled, previous=after;
                        const poll=await invoke('request',{payload:{
                            method:'GET',path:'/api/native-engine/ai/tasks/'+id+'/events?after='+after,
                            headers:{},body:''
                        }});
                        if(stopped) break;
                        if(poll.status===200){
                            const data=await decoded(poll,false).json();
                            for(const evt of data.events||[]) {
                                if (!Number.isSafeInteger(evt.sequence) || evt.sequence!==after+1) throw Error('事件序列不完整，请查询任务状态；未重新请求模型。');
                                if (!evt.data || typeof evt.data!=='object') throw Error('本地事件格式无效。');
                                after=evt.sequence; ctrl.enqueue(BoundedSSE.encode('data: '+JSON.stringify(evt.data)+'\n\n'));
                                if(['done','success','error','cancelled'].includes(evt.data.status)) complete=true;
                            }
                        } else if(poll.status!==404) throw Error('事件读取失败，请查询原任务；未重新请求模型。');
                        if(complete) break;
                        if(settled) {
                            // If the POST settled during this GET, take one more fresh
                            // view. A busy feed may need many 128-event windows.
                            if(after>previous || !startedAfterCompletion) continue;
                            if(!after && finalReply) {
                                const r=decoded(finalReply,false);
                                if(!r.ok) {let m='HTTP '+r.status;try {const j=await r.json();m=j.message||j.detail||m;}catch{} throw Error(m);}
                                if(!r.headers.get('content-type')?.includes('text/event-stream')) throw Error('原生解题未返回事件流。');
                                const bytes=new Uint8Array(await r.arrayBuffer()); if(bytes.length) ctrl.enqueue(bytes);
                                complete=true;
                            } else throw Error('事件流中断；请查看原任务。');
                            break;
                        }
                        await wait(150);
                    }
                    if(stopped&&!complete) throw new DOMException('请求已取消','AbortError');
                    ctrl.close();
                } catch(e) {try{ctrl.error(e);}catch{}}
                finally {signal.removeEventListener('abort',abort);}
            },
            cancel(){abort();}
        });
        if(signal.aborted) abort();
        return new Response(stream,{headers:{'content-type':'text/event-stream; charset=utf-8','x-mathbank-writer':'rust','x-mathbank-task-id':id,'cache-control':'no-store'}});
    }
    async function request(input, init) {
        let req = new Request(input, init);
        const url = new URL(req.url);
        if (url.origin !== location.origin) {
            if (!invoke || url.protocol === 'blob:' || url.protocol === 'data:') return http(req);
            throw new TypeError('桌面版只接受本地请求');
        }
        if (!/^\/(?:api\/|healthz$|static\/uploads\/)/.test(url.pathname)) return http(req);
        const { signal } = req;
        const aborted = () => new DOMException('请求已取消', 'AbortError');
        if (signal.aborted) throw aborted();
        let path = url.pathname + url.search;
        const lab=window.MathBankNativeLab;
        const native = window.__mathbankWriter === 'rust';
        const post = native && req.method === 'POST';
        const ai = post && /^\/api\/(?:ai\/(?:solve|draw_tikz|draw_tikz_from_image)|ocr|correct_tikz)$/.test(url.pathname);
        const classify = post && url.pathname === '/api/ai/classify';
        const aiSelect = post && url.pathname === '/api/paper/ai-select';
        const paper = invoke && native && url.pathname.startsWith('/api/paper/export/');
        let id, live=false, cancelled=false;
        const solve = window.__mathbankNativeOnly && req.method === 'POST' && url.pathname === '/api/ai/solve';
        if ((ai && !solve) || paper || classify || aiSelect) path = '/api/native-engine/' + path.slice(5);
        if(ai||classify||solve) {
            const form=await req.formData();id=form.get('client_request_id') || crypto.randomUUID();
            if(classify){
                if(!window.confirm('发送本题文字（包括文字答案和解析）到已配置的分类模型？不会传图或自动采纳，可能产生费用。')) throw aborted();
                form.set('request_id',id);form.set('approve_model_request','true');form.set('text_only','true');
            } else form.set('client_request_id',id);live=url.pathname==='/api/ai/solve' && form.get('stream')==='true';
            const headers=new Headers(req.headers);headers.delete('content-type');
            req=new Request(new URL(path,url),{method:req.method,body:form,headers,signal});
        }
        if(aiSelect){
            if(!window.confirm('将选题要求和本地筛选出的候选题文字发送给已配置的模型复核？不发送原图。选中题目会加入当前组卷，可能产生费用。'))throw aborted();
            const value=await req.json();id=crypto.randomUUID();value.request_id=id;value.allow_send_candidate_text=true;
            req=new Request(new URL(path,url),{method:req.method,headers:req.headers,signal,body:JSON.stringify(value)});
        }
        const remember = () => {
            if (id) lab?.remember?.(id, aiSelect ? 'ai_select' : url.pathname.split('/').pop());
        };
        if (!invoke) {
            if (signal.aborted) throw aborted();
            remember();
            return http(req);
        }
        const cancel=()=>{ if(!id||cancelled) return;cancelled=true;
            invoke('request',{payload:{path:'/api/native-engine/ai/tasks/'+id+'/cancel',method:'POST',body:'',headers:{}}}).catch(()=>{});
        };
        const body = req.body ? encode(new Uint8Array(await req.arrayBuffer())) : "";
        if (signal.aborted) throw aborted();
        const payload = { method: req.method, path, body,
            headers: Object.fromEntries(req.headers.entries()) };
        let onAbort;
        try {
            remember();
            const done = invoke('request', { payload });
            if(live) return liveSolve(id,done,signal,cancel);
            const reply = await Promise.race([done, new Promise((_, reject) => {
                onAbort = () => {cancel();reject(aborted());};
                signal.addEventListener('abort', onAbort, { once: true });
            })]);
            return decoded(reply, req.method === "HEAD");
        } finally {
            signal.removeEventListener('abort', onAbort);
        }
    }
    const style = document.createElement('style');
    style.textContent = window.__paperCss;
    document.head.appendChild(style);
    if (window.__qaEnabled === false) document.documentElement.classList.add('qa-disabled');
    const recoveryKey = 'mathbank_desktop_editor_recovery';
    let recoveryTimer;
    let recoveryWarning = false;
    function rememberEditor() {
        try {
            if (!window.isEditorModified?.()) {
                localStorage.removeItem(recoveryKey);
                return;
            }
            const draft = window.captureEditorDraft();
            draft.id = 'draft-recovered-' + Date.now();
            localStorage.setItem(recoveryKey, JSON.stringify(draft));
        } catch {
            if (!recoveryWarning) window.showToast?.('无法保留编辑恢复副本，请手动暂存草稿。', 'warning');
            recoveryWarning = true;
        }
    }
    function scheduleRecovery() {
        clearTimeout(recoveryTimer);
        recoveryTimer = setTimeout(rememberEditor, 350);
    }
    function recoverEditor() {
        try {
            const draft = JSON.parse(localStorage.getItem(recoveryKey) || 'null');
            if (!draft || !draft.isDraft || typeof draft.content !== 'string') return;
            const drafts = window.getLocalStorageDrafts();
            if (!drafts.some(item => item.id === draft.id)) {
                window.setLocalStorageDrafts([draft, ...drafts]);
            }
            localStorage.removeItem(recoveryKey);
            window.updateDraftCountBadge();
            window.showToast?.('已将上次未保存的编辑放入草稿箱。', 'info');
        } catch { window.showToast?.('恢复草稿失败，已保留原副本。', 'warning'); }
    }
    let closing = false;
    async function close(busy = false, explicit = false) {
        if (closing) return;
        closing = true;
        try {
            const changed = window.isEditorModified?.();
            let working = busy || window.MathBankDocumentQueue?.active();
            try {
                const response = await request('/api/desktop/busy');
                working = working || (await response.json()).busy;
            } catch { working = true; }
            if ((explicit || changed || working) && !window.confirm([
                changed ? '当前题目有未保存的修改。' : '',
                working ? '还有正在处理的任务，退出可能中断任务。' : '',
                '确定退出题库吗？'
            ].filter(Boolean).join('\n'))) return;
            clearTimeout(recoveryTimer);
            rememberEditor();
            await invoke('finish');
        } finally { closing = false; }
    }
    async function save(blob, name) {
        try {
            const body = encode(new Uint8Array(await blob.arrayBuffer()));
            const saved = await invoke('save_export', { name, body });
            if (saved) document.getElementById('desktopExports')?.removeAttribute('hidden');
            return saved;
        } catch (error) {
            window.showToast?.(String(error), 'error');
            return false;
        }
    }
    document.addEventListener('DOMContentLoaded', () => {
        recoverEditor();
        // A WebView anchor would navigate outside the embedded document.
        document.getElementById('libraryTransferDownload')?.addEventListener('click', async event => {
            event.preventDefault();
            const path = new URL(event.currentTarget.href).pathname;
            const match = /^\/api\/library-transfer\/tasks\/([0-9a-f-]{36})\/download$/i.exec(path);
            if (!match) return;
            try {
                if (window.__mathbankWriter === 'rust') {
                    if (await invoke('save_transfer', { id: match[1] }))
                        document.getElementById('desktopExports')?.removeAttribute('hidden');
                } else {
                    const reply = await request(path);
                    if (!reply.ok) throw Error('无法下载分享包');
                    await save(await reply.blob(), 'MathBank.zip');
                }
            } catch (error) { window.showToast?.(String(error), 'error'); }
        });
        for (const type of ['input', 'change', 'click']) document.addEventListener(type, scheduleRecovery, true);
        window.addEventListener('mathbank-question-mutated', scheduleRecovery);
        window.addEventListener('pagehide', rememberEditor);
        const shutdown = document.querySelector('[onclick*="confirmShutdown"]');
        if (!shutdown) return;
        const button = document.createElement('button');
        button.hidden = true;
        button.id = 'desktopExports';
        button.type = 'button';
        button.className = 'p-2 text-slate-500 hover:text-brand-600';
        button.dataset.tooltip = '打开导出目录';
        button.setAttribute('aria-label', '打开导出目录');
        button.innerHTML = '<i class="fa-solid fa-folder-open"></i>';
        button.onclick = () => invoke('open_exports').catch(e => window.showToast?.(String(e), 'error'));
        shutdown.before(button);
    });
    async function previewPdf(blob, target) {
        const body = encode(new Uint8Array(await blob.arrayBuffer()));
        await invoke('preview_pdf', { target, body });
    }
    window.MathBankClient = Object.freeze({ desktop: true, fetch: request, close, save, previewPdf });
})();
