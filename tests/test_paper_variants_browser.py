"""Exercise the real local comparison and cart. No external AI requests."""
import pytest

from test_sidebar_search_browser import search_browser as browser, pytestmark  # noqa: F401


@pytest.mark.parametrize("width,height", [(1440, 980), (375, 812)])
def test_confirmed_variants_only_and_no_cross_paper_adoption(browser, width, height, tmp_path):
    browser.command("reload")
    browser.command("set", "viewport", str(width), str(height))
    browser.command("wait", "--fn", "typeof window.renderPaperWorkspace==='function'")
    seed, direct, risk = browser.evaluate(r"""(async()=>{
        const rows=[
          ['求 $3\\sin x+4\\cos x$ 的最大值。','用辅助角公式合成为一项，最大值为 $5$。','注意辅助角所在的象限。'],
          ['函数 $f(x)=\\sin x-\\sqrt{3}\\cos x$ 的值域是什么？','用合一变形得 $2\\sin(x-\\frac{\\pi}{3})$，值域为 $[-2,2]$。',''],
          ['若 $\\alpha$ 是第二象限角且 $\\sin\\alpha=\\frac35$，求 $\\cos\\alpha$。','余弦值为 $-\\frac45$。','易忽略角所在象限，导致符号错误。']
        ];
        const tag='三角函数专项 · 练习'+innerWidth;
        const questions=[];
        for(const [content,answer_markdown,review] of rows){
          const form=new FormData();
          Object.entries({content,answer_markdown,review,source:tag,question_type:'detailed_answer',difficulty:'easy'}).forEach(([k,v])=>form.set(k,v));
          const response=await fetch('/api/questions',{method:'POST',body:form}), data=await response.json();
          if(!response.ok)throw Error(JSON.stringify(data));
          questions.push(data.question);
        }
        window.__checks=[];window.__finds=[];
        const original=window.fetch.bind(window);
        window.fetch=async(url,opt)=>{
          if(url==='/api/paper/variants'){
            const payload=JSON.parse(opt.body);
            window.__finds.push(payload);
            if(payload.ai_review)return new Response(JSON.stringify({detail:'模拟模型不可用'}),{status:502});
          }
          if(url==='/api/paper/check-selection')window.__checks.push(JSON.parse(opt.body));
          return original(url,opt);
        };
        PaperStore.cart=[];PaperStore.filters.tab='all';PaperStore.filters.keyword=tag;
        PaperStore.meta.ai_analysis='保留已有组卷说明';
        selectWorkspace('paper','智能组卷');await renderPaperWorkspace();setPaperMobilePane('questions');
        return questions.map(q=>q.id);
    })()""")
    trigger = f'[data-paper-question-id="{seed}"] .paper-find-variants'
    dialog = "#paperVariants"
    done = "document.querySelector('#paperVariants[aria-busy=false] .paper-review-list article')"
    closed = "!document.getElementById('paperVariants')"
    browser.command("wait", trigger)
    browser.command("scrollintoview", trigger)
    browser.command("click", trigger)
    browser.command("wait", "--fn", done)
    assert browser.evaluate("""(()=>{
      const d=document.getElementById('paperVariants');
      return d.open && document.querySelectorAll('#paperVariants article').length===2 &&
        d.textContent.includes('同易错点') && d.textContent.includes('同解法') &&
        d.querySelector('.katex') && !PaperStore.cart.length && !__checks.length &&
        !d.querySelector('input:checked') && d.querySelector('footer button:last-child').disabled &&
        d.scrollWidth<=d.clientWidth+1 && d.getBoundingClientRect().right<=innerWidth &&
        d.querySelector('footer').getBoundingClientRect().bottom<=innerHeight;
    })()""")
    browser.command("screenshot", str(tmp_path / f"variants-{width}.png"))
    browser.command("click", dialog + " .paper-variant-tools button")
    browser.command("wait", "--fn", "document.querySelector('#paperVariants [role=status]').textContent.includes('模拟模型不可用')")
    browser.command("click", dialog + " .paper-variant-types button:nth-child(2)")
    assert browser.evaluate("document.querySelectorAll('#paperVariants article:not([hidden])').length") == 1
    browser.command("click", dialog + " article:not([hidden]) .paper-variant-proof summary")
    answer = dialog + " article:not([hidden]) details:last-child summary"
    browser.command("scrollintoview", answer)
    browser.command("click", answer)
    assert browser.evaluate("document.querySelector('#paperVariants article:not([hidden]) details:last-child').open")
    browser.command("wait", "--fn", "document.querySelector('#paperVariants article:not([hidden]) details:last-child .katex')")
    browser.command("screenshot", str(tmp_path / f"evidence-{width}.png"))
    browser.command("scrollintoview", dialog + " article:not([hidden]) input")
    browser.command("click", dialog + " article:not([hidden]) input")
    browser.command("press", "Escape")
    browser.command("wait", "--fn", closed)
    assert browser.evaluate("!PaperStore.cart.length && !__checks.length")
    browser.command("click", f'[data-paper-question-id="{seed}"] .paper-cart-action')
    browser.command("click", '''#paperQuestionStream button[onclick="switchPaperStreamTab('selected')"]''')
    browser.command("wait", trigger)
    browser.command("click", trigger)
    browser.command("wait", "--fn", done)
    browser.command("click", dialog + " .paper-variant-types button:nth-child(2)")
    browser.command("scrollintoview", dialog + " article:not([hidden]) input")
    browser.command("click", dialog + " article:not([hidden]) input")
    browser.command("click", dialog + " footer button:last-child")
    browser.command("wait", "--fn", closed)
    assert browser.evaluate("PaperStore.cart.map(q=>q.id)") == [seed, direct]
    assert browser.evaluate("__checks[0].items.map(q=>q.id)") == [seed, direct]
    assert browser.evaluate("PaperStore.meta.ai_analysis==='保留已有组卷说明' && !document.querySelector('#a4PaperPreviewSheet').textContent.includes('同解法')")
    browser.command("click", trigger)
    browser.command("wait", "--fn", done)
    assert browser.evaluate("document.querySelectorAll('#paperVariants article').length") == 1
    browser.command("click", dialog + " article input")
    browser.evaluate("PaperStore.meta={...PaperStore.meta}; true")
    browser.command("click", dialog + " footer button:last-child")
    assert browser.evaluate("document.querySelector('#paperVariants [role=status]').textContent.includes('已变化') && __checks.length===1")
    browser.command("press", "Escape")
    browser.command("wait", "--fn", closed)
    assert risk not in browser.evaluate("PaperStore.cart.map(q=>q.id)")


