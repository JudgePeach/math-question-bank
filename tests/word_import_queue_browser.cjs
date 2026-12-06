const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const path = require('node:path');

(async () => {
    const browser = await chromium.launch({headless: true, ...(process.platform === 'win32' ? {channel:'msedge'} : {})});
    try {
        const page = await browser.newPage({viewport:{width:1400,height:1000}});
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        await page.goto(process.argv[2]);
        await page.waitForFunction(() => window.MathBankWordQueue && Object.keys(categoryTree || {}).length > 0);
        await page.evaluate(() => selectWorkspace('import', '导入中心'));
        const result = await page.evaluate(async () => {
            const originalFetch = window.fetch;
            const tasks = new Map(), events = [];
            const json = data => new Response(JSON.stringify(data), {headers:{'Content-Type':'application/json'}});
            const compulsory = Object.keys(categoryTree)[0], chapter = Object.keys(categoryTree[compulsory])[0];
            const content = index => index === 1 ? '队列计算 $1+2$。' : '队列求解 $5+7$。';
            let upload = 0;
            window.fetch = async (input, options = {}) => {
                const url = typeof input === 'string' ? input : input.url;
                if (url === '/api/upload/docx-task') {
                    const index = upload++;
                    const id = options.body.get('client_request_id');
                    events.push(`upload:${index}`);
                    const question = {content:content(index), answer_markdown:'原答案保留', question_type:'detailed_answer',
                        difficulty:'normal', category_compulsory:compulsory, category_chapter:chapter, category_knowledge:''};
                    tasks.set(id, {task_id:id, document_type:'docx', status:'completed', data:[question], diagnostics:{}});
                    return json({status:'success',task_id:id});
                }
                const task = /^\/api\/tasks\/([^/]+)\/(status|retain)$/.exec(url);
                if (task && tasks.has(task[1])) return json(task[2] === 'status' ? tasks.get(task[1]) : {status:'success'});
                if (url === '/api/questions' && options.method === 'POST') events.push('save');
                if (url.startsWith('/api/ai/')) throw Error('Queue test must never call a real AI');
                return originalFetch(input, options);
            };
            document.getElementById('importGenerateAnswers').checked = false;
            await MathBankWordQueue.add([new File(['one'],'一.docx'),new File(['two'],'二.docx'),new File(['three'],'三.docx')]);
            const before = events.slice();
            await MathBankWordQueue.start();
            window.__queueTestEvents = events;
            window.__queueTestUpload = () => upload;
            return {before,events,rows:document.getElementById('wordQueueList').textContent,
                count:(await (await originalFetch('/api/questions?limit=20')).json()).length,
                open:document.getElementById('wordQueuePanel').open};
        });
        assert.deepEqual(result.before, [], 'Adding files must not submit work');
        assert.deepEqual(result.events, ['upload:0','save','upload:1','save','upload:2']);
        assert.equal(result.count, 2);
        assert(result.rows.includes('部分题目待处理') && result.rows.includes('已入库 1/1'));
        assert(result.open);
        // Open preserved duplicate cards, edit them, then switch back without loss.
        const third = page.locator('#wordQueueList li').filter({hasText:'三.docx'}).getByRole('button', {name:'查看题目',exact:true});
        const first = page.locator('#wordQueueList li').filter({hasText:'一.docx'}).getByRole('button', {name:'查看题目',exact:true});
        await third.click();
        await page.waitForFunction(() => !document.getElementById('parsedCardsContainer').inert);
        assert.equal(await page.locator('.card-content-textarea').inputValue(), '队列求解 $5+7$。');
        await page.locator('.card-content-textarea').fill('队列求解 $5+8$。');
        const edited = await page.evaluate(() => ({taskId:window.currentPdfTaskId,
            snapshot:MathBankWordQueueImport.snapshot(), same:document.getElementById('parsed-card-0').__sourceQuestion === parsedQuestionsData[0]}));
        assert.equal(edited.snapshot[0].content, '队列求解 $5+8$。', JSON.stringify(edited));
        await first.click();
        await page.waitForFunction(() => !document.getElementById('parsedCardsContainer').inert);
        await page.waitForFunction(() => document.querySelector('.card-content-textarea')?.value === '队列求解 $5+7$。');
        const persisted = await page.evaluate(async () => {
            const d=await new Promise(resolve=>{const r=indexedDB.open('mathbank-word-queue-v1',1);r.onsuccess=()=>resolve(r.result);});
            const items=await new Promise(resolve=>{const r=d.transaction('jobs').objectStore('jobs').getAll();r.onsuccess=()=>resolve(r.result);});d.close();
            return items.map(item=>({name:item.name,taskId:item.taskId,content:item.questions?.[0]?.content}));
        });
        assert.equal(persisted.find(item=>item.name==='三.docx').content, '队列求解 $5+8$。', JSON.stringify(persisted));
        await third.click();
        await page.waitForFunction(() => !document.getElementById('parsedCardsContainer').inert);
        await page.waitForFunction(() => document.querySelector('.card-content-textarea')?.value === '队列求解 $5+8$。');
        await page.screenshot({path:path.join(process.argv[3], 'word-queue-desktop.png'), fullPage:true});
        const uncertain = await page.evaluate(async () => {
            const original = MathBankWordQueueImport.save;
            MathBankWordQueueImport.save = async () => {throw Error('Lost save receipt');};
            await MathBankWordQueue.add([new File(['four'],'保存回执不明.docx')]);
            await MathBankWordQueue.start();
            MathBankWordQueueImport.save = original;
            const uploads = window.__queueTestUpload();
            await MathBankWordQueue.start();
            return {uploads,after:window.__queueTestUpload()};
        });
        assert.equal(uncertain.uploads, 4);
        assert.equal(uncertain.after, 4, 'An uncertain save must not replay its upload');
        assert.equal(await page.getByRole('button', {name:'重连原任务',exact:true}).count(), 0);
        // A refresh during saving must become an uncertain result, with no replay button.
        await page.evaluate(async () => {
            const database = await new Promise(resolve => {const r=indexedDB.open('mathbank-word-queue-v1',1);r.onsuccess=()=>resolve(r.result);});
            await new Promise((resolve,reject) => {
                const tx=database.transaction('jobs','readwrite');
                tx.objectStore('jobs').put({id:crypto.randomUUID(),name:'回执不明.docx',title:'回执不明',created:Date.now(),status:'saving'});
                tx.oncomplete=resolve;tx.onerror=reject;
            });
            database.close();
        });
        await page.reload();
        await page.waitForFunction(() => document.getElementById('wordQueueSummary').textContent.includes('5'));
        await page.evaluate(async () => {resetImportState(false); window.__forbiddenCalls=[]; window.fetch = async (url, options={}) => {
            if(options.method==='POST') window.__forbiddenCalls.push(url);
            throw Error('No new requests expected after refresh');
        }; await MathBankWordQueue.start();});
        assert.deepEqual(await page.evaluate(() => window.__forbiddenCalls), []);
        assert((await page.locator('#wordQueueList').textContent()).includes('页面曾在入库期间离开'));
        assert.equal(await page.getByRole('button', {name:'重连原任务',exact:true}).count(), 0);
        await page.setViewportSize({width:375,height:812});
        await page.evaluate(() => selectWorkspace('import', '导入中心'));
        await page.evaluate(() => {document.getElementById('wordQueuePanel').open=true;});
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
        await page.screenshot({path:path.join(process.argv[3], 'word-queue-mobile.png'), fullPage:true});
        assert.deepEqual(errors, []);
    } finally {await browser.close();}
})().catch(error => {console.error(error);process.exitCode=1;});
