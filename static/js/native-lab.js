// Included by the desktop build only. All previews are opt-in and stay in the isolated lab.
(() => {
    'use strict';
    if (window.__mathbankWriter !== 'rust' ||
        !(window.MathBankClient?.desktop || window.__mathbankNativeOnly)) return;
    const options = { ai: false, paper: false, classify:false, localSelect:false, aiSelect:false };
    const el = (tag, text, cls) => {
        const node = document.createElement(tag);
        if (text) node.textContent = text;
        if (cls) node.className = cls;
        return node;
    };
    const form = obj => {
        const data = new FormData();
        Object.entries(obj).forEach(([key, value]) => data.append(key, value));
        return { method: 'POST', body: data };
    };
    async function get(path, init) {
        const res = await (window.MathBankClient.desktop
            ? window.MathBankClient.fetch(path, init) : window.fetch(path, init));
        const data = await res.json();
        if (!res.ok) throw Error(data.message || data.detail || ('HTTP ' + res.status));
        return data;
    }
    function base64(bytes) {
        let binary = '';
        for (let i=0;i<bytes.length;i+=32768) binary += String.fromCharCode(...bytes.subarray(i,i+32768));
        return btoa(binary);
    }
    // Receipts are identifiers, not provider payloads. Keep the last 12 for
    // this isolated WebView profile so a lost reply never requires a resubmit.
    const receiptKey='mathbank_native_ai_receipts_v1';
    function receipts(){
        try{const items=JSON.parse(localStorage.getItem(receiptKey)||'[]');return Array.isArray(items)?items.filter(x=>x&&/^[a-f0-9-]{36}$/i.test(x.id)).slice(0,12):[];}catch{return [];}
    }
    function remember(id,kind){
        if(!/^[a-f0-9-]{36}$/i.test(id))return;
        try{const safe=String(kind).replace(/[^a-z_]/g,'').slice(0,40);
            localStorage.setItem(receiptKey,JSON.stringify([{id,kind:safe,at:Date.now()},...receipts().filter(x=>x.id!==id)].slice(0,12)));
            window.dispatchEvent(new Event('native-ai-receipts'));
        }catch{}
    }
    function recovery(lab) {
        const box=el('details','', 'mt-2');const body=el('div');
        box.append(el('summary','查看最近的原生模型任务（不重发）'),body);
        const refresh=()=>{body.replaceChildren();const rows=receipts();
            if(!rows.length)body.append(el('p','没有已记录的模型请求。'));
            for(const item of rows){
                const row=el('div','','py-1');const text=el('span',item.kind+' · '+item.id+' ');
                const status=el('span');status.setAttribute('role','status');
                const look=el('button','查状态','glass-btn px-2');look.type='button';
                const stop=el('button','取消处理','glass-btn px-2');stop.type='button';
                async function query(cancel){
                    look.disabled=stop.disabled=true;
                    try{const r=await get('/api/native-engine/ai/tasks/'+item.id+(cancel?'/cancel':'/status'),{method:cancel?'POST':'GET'});
                        const names={queued:'等待中',running:'正在处理',dispatching:'已登记发送',succeeded:'已完成',failed:'已失败',rejected:'未完成',unknown:'结果未知，不会重发',cancelled:'取消处理',cancelling:'正在取消'};
                        status.textContent=names[r.status]||r.status||'状态未知';
                    }catch(e){status.textContent=String(e.message||e)+'；不要重复提交。';}
                    finally{look.disabled=stop.disabled=false;}
                }
                look.onclick=()=>query(false);stop.onclick=()=>{if(window.confirm('仅取消这个本地处理任务？已经发送给供应商的请求可能仍会计费。'))query(true);};
                row.append(text,look,stop,status);body.append(row);
            }
        };refresh();window.addEventListener('native-ai-receipts',refresh);lab.append(box);
    }
    function standardsPanel(lab) {
        const d=el('details','','py-2');d.append(el('summary','可选：按指定课标摘录复核已选试题'));
        d.append(el('p','先完成一次原生模型选题。可以查看本地摘录，只有点“发送复核”才会把选中题目的文字和勾选的摘录送到模型。不会更改试卷。'));
        const task=el('input');task.placeholder='上次成功的原生模型选题任务 UUID';task.setAttribute('aria-label','已选题任务 UUID');
        const load=el('button','查看本地摘录','glass-btn px-2');load.type='button';
        const send=el('button','发送复核','glass-btn px-2');send.type='button';
        const box=el('div','','max-h-48 overflow-auto');const msg=el('pre','','whitespace-pre-wrap');msg.setAttribute('role','status');
        const save=el('button','保存复核依据（JSON）','glass-btn px-2');save.type='button';save.hidden=true;
        let catalog, last, signature='', requestId='';
        save.onclick=()=>{if(last)window.MathBankClient.save(new Blob([JSON.stringify(last,null,2)],{type:'application/json'}),'课标复核依据.json');};
        const sync=()=>{const r=receipts().find(row=>row.kind==='ai_select');if(r&&!task.value)task.value=r.id;};
        sync();window.addEventListener('native-ai-receipts',sync);
        load.onclick=async()=>{load.disabled=true;try{
            catalog=await get('/api/native-engine/paper/standards');box.replaceChildren();
            for(const e of catalog.entries||[]){
                const label=el('label','','block');const cb=el('input');cb.type='checkbox';cb.value=e.id;
                label.append(cb,document.createTextNode(' '+(e.document||'')+' '+e.heading+' '+(e.book_pages||'')+' · '+e.text));box.append(label);
            }msg.textContent=(catalog.entries||[]).length+' 条本地摘录；未发送模型请求。';
        }catch(e){msg.textContent=String(e.message||e);}finally{load.disabled=false;}};
        send.onclick=async()=>{
            const ids=[...box.querySelectorAll('input:checked')].map(n=>n.value);
            if(!catalog||ids.length<1||ids.length>16||!/^[0-9a-f-]{36}$/i.test(task.value.trim())){msg.textContent='请填写原生模型选题任务号，并勾选 1 至 16 条课标摘录。';return;}
            if(!window.confirm('发送该次已选题的文字和 '+ids.length+' 条选中的课标摘录作另一次模型复核？可能产生费用，本次不会自动改动试卷。'))return;
            const sig=JSON.stringify([task.value.trim(),ids,catalog.catalog_sha256]);
            if(sig!==signature){requestId=crypto.randomUUID();signature=sig;}
            remember(requestId,'standards_review');send.disabled=true;save.hidden=true;
            try{last=await get('/api/native-engine/paper/standards-review',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({selection_task_id:task.value.trim(),request_id:requestId,reference_ids:ids,catalog_sha256:catalog.catalog_sha256,allow_send_standards_review:true})});
                msg.textContent=(last.status==='review_required'?'需人工复核。':'')+'已返回 '+(last.alignments?.length||0)+' 条有文字依据的建议，未覆盖 '+(last.unmatched_ids?.length||0)+' 题，拒绝 '+(last.rejected?.length||0)+' 项。'+(last.warnings||[]).join('；');save.hidden=false;
            }catch(e){msg.textContent=String(e.message||e)+'；不会自动重发。';}finally{send.disabled=false;}
        };d.append(task,load,box,send,msg,save);lab.append(d);
    }
    function controls() {
        const settings = document.getElementById('settings-tab-api');
        if (!settings) return;
        const lab = el('fieldset', '', 'import-config-card p-3 space-y-2 text-xs');
        lab.append(el('legend', '隔离试用库 · 原生引擎'));
        for (const [key, title] of [['ai','用 Rust 试用解题、单题 OCR 与手动 TikZ（含图像的复核和校正须人工确认；模型可能计费）'],['classify','文字分类建议（只发送文字；不会审查插图，不自动写入）'],['localSelect','用本地规则筛选组卷候选（不调用 AI）'],['aiSelect','用模型复核本地组卷候选（文字模式，需逐次确认）'],['paper','用 Rust 试用试卷导出（高级版式仍需核对）']]) {
            const label = el('label', '', 'block'); const b = el('input'); b.type = 'checkbox';
            b.id='nativeLab'+(key[0].toUpperCase()+key.slice(1)); b.checked = options[key];
            b.addEventListener('change', () => {
                options[key] = b.checked;
                const other=key==='aiSelect'?'localSelect':key==='localSelect'?'aiSelect':null;
                if(other&&b.checked){options[other]=false;const node=document.getElementById('nativeLab'+other[0].toUpperCase()+other.slice(1));if(node)node.checked=false;}
            });
            label.append(b, document.createTextNode(' '+title)); lab.append(label);
        }
        lab.append(el('p','仅在本次打开期间有效。不会自动重试，也不会在失败后切换引擎重发。'));
        recovery(lab);standardsPanel(lab);settings.prepend(lab);
    }
    function ocrSourcePanel() {
        if (!window.__mathbankNativeOnly) return;
        const pane = document.getElementById('importInputPane');
        if (!pane) return;
        const panel = el('details', '', 'import-config-card shrink-0 space-y-2 p-3 text-xs');
        panel.id = 'nativeOcrSourceReview';
        const picker = el('input');
        picker.type = 'file';
        picker.accept = '.png,.jpg,.jpeg,image/png,image/jpeg';
        picker.setAttribute('aria-label', '待核对的原图');
        const preview = el('img', '', 'max-h-72 max-w-full object-contain');
        preview.alt = '所选原图';
        preview.hidden = true;
        const status = el('p', '', 'break-words');
        status.setAttribute('role', 'status');
        const button = (text, fn) => {
            const node = el('button', text, 'glass-btn mr-2 px-2 py-1');
            node.type = 'button';
            node.onclick = fn;
            return node;
        };
        let pictureUrl, review, busy = false;
        const check = button('核对原图（不保留）', () => run(false));
        const keep = button('保留逐字节原图', () => run(true));
        const retrieve = button('另存保留的原图', download);
        const labels = () => {
            check.disabled = busy || !picker.files[0];
            keep.disabled = retrieve.disabled = busy;
            keep.hidden = !review || review.original_retained;
            retrieve.hidden = !review?.original_retained;
        };
        const reset = () => {
            if (pictureUrl) URL.revokeObjectURL(pictureUrl);
            pictureUrl = review = undefined;
            preview.removeAttribute('src');
            preview.hidden = true;
            status.textContent = '';
            labels();
        };
        picker.onchange = reset;
        async function run(retain) {
            const file = picker.files[0];
            const expected = review?.source_sha256;
            if (!file || busy || (retain && !expected)) return;
            if (retain && !window.confirm('在当前试用库保留这张原图的完整字节，供之后另存？不会识字、发送给模型或写入题库。')) return;
            if (!retain) reset();
            busy = true;
            labels();
            try {
                const candidate = await get('/api/import/ocr-source', form(retain
                    ? {file, retain_original: 'true', expected_source_sha256: expected}
                    : {file}));
                if (picker.files[0] !== file) return;
                if (candidate.recognized !== false || candidate.purpose !== 'ocr_source_preflight'
                    || !/^[0-9a-f]{64}$/.test(candidate.source_sha256)
                    || !['png', 'jpg'].includes(candidate.format)) throw Error('原图核对回执不完整。');
                review = candidate;
                status.textContent = '已核验 ' + candidate.format.toUpperCase() + ' · ' +
                    candidate.width + ' × ' + candidate.height + '；' +
                    (candidate.original_retained ? '原图已按完整字节保留。' : '未写入文件。') +
                    '未识字或复原公式。SHA-256：' + candidate.source_sha256;
                if (!pictureUrl) {
                    const type = candidate.format === 'png' ? 'image/png' : 'image/jpeg';
                    pictureUrl = URL.createObjectURL(new Blob([file], {type}));
                    preview.src = pictureUrl;
                    preview.hidden = false;
                }
            } catch (e) {
                if (picker.files[0] === file) status.textContent = String(e.message || e);
            } finally {
                busy = false;
                labels();
            }
        }
        async function download() {
            const saved = review;
            const expected = saved ? '/api/import/ocr-source/' + saved.source_sha256 : '';
            if (busy || !saved?.original_retained || saved.source_url !== expected) return;
            busy = true;
            labels();
            try {
                const res = await window.MathBankClient.fetch(expected);
                if (!res.ok) throw Error('无法读取已保留的原图。');
                if (review !== saved) return;
                await window.MathBankClient.save(await res.blob(), 'OCR-原图.' + saved.format);
            } catch (e) {
                if (review === saved) status.textContent = String(e.message || e);
            } finally {
                busy = false;
                labels();
            }
        }
        panel.append(el('summary', 'OCR 原图本地核对（不识字）', 'font-semibold cursor-pointer'),
            el('p', '只读静态 PNG/JPEG，人工看图核对；不自动识字、裁切或入库。保留完整原件需要单独确认。'),
            picker, check, keep, retrieve, status, preview);
        pane.prepend(panel);
        labels();
    }
    async function historicProjects() {
        if (!window.__mathbankNativeOnly) return;
        const pane = document.getElementById('importInputPane');
        if (!pane) return;
        const caps = await get('/api/native-capabilities');
        if (caps.legacy_document_project_source_read !== true) return;
        const panel = el('details', '', 'import-config-card shrink-0 space-y-2 p-3 text-xs');
        panel.id = 'nativeHistoricProjectRecovery';
        const rows = el('div', '', 'space-y-2');
        const detail = el('div', '', 'space-y-2');
        const status = el('p', '', 'break-words');
        status.setAttribute('role', 'status');
        const summary = el('summary', '历史 PDF 工程（只读找回）', 'font-semibold cursor-pointer');
        const refresh = el('button', '刷新历史工程', 'glass-btn px-2 py-1');
        refresh.type = 'button';
        let listed = false;
        let sequence = 0;
        const base = id => '/api/document-projects/' + encodeURIComponent(id);
        const button = (text, run) => {
            const b = el('button', text, 'glass-btn px-2 py-1');
            b.type = 'button';
            b.onclick = async () => {
                b.disabled = true;
                try { await run(); }
                catch (error) { status.textContent = String(error.message || error); }
                finally { b.disabled = false; }
            };
            return b;
        };
        async function open(id) {
            const request = ++sequence;
            detail.replaceChildren();
            status.textContent = '正在读取历史校对稿…';
            const value = await get(base(id));
            if (request !== sequence) return;
            if (value.read_only !== true || !value.draft) throw Error('未返回可核验的只读校对稿。');
            const draft = value.draft;
            const cards = Array.isArray(draft.questions) ? draft.questions : [];
            const pages = Array.isArray(draft.page_edits) ? draft.page_edits : [];
            const label = value.draft_origin === 'saved' ? '手动保存的校对稿' :
                value.draft_origin === 'baseline' ? '当时的基准稿' : '无历史稿件';
            const description = el('p', label + ' · ' + cards.length + ' 道题 · ' + pages.length + ' 页逐页稿');
            const excerpts = cards.slice(0, 8).map((q, idx) => {
                const answer = String(q.answer_markdown || '').slice(0, 1600);
                return '题 ' + (idx + 1) + '\n' + String(q.content || '').slice(0, 1600) +
                    (answer ? '\n答案与解析：' + answer : '');
            });
            for (const pg of pages.slice(0, 8)) {
                excerpts.push('页 ' + String(pg.page_number || '') + '\n' + String(pg.markdown || '').slice(0, 1600));
            }
            const text = el('pre', excerpts.join('\n\n'), 'max-h-80 overflow-auto whitespace-pre-wrap break-words');
            detail.append(description, text,
                button('保存 PDF 原件', async () => {
                    const response = await window.fetch(base(id) + '/source');
                    if (!response.ok) throw Error('暂时无法读回已校验的 PDF 原件。');
                    await window.MathBankClient.save(await response.blob(), String(value.filename || 'document.pdf'));
                }),
                button('保存只读核对稿（JSON）', () => window.MathBankClient.save(
                    new Blob([JSON.stringify(value, null, 2)], {type:'application/json'}), '历史PDF工程只读稿.json'
                )));
            status.textContent = '只显示核对摘要；可保存全部已核验字段，不包含旧任务或完整项目归档。未修改原工程、当前草稿或题库。';
        }
        async function load() {
            ++sequence;
            rows.replaceChildren();
            detail.replaceChildren();
            status.textContent = '正在读取历史工程列表…';
            const result = await get('/api/document-projects');
            const projects = (Array.isArray(result.projects) ? result.projects : []).filter(p =>
                /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(p.project_id));
            for (const project of projects) {
                const row = el('div', '', 'py-1 break-words');
                row.append(el('span', String(project.title || project.filename || '未命名 PDF') + '　'),
                    button('查看只读稿', () => open(project.project_id)));
                rows.append(row);
            }
            listed = true;
            status.textContent = projects.length ? '选择要找回的工程。' : '没有可安全读取的历史 PDF 工程。';
        }
        refresh.onclick = async () => {
            refresh.disabled = true;
            try { await load(); }
            catch (error) { status.textContent = String(error.message || error); }
            finally { refresh.disabled = false; }
        };
        panel.addEventListener('toggle', () => {
            if (panel.open && !listed && !refresh.disabled) refresh.click();
        });
        panel.append(summary, el('p', '查看当时保存的题卡和逐页稿，或保存原件。不会续期、续跑或入库。'),
            refresh, status, rows, detail);
        pane.append(panel);
    }
    function previewPanel() {
        const pane = document.getElementById('importInputPane'); if (!pane) return;
        const d=el('details','','import-config-card p-3 space-y-2 text-xs');
        d.id='nativeDocumentPreview';
        d.append(el('summary','本地读取原件（不调用 AI）','font-semibold cursor-pointer'));
        d.append(el('p','保留原件，生成核对用预览；不会覆盖当前草稿或写入题库。PDF 扫描页和无法还原的公式可能仍需人工核对。'));
        const file=el('input'); file.type='file';file.accept='.md,.tex,.docx,.pdf';file.setAttribute('aria-label','待核对的本地文件');
        const sideLabel=el('label','Markdown / TeX 配图（可选；开始读取时会复制到试用库）','block');
        const sides=el('input');sides.type='file';sides.multiple=true;sides.accept='image/png,image/jpeg,image/webp,image/gif';sideLabel.append(sides);
        const action=el('button','读取并核对','glass-btn px-3 py-2');action.type='button';
        const out=el('pre','','whitespace-pre-wrap break-words max-h-60 overflow-auto');
        const primaryName=el('p','','break-words text-slate-600 dark:text-slate-300');primaryName.hidden=true;
        out.setAttribute('role','status');const dl=el('button','保存完整核对结果（JSON）','glass-btn px-3 py-2');dl.type='button';dl.hidden=true;
        const cards=el('button','送入题卡审查（不入库）','glass-btn px-3 py-2');cards.type='button';cards.hidden=true;
        cards.onclick=()=>{
            const qs=result?.draft?.questions;if(!qs?.length) return;
            if(window.blockImportResetWhileSaving?.())return;
            if(wordContext&&!isCurrentWord(wordContext))return;
            if(!window.confirm('用这些草稿打开题卡审查？当前未入库的审查列表会被替换，不会自动保存到题库。')) return;
            if(wordContext){
                window.MathBankDocumentImportSession?.prepareNewImport?.();
                window.beginDocumentImportTask?.({skipCancellation:true});
                cards.hidden=true;
            }
            window.replaceParsedQuestions(qs);
            window.renderParsedQuestionsList(qs);
            window.renderSourceIntegrityReport?.(result.draft.tex_diagnostics||null);
            document.getElementById('importPlaceholder')?.classList.add('hidden');
            document.getElementById('importLoadingState')?.classList.add('hidden');
            document.getElementById('parsedQuestionsWrapper')?.classList.remove('hidden');
        };
        let result, trackedFile, lastTranscription, splitInputs, wordContext;
        const isCurrentWord = ctx => ctx && wordContext===ctx && ctx.file===
            (ctx.fromMain ? window.currentDocxFile : file.files[0]);
        const prepareWord=el('button','把支持的 Word 原文整理为待审题卡','glass-btn px-2');prepareWord.type='button';prepareWord.hidden=true;
        prepareWord.onclick=async()=>{
            const ctx=wordContext;
            if(!isCurrentWord(ctx)||!result?.extraction||action.disabled||window.blockImportResetWhileSaving?.())return;
            if(!window.confirm('从原始 Word 内容整理题卡，并将确切对应的图复制至隔离试用库？无法忠实还原的材料会留待核对，不会自动保存题目。'))return;
            prepareWord.disabled=true;file.disabled=action.disabled=true;
            try{const reply=await get('/api/import/word-draft',form({file:ctx.file,prepare_review:'true',copy_images:'true',paper_title:ctx.title,expected_source_sha256:result.extraction.source_sha256}));
                if(!isCurrentWord(ctx))return;
                if(reply.status==='success'&&reply.draft?.questions?.length){result.draft=reply.draft;prepareWord.hidden=true;cards.hidden=false;out.textContent='已准备 '+reply.draft.questions.length+' 张待审题卡。仍需逐题核对并另行确认入库。';}
                else {cards.hidden=true;out.textContent=reply.message||'原 Word 尚有不可自动还原的内容；请核对原件。';}
            }catch(e){if(isCurrentWord(ctx))out.textContent=String(e.message||e);}finally{prepareWord.disabled=false;file.disabled=action.disabled=false;}
        };
        const modelBox=el('details','','import-config-card p-3 space-y-2 text-xs');
        modelBox.append(el('summary','可选：模型复核（会发送数据，分步确认）','font-semibold cursor-pointer'));
        modelBox.append(el('p','先在上方完成本地读取。转录或复核只发送选中的 PDF 页，文字分题会发送整份 Markdown/TeX 原文（含注释）及分题片段；不发送图片文件。不会自动执行后续步骤或保存入库。'));
        const pageLabel=el('label','PDF 页码：');const pn=el('input');pn.type='number';pn.min='1';pn.value='1';pn.step='1';pageLabel.append(pn);modelBox.append(pageLabel);
        const mb=el('div','','space-x-2');const message=el('pre','','whitespace-pre-wrap break-words');message.setAttribute('role','status');
        const scopeLabel=el('label','找回 PDF 页码（例 1,3,4）：'); const scope=el('input');scope.type='text';scope.maxLength=150;scope.placeholder='1,3,4';scopeLabel.append(scope);modelBox.append(scopeLabel);
        const seen=el('button','保存本次完整回执（JSON）','glass-btn px-2');seen.type='button';seen.hidden=true;let lastReview;
        seen.onclick=()=>{if(lastReview)window.MathBankClient.save(new Blob([JSON.stringify(lastReview,null,2)],{type:'application/json'}),'模型复核回执.json');};
        for(const [op,label] of [['transcribe','转录所选页'],['verify','核对转录与原图'],['source','按原文复核分题'],['status','查看这些页的历史回执（不发模型）']]){
            const b=el('button',label,'glass-btn px-2 py-1');b.type='button';mb.append(b);
            b.onclick=async()=>{
                if(!result||!trackedFile||trackedFile!==file.files[0]){message.textContent='请先在本地读取当前文件。';return;}
                const index=Number(pn.value)-1;
                if(op==='source'&&!splitInputs){message.textContent='这项操作只适用于已预览的 Markdown / TeX。';return;}
                if(op!=='source'&&(!trackedFile.name.toLowerCase().endsWith('.pdf')||!Number.isInteger(index)||index<0)){message.textContent='请选择 PDF 和有效页码。';return;}
                if(op==='verify'&&(!lastTranscription||lastTranscription.index!==index)){message.textContent='请先转录本页，再单独复核。';return;}
                let indices;
                if(op==='status'){
                    const values=(scope.value||pn.value).split(/[,，]/).map(v=>v.trim());
                    if(values.length>32||values.some(v=>!/^[1-9][0-9]{0,5}$/.test(v))){message.textContent='请用逗号分隔 1 至 32 个正整数页码。';return;}
                    indices=values.map(v=>Number(v)-1);if(indices.some((v,i)=>i>0&&v<=indices[i-1])){message.textContent='页码请由小到大输入且不重复。';return;}
                }
                if(op!=='status'&&!window.confirm(op==='source'?'发送整份 Markdown/TeX 原文（含注释）及分题片段到已配置模型？不发送图片文件，可能计费，不会自动入库。':'发送第 '+(index+1)+' 页'+(op==='verify'?'的原图、候选裁图及转录稿':'的原图')+'到已配置模型？本步骤可能计费，不会自动执行下一步。'))return;
                const buttons=[...mb.querySelectorAll('button'),action,file,sides,pn];buttons.forEach(n=>n.disabled=true);message.textContent='等待本次独立请求…';
                try{
                    let r;
                    if(op==='source'){
                        if(!splitInputs.request_id)splitInputs.request_id=crypto.randomUUID();remember(splitInputs.request_id,'parse_paper');
                        r=await get('/api/native-engine/ai/parse-paper',form({...splitInputs,approve_model_request:'true'}));
                    }else{
                        const pdf_base64=base64(new Uint8Array(await trackedFile.arrayBuffer()));
                        const args=op==='status'?{operation:op,pdf_base64,page_indices:indices}:{operation:op,approve_model_request:true,page_index:index,pdf_base64};
                        if(op==='verify')args.transcription_id=lastTranscription.id;
                        r=await get('/api/native/pdf-review',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(args)});
                        if(op==='transcribe'&&r.status==='success'&&r.transcription_id) lastTranscription={id:r.transcription_id,index};
                    }
                    lastReview=r;seen.hidden=false;
                    message.textContent=op==='status'?'页回执：'+(r.pages||[]).map(p=>(p.page_index+1)+'：'+(p.state||p.status)).join('；')+'。未执行模型请求或合并跨页题目。':'状态：'+r.status+'。'+(r.code||r.message||'请核对完整回执，不会自动入库。');
                }catch(e){message.textContent=String(e.message||e)+'。不会自动重发。';}finally{buttons.forEach(n=>n.disabled=false);}
            };
        }
        modelBox.append(mb,message,seen);
        dl.onclick=()=>{if(result)window.MathBankClient.save(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}),'本地原件核对.json');};
        function clearPreview(){
            wordContext=null;trackedFile=null;result=null;lastTranscription=null;splitInputs=null;lastReview=null;
            dl.hidden=cards.hidden=prepareWord.hidden=seen.hidden=primaryName.hidden=true;
            message.textContent=out.textContent=primaryName.textContent='';
        }
        const run=async(mainWord)=>{
            if(action.disabled){window.showToast?.('正在处理当前原件，请稍候。','info');return;}
            clearPreview();
            if(mainWord){
                wordContext=mainWord;d.open=true;d.scrollIntoView({block:'nearest'});
                primaryName.textContent='来自「上传试卷文件」：'+mainWord.file.name;primaryName.hidden=false;
            }
            out.textContent='正在本地读取…';action.disabled=true;file.disabled=true;
            try {
                const f=mainWord?.file||file.files[0]; if(!f) throw Error('先选择一份文件。');
                if(f.size>16*1024*1024) throw Error('单份核对预览最多 16 MiB；原件未更改。');
                if(!mainWord && sides.files.length && !/\.(md|tex)$/i.test(f.name)) throw Error('配图只适用于独立的 Markdown 或 TeX 原件。');
                if(!mainWord && sides.files.length>20) throw Error('每次最多选择 20 张配图。');
                const ext=f.name.toLowerCase().split('.').pop();
                if(['md','tex'].includes(ext)) {
                    const fmt=ext==='tex'?'tex':'markdown';
                    const src=await get('/api/upload/'+fmt+'-source',form({file:f}));
                    let mapping={};
                    if(sides.files.length){
                        const selected=[...sides.files], names=new Set(selected.map(img=>img.name));
                        if(names.size!==selected.length) throw Error('配图文件名重复，请区分后重选。');
                        if(selected.reduce((n,img)=>n+img.size,0)>48*1024*1024) throw Error('所选配图太大，请分开处理。');
                        const imgs=new FormData();selected.forEach(img=>imgs.append('files',img));
                        mapping=(await get('/api/upload/batch',{method:'POST',body:imgs})).mapping;
                    }
                    splitInputs={latex_content:src.source,source_format:fmt,paper_title:src.title||f.name,generate_answers:'false',image_mapping_json:JSON.stringify(mapping)};
                    let draft;
                    try{draft=await get('/api/import/source-draft',form(splitInputs));}
                    catch(e){draft={status:'review_required',questions:[],message:String(e.message||e)};splitInputs=null;}
                    result={source:src,draft}; const qs=Array.isArray(draft.questions)?draft.questions:[];
                    cards.hidden=!qs.length;out.textContent=(draft.message?draft.message+'；':'')+qs.length+' 张待核对题卡；原文随完整结果保留。'+'\n'+qs.slice(0,5).map(q=>q.content||'').join('\n\n').slice(0,4000);
                } else if(ext==='docx') {
                    const v=await get('/api/import/word-source',form({file:f}));
                    if(mainWord&&!isCurrentWord(mainWord))return;
                    wordContext=mainWord||{file:f,title:f.name,fromMain:false};
                    const e=v.extraction||{};result=v;prepareWord.hidden=false;
                    out.textContent='Word 原件：'+(e.blocks?.length||0)+' 个内容块，'+(e.assets?.length||0)+' 份媒体/对象，'+(e.reviews?.length||0)+' 项待核对。\n'+String(e.markdown||'').slice(0,4000);
                } else if(ext==='pdf') {
                    const v=await get('/api/native/pdf',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({operation:'split',pdf_base64:base64(new Uint8Array(await f.arrayBuffer()))})});result=v;
                    out.textContent='PDF：'+(v.pages?.length||0)+' 页已处理，'+(v.questions?.length||0)+' 张候选题卡，'+(v.failures?.length||0)+' 项待核对。\n'+(v.questions||[]).slice(0,5).map(q=>q.content||q.text||'').join('\n\n').slice(0,4000);
                } else throw Error('请选择 Markdown、TeX、DOCX 或 PDF 文件。');
                trackedFile=f;dl.hidden=false;
            } catch(e) {if(!mainWord||isCurrentWord(mainWord))out.textContent=String(e.message||e); }finally {action.disabled=false;file.disabled=false;}
        };
        action.onclick=()=>run();file.onchange=sides.onchange=clearPreview;
        d.append(file,sideLabel,action,primaryName,out,dl,prepareWord,cards);pane.prepend(d,modelBox);
        return {
            readSelectedWord:(file,title)=>run({file,title,fromMain:true}),
            clearSelectedWord:()=>{if(wordContext?.fromMain)clearPreview();}
        };
    }
    let wordInput;
    window.MathBankNativeLab=Object.freeze({enabled:key=>!!options[key],remember,
        readSelectedWord:(file,title)=>wordInput?.readSelectedWord(file,title),
        clearSelectedWord:()=>wordInput?.clearSelectedWord()
    });
    document.addEventListener('DOMContentLoaded',()=>{
        const about = document.getElementById('settings-tab-about');
        if (window.__mathbankNativeOnly && about) {
            const notice=el('p','不启动 Python。旧版 Word/PDF 批量任务、图片分类和部分 OCR 流程尚未兼容。可在导入中心使用“本地读取原件”，不会覆盖旧库或自动重发。',
                'text-xs leading-relaxed text-slate-600 dark:text-slate-300');
            notice.id='nativeCompatibilityNote';
            about.append(notice);
        }
        controls();wordInput=previewPanel();ocrSourcePanel();
        historicProjects().catch(()=>{}); // Optional panel; no capability means normal workspace only.
    });
})();