def test_scope_ai_toggle_and_late_confirmation(browser):
    browser.command("reload")
    browser.command("set", "viewport", "1280", "920")
    browser.command("wait", "--fn", "typeof window.renderPaperWorkspace==='function'")
    seed = browser.evaluate(r"""(async()=>{
        const qs=[];
        for (const [content, source] of [['求下列数列的前十项和。','专题甲'],['估计分期付款的总额。','专题乙']]) {
          const form=new FormData();
          Object.entries({content,source,answer_markdown:'由错位相减法求和。',difficulty:'normal',question_type:'detailed_answer'})
            .forEach(([k,v])=>form.set(k,v));
          const response=await fetch('/api/questions',{method:'POST',body:form}), data=await response.json();
          if(!response.ok)throw Error(JSON.stringify(data));
          qs.push(data.question);
        }
        window.__reviewCalls=0;window.__variantCheck=null;
        const original=window.fetch.bind(window);
        window.fetch=async(url,opt)=>{
          if(url==='/api/paper/check-selection'){
            return new Promise(resolve=>window.__variantCheck=()=>resolve(new Response('{"status":"success"}')));
          }
          if(url==='/api/paper/variants' && JSON.parse(opt.body).ai_review){
            window.__reviewCalls++;
            const data=structuredClone(window.__lastVariants);
            data.ai_review=true;
            data.data[0].variant_match.reasons[0].change='测试引文 <em>保留原文</em>';
            return new Response(JSON.stringify(data));
          }
          const res=await original(url,opt);
          if(url==='/api/paper/variants')window.__lastVariants=await res.clone().json();
          return res;
        };
        PaperStore.cart=[{id:qs[0].id,score:0,content_override:'本卷改过的条件'}];
        PaperStore.filters.tab='selected';PaperStore.filters.keyword='专题甲';
        selectWorkspace('paper','智能组卷');await renderPaperWorkspace();setPaperMobilePane('questions');
        return qs[0].id;
    })()""")
    trigger = f'[data-paper-question-id="{seed}"] .paper-find-variants'
    browser.command("wait", trigger)
    browser.command("click", trigger)
    browser.command("wait", "--fn", "document.querySelector('#paperVariants .paper-variant-empty')")
    assert browser.evaluate("document.querySelector('#paperVariants').textContent.includes('已改题文') && !__reviewCalls")
    browser.command("click", "#paperVariants header button")
    browser.command("wait", "--fn", "document.querySelector('#paperVariants article')")
    action = "#paperVariants .paper-variant-tools button"
    browser.command("click", action)
    browser.command("wait", "--fn", "document.querySelector('#paperVariants .paper-variant-reasons').textContent.includes('保留原文')")
    assert browser.evaluate("!document.querySelector('#paperVariants .paper-variant-reasons em') && __reviewCalls===1")
    browser.command("click", action)
    browser.command("click", action)
    assert browser.evaluate("__reviewCalls===1 && PaperStore.filters.keyword==='专题甲'")
    browser.command("click", "#paperVariants article input")
    browser.command("click", "#paperVariants footer button:last-child")
    browser.command("wait", "--fn", "!!__variantCheck")
    browser.command("press", "Escape")
    browser.command("wait", "--fn", "!document.getElementById('paperVariants')")
    assert browser.evaluate("(async()=>{__variantCheck();await new Promise(requestAnimationFrame);return PaperStore.cart})()") == [
        {"id": seed, "score": 0, "content_override": "本卷改过的条件"}]
