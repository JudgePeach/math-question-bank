"""Opt-in AI paper controls in a disposable app, with all model calls stubbed."""
import json
import pytest

from test_sidebar_search_browser import search_browser as browser, pytestmark  # noqa: F401


@pytest.mark.parametrize("width,height", [(1600, 1100), (375, 812)])
def test_ai_selection_controls_retain_scope_and_stay_outside_exam(browser, width, height, tmp_path):
    browser.command("reload")
    browser.command("set", "viewport", str(width), str(height))
    browser.command("wait", "--fn", "typeof window.renderPaperWorkspace==='function'")
    keyword = f"智能选题浏览器测试{width}"
    selected_id = browser.evaluate(r"""(async()=>{
      const prefix=""" + json.dumps(keyword, ensure_ascii=False) + r""";
      const questions=[];
      for(const [source,answer] of [['隔离合成题','换元法'],['旧卷','换元法'],['新卷','直接求值']]){
        const form=new FormData();
        Object.entries({content:prefix+'：求 $1+2$。',question_type:'single_choice',difficulty:'easy',
          source,answer_markdown:answer}).forEach(([k,v])=>form.set(k,v));
        const created=await fetch('/api/questions',{method:'POST',body:form});const data=await created.json();
        if(!created.ok)throw Error(JSON.stringify(data));
        questions.push(data.question);
      }
      const actualFetch=window.fetch.bind(window);window.__referenceCalls=0;window.__selectionCalls=0;
      window.fetch=async(url,options)=>{
        if(url==='/api/paper/reference-exams'){
          window.__referenceCalls++;
          return new Response(JSON.stringify({status:'success',data:[{key:'mock2025',title:'2025年合成参考卷 <字面文本>',
            year:2025,question_count:19,type_counts:{single_choice:8},completeness_note:'合成测试范围'}]}),{status:200});
        }
        if(url==='/api/paper/ai-select'){
          window.__selectionCalls++;window.__selectionPayload=JSON.parse(options.body);
          return new Response(JSON.stringify({status:'success',data:[questions[0]],fallback:true,
            ai_analysis:'合成选题依据：参考阶梯；课标参考为合成条目，书内第42页，PDF第45页。此段只在管理区显示。',warnings:['当前范围可用题不足设置题量。'],
            selection_summary:{requested:2,selected:1,shortfall:1},reference_profile:{enabled:true,references:[{title:'2025年合成参考卷'}]}}),{status:200});
        }
        return actualFetch(url,options);
      };
      PaperStore.cart=[];PaperStore.meta.paper_type='exam';PaperStore.aiReferenceLoaded=false;
      PaperStore.aiReferenceExams=[];PaperStore.aiReferenceMode='recent_gaokao';PaperStore.aiReferenceKey='';
      PaperStore.aiSelectionLimit=5;PaperStore.aiSelectionPrompt='';PaperStore.isAiExpanded=false;
      selectWorkspace('paper','智能组卷');await renderPaperWorkspace();setPaperMobilePane('questions');return questions[0].id;
    })()""")
    browser.command("fill", "#paperFilterKeyword", keyword)
    browser.command("press", "Enter")
    browser.command("wait", "--fn", "PaperStore.streamPagination.all.total===3")
    geometry = r"""[...document.querySelectorAll('.paper-studio-body,#paperQuestionStream,.paper-preview-column')]
        .map(node=>{const {top,width,height}=node.getBoundingClientRect();return {top,width,height};})"""
    assert browser.evaluate("document.getElementById('paperAdvancedFilters').hidden")
    closed = browser.evaluate(geometry)
    browser.command("click", "#togglePaperFilterBtn")
    assert browser.evaluate(geometry) == closed
    assert browser.evaluate(r"""(()=>{
        const panel=document.getElementById('paperAdvancedFilters'), box=panel.getBoundingClientRect();
        return !panel.hidden && box.right<=innerWidth && box.bottom<=innerHeight &&
            panel.contains(document.elementFromPoint(box.left+10,box.top+10));
    })()""")
    if width > 960:
        browser.command("set", "viewport", "1024", "768")
        browser.command("wait", "--fn", r"""
            document.getElementById('paperAdvancedFilters').getBoundingClientRect().right
                <= document.querySelector('.paper-library-column').getBoundingClientRect().right + 1
        """)
        browser.command("set", "viewport", str(width), str(height))
    for index, field, operator, word in [(1, "answer_markdown", "include", "换元"), (2, "source", "exclude", "旧卷")]:
        row = f"#paperSearchRules > :nth-child({index})"
        browser.command("click", "#addPaperSearchRuleBtn")
        browser.command("select", row + " [data-rule-field]", field)
        browser.command("select", row + " [data-rule-operator]", operator)
        browser.command("fill", row + " input", word)
        browser.command("press", "Enter")
        browser.command("wait", "--fn", f"PaperStore.streamPagination.all.total==={3-index}")
    assert browser.evaluate("PaperStore.bankQuestions.map(q=>q.id)") == [selected_id]
    browser.command("screenshot", str(tmp_path / f"paper-filters-{width}.png"))
    with_rules = browser.evaluate(geometry)
    browser.command("press", "Escape")
    assert browser.evaluate("document.getElementById('paperAdvancedFilters').hidden && document.activeElement.id==='togglePaperFilterBtn'")
    assert browser.evaluate(geometry) == with_rules
    browser.command("click", "#togglePaperFilterBtn")
    if width < 960:
        browser.command("click", '[data-paper-pane="preview"]')
        assert browser.evaluate("!document.getElementById('paperFilterKeyword').getClientRects().length")
        browser.command("click", '[data-paper-pane="questions"]')
    else:
        browser.command("click", ".paper-preview-heading")
    assert browser.evaluate("document.getElementById('paperAdvancedFilters').hidden && document.querySelector('#paperSearchRules > :last-child input').value==='旧卷'")
    browser.command("snapshot", "-i")
    browser.command("click", "#togglePaperAiBtn")
    assert browser.evaluate("document.getElementById('paperAdvancedFilters').hidden && document.getElementById('paperFilterConditions').children.length===2")
    browser.command("wait", "--fn", "PaperStore.aiReferenceLoaded&&!PaperStore.aiReferenceLoading")
    browser.command("fill", "#paperAiPromptInput", "函数专题，重视基础与迁移")
    browser.command("fill", "#paperAiLimitInput", "2")
    browser.command("select", "#paperAiReferenceKey", "mock2025")
    browser.command("click", "#togglePaperAiBtn")
    browser.command("click", "#togglePaperAiBtn")
    browser.command("wait", "--fn", "!document.getElementById('paperAiDetails').hidden")
    observed = browser.evaluate(r"""(()=>{
      const ids=['paperAiPromptInput','paperAiLimitInput','paperAiReferenceMode','paperAiReferenceKey','paperAiSelectBtn'];
      return {values:ids.slice(0,4).map(id=>document.getElementById(id).value),calls:__referenceCalls,
        help:document.querySelector('#paperAiDetails .paper-ai-help').textContent,
        inputCount:document.querySelectorAll('#paperAiDetails input,#paperAiDetails select').length,
        overflow:document.documentElement.scrollWidth>innerWidth+1,
        controls:ids.map(id=>{const rect=document.getElementById(id).getBoundingClientRect();return {id,left:rect.left,right:rect.right};})};
    })()""")
    assert observed["values"] == ["函数专题，重视基础与迁移", "2", "recent_gaokao", "mock2025"]
    assert observed["calls"] == 1 and not observed["overflow"]
    assert observed["inputCount"] == 5 and "自动参考相关课标" in observed["help"]
    assert all(control["left"] >= -1 and control["right"] <= width + 1 for control in observed["controls"])
    browser.command("scrollintoview", "#paperAiSelectBtn")
    browser.command("click", "#paperAiSelectBtn")
    browser.command("wait", "--fn", "__selectionCalls===1&&!PaperStore.aiSelectionBusy&&PaperStore.cart.length===1")
    selected = browser.evaluate("({payload:__selectionPayload,analysis:PaperStore.meta.ai_analysis,body:[...document.querySelectorAll('#a4PaperPreviewSheet .a4-paper-sheet')].map(node=>node.textContent).join('')})")
    assert selected["payload"]["limit"] == 2 and selected["payload"]["exclude_ids"] == []
    assert selected["payload"]["reference_key"] == "mock2025"
    assert selected["payload"]["search_rules"] == [
        {"field": "answer_markdown", "operator": "include", "keyword": "换元"},
        {"field": "source", "operator": "exclude", "keyword": "旧卷"},
    ]
    assert "新增 1 / 2" in selected["analysis"] and "可用题不足" in selected["analysis"]
    assert "书内第42页" in selected["analysis"] and "课标参考" not in selected["body"]
    assert "智能选题浏览器测试" in selected["body"] and "合成选题依据" not in selected["body"]
    browser.command("click", "#paperFilterConditions .is-exclusion")
    browser.command("wait", "--fn", "PaperStore.streamPagination.all.total===2")
    assert browser.evaluate("PaperStore.cart.map(q=>q.id)") == [selected_id]


