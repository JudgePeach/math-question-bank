// Compiled exclusively into the validation build, with a separate marker.
window.addEventListener('load', async () => {
    let stage = 'boot';
    function step(name) {
        stage = name;
        document.title = 'mathbank-lab:stage-' + name;
    }
    function assert(ok) { if (!ok) throw Error(stage); }
    async function api(path, init, native = false) {
        const res = await fetch(path, init);
        assert(res.ok);
        if (native) assert(res.headers.get('x-mathbank-reader') === 'rust');
        if (window.__mathbankWriter === 'rust' && init?.method && /^\/api\/(?:questions(?:\/\d+)?|paper\/save)$/.test(path))
            assert(res.headers.get('x-mathbank-writer') === 'rust');
        return res.json();
    }
    const form = (values, method = 'POST') => {
        const body = new FormData();
        Object.entries(values).forEach(([key, value]) => body.append(key, value));
        return { method, body };
    };
    const json = value => ({method: 'POST', headers: {'Content-Type':'application/json'}, body:JSON.stringify(value)});
    try {
        step('desktop');
        assert(window.MathBankClient?.desktop && window.PaperStore && window.katex);
        step('health');
        const [health, version] = await Promise.all([api('/healthz'),api('/api/version')]);
        assert(health.ready && version.current_version === '3.1.1');
        assert((await api('/api/desktop/busy')).busy === false);
        step('image');
        const picture = new Image();
        picture.src = '/static/uploads/0123456789abcdef0123456789abcdef.png';
        await picture.decode();
        assert(picture.naturalWidth === 37 && picture.naturalHeight === 19);
        if (window.__mathbankWriter === 'rust') {
            step('native-offline-preview');
            const choices = document.querySelector('#nativeDocumentPreview');
            assert(choices && window.MathBankNativeLab && !window.MathBankNativeLab.enabled('ai'));
            const sourceFile=new File(['# 试卷\n\n1. 计算 $x+1$。\n\n2. 求 $x^2$。'],'原件.md',{type:'text/markdown'});
            const transfer=new DataTransfer();transfer.items.add(sourceFile);
            const input=choices.querySelector('input[type=file]');input.files=transfer.files;
            input.dispatchEvent(new Event('change',{bubbles:true}));choices.querySelector('button').click();
            for(let n=0;n<100 && choices.querySelector('button').disabled;n++) await new Promise(ok=>setTimeout(ok,60));
            assert(choices.querySelector('pre').textContent.includes('2 张待核对题卡'));
            assert(choices.querySelector('pre').textContent.includes('$x+1$'));
            step('native-word-file');
            const docBytes=Uint8Array.from(atob("UEsDBBQAAAAIAEyvk12ioZohgwAAAKEAAAARAAAAd29yZC9kb2N1bWVudC54bWyzKbdKyU8uzU3NK1GoyM3JK7Yqt1XKKCkpsNLXL07OSM1NLNbLL0jNA8ql5RflJpYAuUXp+uX5RSkFRfnJqcXFmXnpuTn6RgYGZvq5iZl5SnY25VZJ+SmVILoARBSBiBI7Qz2FZxubXs5d9Hz5+scNTTb6IEEQWQQmC8AkRKM+wlF2AFBLAQIUABQAAAAIAEyvk12ioZohgwAAAKEAAAARAAAAAAAAAAAAAACAAQAAAAB3b3JkL2RvY3VtZW50LnhtbFBLBQYAAAAAAQABAD8AAACyAAAAAAA="),c=>c.charCodeAt(0));
            const dt=new DataTransfer();dt.items.add(new File([docBytes],'桌面小题.docx'));input.files=dt.files;
            input.dispatchEvent(new Event('change',{bubbles:true}));choices.querySelector('button').click();
            for(let n=0;n<100&&choices.querySelector('button').disabled;n++) await new Promise(ok=>setTimeout(ok,60));
            assert(choices.querySelector('pre').textContent.includes('1. 求面积。'));
            step('native-reference-catalog');
            const catalog=await api('/api/native-engine/paper/standards',{},true);
            assert(catalog.catalog_sha256?.length===64&&catalog.entries?.length>100);
            const references=await api('/api/paper/reference-exams',{},true);assert(Array.isArray(references.data));
            step('native-upload');
            const source = await fetch(picture.src);
            assert(source.headers.get('x-mathbank-reader') === 'rust');
            const png = await source.blob();
            const response = await fetch('/api/upload', form({file:new File([png], '测试.jpg')}));
            assert(response.ok && response.headers.get('x-mathbank-writer') === 'rust');
            const image = await response.json();
            assert(image.filename === '测试.jpg' && image.file_path.endsWith('.png'));
            const stored = new Image();
            stored.src = image.file_path;
            await stored.decode();
            assert(stored.naturalWidth === 37 && stored.naturalHeight === 19);
            const batch = new FormData();
            for (const name of ['一.png','二.png']) batch.append('files', png, name);
            const pair = await api('/api/upload/batch',{method:'POST',body:batch});
            assert(pair.mapping['一.png'] && pair.mapping['二.png'] && pair.mapping['一.png'] !== pair.mapping['二.png']);
            const invalid = await fetch('/api/upload',form({file:new File(['bad'], '图片.png')}));
            assert(invalid.status === 400);
        }
        step('list');
        const list = () => api('/api/questions?page=1&q=' + encodeURIComponent('试用函数'), {}, true);
        const before = await list();
        const content = '试用函数：若 $f(x)=x^2$，求 $f(3)$。';
        const values = { content, difficulty:'normal', question_type:'detailed_answer', answer_markdown:'$9$' };
        if (!before.total) {
            step('create');
            assert((await api('/api/questions', form(values))).status === 'success');
            step('lookup');
            const found = await list();
            assert(found.total === 1 && found.items[0].content === content);
            step('edit');
            values.source = '离线合成卷';
            assert((await api('/api/questions/' + found.items[0].id,form(values,'PUT'))).status === 'success');
        }
        step('detail');
        const page = await list();
        assert(page.total === 1);
        const id = page.items[0].id;
        const item = await api('/api/questions/' + id, {}, true);
        assert(item.source === '离线合成卷' && item.answer_markdown === '$9$');
        if (window.__mathbankWriter === 'rust') {
            step('share-preview');
            const route = '/api/library-transfer/';
            const filters = {source_keywords:['离线合成卷']};
            const selection = await api(route + 'select-ids',json({filters}));
            assert(selection.ids.length === 1 && selection.ids[0] === id);
            const preview = await api(route + 'preview',json({question_ids:[id,90001]}));
            assert(preview.missing_ids[0] === 90001 && preview.items[0].content === content);
            assert(!('answer_markdown' in preview.items[0]));
            step('share-task');
            const key = 'mathbank-lab-transfer';
            if (!before.total) {
                const taskId = crypto.randomUUID();
                const result = await api(route + 'tasks/export',json({client_request_id:taskId,question_ids:[id]}));
                assert(result.task_id === taskId);
                localStorage.setItem(key,taskId);
            }
            const endpoint = route + 'tasks/' + localStorage.getItem(key);
            for (let n = 0; n < 100; n++) {
                const status = await api(endpoint,{},true);
                if (status.status === 'completed') break;
                assert(['queued','running'].includes(status.status));
                await new Promise(resolve => setTimeout(resolve,75));
            }
            step('share-download');
            const zip = await fetch(endpoint + '/download');
            const bytes = new Uint8Array(await zip.arrayBuffer());
            assert(zip.ok && bytes[0] === 80 && bytes[1] === 75);
        }
        step('markdown');
        const file = new File(['# 导入样本\n\n试用函数 $x^2$'], '样本.md', {type:'text/markdown'});
        const uploaded = await api('/api/upload/markdown-source',form({file}));
        assert(uploaded.source.includes('试用函数'));
        step('drop');
        document.getElementById('appNavImport').click();
        const transfer = new DataTransfer();
        transfer.items.add(file);
        document.getElementById('texDropzone').dispatchEvent(new DragEvent('drop', {
            bubbles: true, cancelable: true, dataTransfer: transfer
        }));
        const input = document.getElementById('importLatexContent');
        for (let n = 0; n < 50 && !input.value.includes('试用函数'); n++)
            await new Promise(resolve => setTimeout(resolve,100));
        assert(input.value.includes('试用函数'));
        step('paper');
        const paper = {title:'桌面验收卷',paper_type:'quiz',questions:[{id,score:8}]};
        if (!before.total) {
            assert((await api('/api/paper/save',json(paper))).paper_id);
            window.addToCart(id,8);
        }
        step('records');
        const records = await api('/api/papers');
        assert(records.data.length === 1 && records.data[0].title === paper.title && records.data[0].total_score === 8);
        step('export');
        const exportFile = await fetch('/api/paper/export/tex',json(paper));
        const archive = new Uint8Array(await exportFile.arrayBuffer());
        assert(exportFile.ok && archive[0] === 80 && archive[1] === 75);
        if(window.__mathbankWriter==='rust'){
            step('native-export');
            const local=await fetch('/api/paper/local-select',json({limit:1,reference_mode:'none',prompt:'选1道'}));
            assert(local.ok&&local.headers.get('x-mathbank-writer')==='rust');
            const chosen=await local.json();assert(chosen.count===1&&chosen.selection_reading.model_calls===0);
            const box=document.querySelector('#nativeLabPaper');assert(box&&!box.checked);box.click();
            const native=await fetch('/api/paper/export/tex',json(paper));
            assert(native.ok&&native.headers.get('x-mathbank-writer')==='rust');
            const id=native.headers.get('x-export-preflight-id');assert(id);
            const data=new Uint8Array(await native.arrayBuffer());assert(data[0]===80&&data[1]===75);
            const report=await fetch('/api/paper/export/preflight/'+id);assert(report.ok&&report.headers.get('x-mathbank-reader')==='rust');box.click();
        }
        step('cart');
        assert(window.isInCart(id));
        step('open-paper');
        document.getElementById('appNavPaper').click();
        assert(document.body.dataset.workspace === 'paper');
        step('load-paper');
        for (let n = 0; n < 60 && !document.querySelector('.a4-paper-sheet .katex'); n++)
            await new Promise(resolve => setTimeout(resolve,100));
        assert(window.PaperStore.questionsMap[id]?.content === content);
        step('sheet');
        const sheet = document.querySelector('.a4-paper-sheet');
        assert(sheet);
        step('formula');
        assert(sheet.querySelector('.katex'));
        step('size');
        assert(sheet.getBoundingClientRect().height > 400);
        step('draft');
        const unsaved = '桌面恢复 $x+2$';
        if (!before.total) {
            const field = document.getElementById('editContent');
            field.value = unsaved;
            field.dispatchEvent(new Event('input', {bubbles:true}));
            for (let n = 0; n < 30 && !localStorage.getItem('mathbank_desktop_editor_recovery'); n++)
                await new Promise(resolve => setTimeout(resolve,100));
            assert(JSON.parse(localStorage.getItem('mathbank_desktop_editor_recovery'))?.content === unsaved);
        } else {
            assert(window.getLocalStorageDrafts().filter(d => d.content === unsaved).length === 1);
        }
        document.title = 'mathbank-lab:pass-' + (before.total ? 'reopen' : 'first');
    } catch (err) {
        document.title = 'mathbank-lab:fail-' + stage + '-' + String(err?.name || 'unknown').replace(/\W/g,'');
    }
});
