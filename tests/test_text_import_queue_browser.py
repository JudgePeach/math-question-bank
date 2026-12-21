"""Exercise the offline import center. No actual AI or question writes."""

import os

import pytest

from test_preview_browser import browser  # noqa: F401


pytestmark = pytest.mark.skipif(os.environ.get("MATHBANK_TEST_BROWSER") != "1",
                                reason="opt-in isolated browser verification")


def test_live_concurrency_pause_inflight_review_and_project_paths(browser):
    browser.command("set", "viewport", "1440", "1000")
    browser.evaluate("selectWorkspace('import', '导入中心')")
    assert browser.evaluate("""document.getElementById('documentQueueConcurrency').value === '4'
        && document.getElementById('documentQueueConcurrency').options.length === 8""")
    browser.evaluate(r"""(() => {
        const original = window.fetch;
        const tasks = new Map();
        window.batchCalls = [];
        window.batchWrites = 0;
        window.released = new Set();
        window.busy = new Set();
        window.peak = 0;
        const reply = (value, status = 200) => new Response(JSON.stringify(value), {status});
        window.fetch = async (url, options = {}) => {
            const path = typeof url === 'string' ? url : url.url;
            if (/^\/api\/upload\/(docx|pdf|text)-task$/.test(path)) {
                const form = options.body;
                const id = form.get('client_request_id');
                const file = form.get('file');
                const name = file?.name || form.get('paper_title');
                const files = form.getAll('files').map(f=>f.name);
                batchCalls.push({name, path, id, files});
                busy.add(id);
                peak = Math.max(peak, busy.size);
                const diagnostics = name === '目录卷' ? {tex_project: {entry:'main.tex', files},
                    warnings:['请核对插图。']} : {};
                tasks.set(id, {task_id:id, name, status:'completed', source_available:true, diagnostics,
                    paper_title:'已解析' + name,
                    data:[{content:name + ' 求 $x$。', import_item_id:id + ':1',
                           question_type:'detailed_answer',difficulty:'normal',image_paths:[]}]});
                return reply({task_id:id, status:'success'});
            }
            const match = /^\/api\/tasks\/([^/]+)\/status/.exec(path);
            if (match && tasks.has(match[1])) {
                const task = tasks.get(match[1]);
                if (!released.has(task.name)) return reply({task_id:task.task_id,status:'processing'});
                busy.delete(match[1]);
                return reply(task);
            }
            if (path.endsWith('/retain')) return reply({status:'success'});
            if (path.startsWith('/api/ai/') || (path.startsWith('/api/questions') && options.method === 'POST')) {
                batchWrites++; throw Error('意外写入或真实模型请求');
            }
            return original(url, options);
        };
        const dt = new DataTransfer();
        for (const name of ['1.tex','2.MD','3.docx','4.pdf','5.zip','6.md','7.TeX','8.pdf','9.docx']) {
            dt.items.add(new File(['试卷'], name));
        }
        document.getElementById('texDropzone').dispatchEvent(new DragEvent('drop', {dataTransfer:dt,bubbles:true}));
        return true;
    })()""")
    wait = lambda condition: browser.command("wait", "--fn", condition)
    wait("document.querySelectorAll('#documentQueueList li').length === 9 && !MathBankDocumentQueue.active()")
    browser.evaluate(r"""(() => {
        const parts = ['main.tex','items/body.tex','items/figure.png','main.log','.hidden.tex'].map(path => {
            const file = new File([path], path.split('/').pop());
            Object.defineProperty(file,'webkitRelativePath',{value:'目录卷/'+path});
            return file;
        });
        return MathBankDocumentQueue.add(parts, true).then(()=>true);
    })()""")
    wait("document.querySelectorAll('#documentQueueList li').length === 10")
    assert browser.evaluate("batchCalls.length === 0")
    browser.evaluate("MathBankDocumentQueue.start(); true")
    wait("busy.size === 4")
    assert browser.evaluate("peak === 4 && batchCalls.length === 4")
    browser.command("select", "#documentQueueConcurrency", "8")
    wait("busy.size === 8")
    assert browser.evaluate("batchCalls.length === 8 && peak === 8")
    browser.command("select", "#documentQueueConcurrency", "2")
    browser.evaluate("released.add('2.MD');true")
    wait("document.querySelector('#documentQueueList li:nth-child(2)').textContent.includes('待核对')")
    assert browser.evaluate("batchCalls.length === 8 && busy.size === 7")
    browser.evaluate("document.querySelector('#documentQueueList li:nth-child(2) button').click();true")
    wait("document.querySelector('.card-content-textarea')?.value.includes('2.MD')")
    assert browser.evaluate("document.getElementById('importSourceFormat').value === 'markdown'")
    browser.command("fill", ".card-content-textarea", "保留人工校对内容。")
    browser.command("click", "#documentQueuePause")
    browser.evaluate("batchCalls.forEach(c=>released.add(c.name));true")
    wait("!MathBankDocumentQueue.active()")
    assert browser.evaluate("batchCalls.length === 8 && !busy.size && document.querySelector('.card-content-textarea').value.includes('人工校对')")
    browser.evaluate("released.add('9.docx');released.add('目录卷'); MathBankDocumentQueue.start().then(()=>true)")
    assert browser.evaluate(r"""batchCalls.length === 10 && new Set(batchCalls.map(c=>c.id)).size === 10
        && batchCalls.every(c=>c.path==='/api/upload/'+ (c.name.endsWith('.pdf')?'pdf':c.name.endsWith('.docx')?'docx':'text') + '-task')
        && JSON.stringify(batchCalls.find(c=>c.name==='目录卷').files) === JSON.stringify(['main.tex','items/body.tex','items/figure.png'])
        && document.querySelector('#documentQueueList li:last-child').textContent.includes('请核对插图')
        && document.querySelector('#documentQueueProgress').value === 10 && batchWrites === 0""")
    browser.evaluate("document.querySelector('#documentQueueList li:first-child button').click();true")
    wait("document.querySelector('.card-content-textarea')?.value.includes('1.tex')")
    browser.evaluate("document.querySelector('#documentQueueList li:nth-child(2) button').click();true")
    wait("document.querySelector('.card-content-textarea')?.value.includes('人工校对')")
    browser.command("set", "viewport", "390", "844")
    assert browser.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    browser.command("reload")
    wait("document.querySelectorAll('#documentQueueList li').length === 8")
    assert browser.evaluate(r"""[...document.querySelectorAll('#documentQueueList li')].every(row=>
        !row.textContent.includes('.pdf') && row.textContent.includes('待核对'))""")