def click_blueprint_control(browser, selector):
    # AI settings scroll within their own panel on desktop and mobile.
    browser.command("scrollintoview", selector)
    browser.command("click", selector)


@pytest.mark.parametrize("width,height", [(1440, 1000), (375, 812)])
def test_blueprint_editing_counts_catalogue_and_shortfall(browser, width, height):
    browser.command("reload")
    browser.command("set", "viewport", str(width), str(height))
    browser.command("wait", "--fn", "typeof window.renderPaperWorkspace==='function'")
    browser.evaluate(r"""(async()=>{
      const original=window.fetch.bind(window);
      window.fetch=(url,options)=>{
        if(url!='/api/paper/ai-select')return original(url,options);
        window.__groups=JSON.parse(options.body);
        return Promise.resolve(new Response(JSON.stringify({status:'success',data:[],fallback:true,
          warnings:[],selection_summary:{requested:3,selected:0,shortfall:3,groups:[
            {index:0,requested:1,selected:0,ids:[],shortfall:1},{index:1,requested:2,selected:0,ids:[],shortfall:2}]}}),{status:200}));
      };
      PaperStore.aiReferenceMode='none';PaperStore.aiSelectionLimit=5;PaperStore.aiSelectionPrompt='';
      selectWorkspace('paper','智能组卷');await renderPaperWorkspace();setPaperMobilePane('questions');
    })()""")
    browser.command("click", "#togglePaperAiBtn")
    click_blueprint_control(browser, "#paperBlueprint summary")
    click_blueprint_control(browser, "#paperBlueprintAdd")
    browser.command("wait", "--fn", "document.querySelectorAll('#paperBlueprintPoints option').length>1")
    book, chapter, knowledge, point, code, code_in_label = browser.evaluate("""(async()=>{
      const tree=window.categoryTree, book=Object.keys(tree)[0], chapter=Object.keys(tree[book])[0];
      const items=await window.loadKnowledgePointCatalog();
      const options=[...document.querySelectorAll('#paperBlueprintPoints option')];
      const codeInLabel=options.some((option,index)=>
        (option.getAttribute('label')||'').split(' · ').includes(items[index].code));
      return [book,chapter,tree[book][chapter][0],options[0].value,items[0].code,codeInLabel];
    })()""")
    assert not code_in_label
    browser.command("select", "#paperBlueprint-0-compulsory", book)
    browser.command("select", "#paperBlueprint-0-chapter", chapter)
    browser.command("select", "#paperBlueprint-0-knowledge", knowledge)
    browser.command("fill", "#paperBlueprint-0-point", point)
    click_blueprint_control(browser, "#paperBlueprintAdd")
    browser.command("select", "#paperBlueprint-1-question_type", "multi_choice")
    browser.command("select", "#paperBlueprint-1-difficulty", "easy_error")
    browser.command("fill", "#paperBlueprint-1-count", "2")
    click_blueprint_control(browser, "#paperBlueprintAdd")
    click_blueprint_control(browser, '[data-group="2"] [data-remove]')
    browser.command("click", "#togglePaperAiBtn")
    browser.command("click", "#togglePaperAiBtn")
    assert browser.evaluate("""(()=>{
      const fields=[...document.querySelectorAll('.paper-blueprint-fields > *')];
      return document.getElementById('paperAiReviewToggle').checked &&
        document.getElementById('paperAiLimitInput').readOnly && document.getElementById('paperAiLimitInput').value==='3' &&
        document.querySelector('#paperBlueprintTotal').textContent.includes('2 组，共 3 题') &&
        fields.every(node=>node.getBoundingClientRect().right<=innerWidth+1);
    })()""")
    click_blueprint_control(browser, "#paperAiSelectBtn")
    browser.command("wait", "--fn", "!PaperStore.aiSelectionBusy && document.querySelectorAll('#paperBlueprintResult li').length===2")
    result = browser.evaluate("""({payload:window.__groups,note:document.querySelector('#paperBlueprintResult').textContent})""")
    assert result["payload"]["blueprint"][0]["knowledge_point_code"] == code
    assert result["payload"]["blueprint"][0]["knowledge"] == knowledge
    assert result["payload"]["blueprint"][1]["count"] == 2
    assert result["payload"]["blueprint"][1]["difficulty"] == "easy_error"
    assert result["payload"]["limit"] == 3 and result["payload"]["prompt"] == ""
    assert "缺 2 题" in result["note"] and "多选" in result["note"]
    browser.command("select", "#paperBlueprint-0-compulsory", "")
    assert browser.evaluate("!PaperStore.aiBlueprint[0].chapter && !PaperStore.aiBlueprint[0].knowledge")
    click_blueprint_control(browser, '[data-group="1"] [data-remove]')
    click_blueprint_control(browser, '[data-group="0"] [data-remove]')
    assert browser.evaluate("document.getElementById('paperAiLimitInput').value==='5' && !document.getElementById('paperAiReviewToggle').checked")


@pytest.mark.parametrize("width", [1440, 375])
def test_confirming_review_adopts_only_the_swapped_checked_item(browser, width, tmp_path):
    browser.command("reload")
    browser.command("set", "viewport", str(width), "1000")
    browser.command("wait", "--fn", "typeof window.renderPaperWorkspace==='function'")
    browser.evaluate(r"""(async()=>{
      const token='分组采用验收'+Date.now();
      window.__paperSeededIds=[];
      for (const [index,type] of ['single_choice','single_choice','single_choice','fill_in_blank'].entries()) {
        const form=new FormData();
        const content=token+' 第'+(index+1)+'题，求 $x+'+(index+1)+'$ 的值。';
        Object.entries({content,source:'隔离合成题',answer_markdown:'令 $x=1$ 求值。',difficulty:'normal',question_type:type})
          .forEach(([key,value])=>form.set(key,value));
        const response=await fetch('/api/questions',{method:'POST',body:form});
        if(!response.ok)throw Error('fixture: '+response.status);
        window.__paperSeededIds.push((await response.json()).question.id);
      }
      window.__paperSelectionPlans=[];window.__paperChecks=[];
      const original=window.fetch.bind(window);
      window.fetch=async(url,options)=>{
        const response=await original(url,options);
        if(url==='/api/paper/ai-select')window.__paperSelectionPlans.push(await response.clone().json());
        if(url==='/api/paper/check-selection')window.__paperChecks.push(response.status);
        return response;
      };
      PaperStore.aiReferenceMode='none';PaperStore.aiSelectionPrompt='';PaperStore.filters.keyword=token;PaperStore.cart=[];
      selectWorkspace('paper','智能组卷');await renderPaperWorkspace();setPaperMobilePane('questions');
    })()""")
    browser.command("click", "#togglePaperAiBtn")
    click_blueprint_control(browser, "#paperBlueprint summary")
    click_blueprint_control(browser, "#paperBlueprintAdd")
    browser.command("select", "#paperBlueprint-0-question_type", "single_choice")
    click_blueprint_control(browser, "#paperBlueprintAdd")
    browser.command("select", "#paperBlueprint-1-question_type", "fill_in_blank")
    browser.command("fill", "#paperBlueprint-1-count", "2")
    click_blueprint_control(browser, "#paperAiSelectBtn")
    browser.command("wait", "--fn", "document.getElementById('paperSelectionReview')?.open")
    assert browser.evaluate("!PaperStore.cart.length && document.getElementById('paperSelectionReview').textContent.includes('第 2 组缺 1 题')")
    browser.command("click", "#paperSelectionReview .paper-review-swap")
    browser.command("click", "#paperSelectionReview footer button:first-child")
    browser.command("wait", "--fn", "!PaperStore.aiSelectionBusy && !document.getElementById('paperSelectionReview')")
    assert browser.evaluate("!PaperStore.cart.length && !window.__paperChecks.length")

    click_blueprint_control(browser, "#paperAiSelectBtn")
    browser.command("wait", "--fn", "document.getElementById('paperSelectionReview')?.open")
    expected = browser.evaluate(r"""(()=>{
      const plan=window.__paperSelectionPlans.at(-1), original=plan.selection_summary.groups[0].ids[0];
      const alternate=plan.alternatives[original], dialog=document.getElementById('paperSelectionReview');
      const rect=dialog.getBoundingClientRect(), list=dialog.querySelector('.paper-review-list');
      return {original,alternate:alternate.id,calls:plan.selection_reading.model_calls,originalRevision:plan.data.find(q=>q.id===original).selection_revision,
        alternateRevision:alternate.selection_revision,fits:rect.left>=-1 && rect.right<=innerWidth+1 && rect.top>=0 &&
          rect.bottom<=innerHeight+1 && list.scrollWidth<=list.clientWidth+1};
    })()""")
    assert expected["calls"] == 0 and expected["alternate"] != expected["original"]
    assert expected["originalRevision"] and expected["alternateRevision"] and expected["fits"]
    browser.command("click", "#paperSelectionReview .paper-review-swap")
    browser.command("click", "#paperSelectionReview article:nth-child(2) input")
    browser.command("click", "#paperSelectionReview article:nth-child(1) input")
    assert browser.evaluate("document.querySelector('#paperSelectionReview footer button:last-child').disabled")
    browser.command("click", "#paperSelectionReview article:nth-child(1) input")
    browser.command("click", "#paperSelectionReview article:first-child .paper-review-details summary")
    browser.command("wait", "--fn", "document.querySelector('#paperSelectionReview article:first-child .paper-review-details').textContent.includes('求值')")
    browser.command("screenshot", str(tmp_path / f"paper-blueprint-review-{width}.png"))
    browser.command("click", "#paperSelectionReview footer button:last-child")
    browser.command("wait", "--fn", "!PaperStore.aiSelectionBusy && PaperStore.cart.length===1")
    observed = browser.evaluate("""({ids:PaperStore.cart.map(q=>q.id),groups:PaperStore.meta.ai_selection_summary.groups.map(g=>g.added_ids),
      check:window.__paperChecks,note:document.getElementById('paperBlueprintResult').textContent})""")
    assert observed["ids"] == [expected["alternate"]]
    assert observed["groups"] == [[expected["alternate"]], []]
    assert observed["check"] == [200] and "缺 1 题" in observed["note"]
    click_blueprint_control(browser, "#paperAiSelectBtn")
    browser.command("wait", "--fn", "document.getElementById('paperSelectionReview')?.open")
    assert browser.evaluate("""(async()=>{
      const plan=window.__paperSelectionPlans.at(-1), id=plan.selection_summary.groups[0].ids[0];
      if (!window.__paperSeededIds.includes(id) || PaperStore.cart.some(item=>item.id===id)) return false;
      return (await fetch('/api/questions/'+id,{method:'DELETE'})).ok;
    })()""")
    browser.command("click", "#paperSelectionReview footer button:last-child")
    browser.command("wait", "--fn", "document.querySelector('#paperSelectionReview [role=alert]')?.textContent.includes('已修改或删除')")
    assert browser.evaluate("window.__paperChecks") == [200, 409]
    assert browser.evaluate("PaperStore.cart.map(q=>q.id)") == [expected["alternate"]]
    browser.command("click", "#paperSelectionReview footer button:first-child")