def test_capacity_backoff_and_uncertain_post_are_distinct(browser):
    browser.evaluate("selectWorkspace('import', '导入中心')")
    browser.evaluate(r"""(() => {
        const original = window.fetch;
        window.postIds = [];
        window.statusReads = 0;
        const reply = (value,status=200)=>new Response(JSON.stringify(value), {status});
        window.fetch = async (url,options={}) => {
            const path = typeof url==='string'?url:url.url;
            if (path === '/api/upload/text-task') {
                const id = options.body.get('client_request_id');
                postIds.push(id);
                if (postIds.length === 1) return reply({detail:'后台任务繁忙'},429);
                if (postIds.length === 2) throw Error('连接断开，回执未知');
                throw Error('不能重复请求');
            }
            if (path.startsWith('/api/tasks/by-request/')) {
                statusReads++;
                return reply({task_id:postIds[0],status:'completed',data:[{content:'找回的题卡'}]});
            }
            if (path.endsWith('/retain')) return reply({status:'success'});
            if (path.startsWith('/api/ai/')) throw Error('禁止真实调用');
            return original(url,options);
        };
        return MathBankDocumentQueue.add([new File(['test'],'可恢复.md')]).then(()=>true);
    })()""")
    browser.evaluate("MathBankDocumentQueue.start().then(()=>true)")
    assert browser.evaluate("""postIds.length===2 && postIds[0]===postIds[1] &&
        document.querySelector('#documentQueueList li:last-child').textContent.includes('重连原任务')""")
    browser.evaluate("document.querySelector('#documentQueueList li:last-child button').click();true")
    browser.command("wait", "--fn", "!MathBankDocumentQueue.active()")
    browser.evaluate("MathBankDocumentQueue.start().then(()=>true)")
    assert browser.evaluate("""postIds.length===2 && statusReads===1 &&
        document.querySelector('#documentQueueList li:last-child').textContent.includes('1 道题待核对')""")
