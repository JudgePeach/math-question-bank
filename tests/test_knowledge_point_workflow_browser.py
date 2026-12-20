"""Opt-in point editing and multi-term quick searches, only in a fresh copy."""
import json

from test_preview_browser import browser, pytestmark  # noqa: F401
from test_knowledge_points_browser import question, reset_bank, save_editor, seed


def test_edit_from_detail_switch_role_undo_and_save(browser):
    reset_bank(browser, 1440)
    label = dict(code="1796", role="main", status="suggested", scope=["第(1)问"],
                 origin="ai_classification", evidence_source="content", evidence="求通项",
                 reason="直接考查通项公式")
    row = seed(browser, r"已知等比数列的首项为 $2$，公比为 $3$，求通项和前五项和。", [label])
    qid = row['id']
    browser.command("click", f'#questionsList [data-id="{qid}"]')
    browser.command("wait", "--fn", f"EditorState.questionId==={qid}&&!questionDetailLoading")
    before = browser.evaluate("KnowledgePointState.snapshot()")
    browser.command("click", "#editPointsFromPreview")
    popup = "#mb-kp-picker-edit "
    browser.command("wait", popup + "input[type=search]")
    assert browser.evaluate("editorSection.dataset.panel==='classification'&&!isEditorModified()")
    assert browser.evaluate("document.querySelectorAll('#mb-kp-picker-edit .mb-kp-option').length") > 6
    browser.command("click", popup + ".mb-kp-stem-toggle")
    browser.command("wait", popup + ".mb-kp-stem .katex")
    browser.command("click", popup + ".mb-kp-disclosure")
    assert browser.evaluate("document.querySelector('#mb-kp-picker-edit .mb-kp-list').innerText.includes('直接考查通项公式')")
    browser.command("click", popup + ".mb-kp-remove")
    assert browser.evaluate("isEditorModified() && !KnowledgePointState.snapshot().length")
    browser.command("click", popup + ".mb-kp-undo")
    assert browser.evaluate("KnowledgePointState.snapshot()") == before
    assert browser.evaluate("!isEditorModified()")
    search = popup + "input[type=search]"
    browser.command("fill", search, "通项　 等比")
    hits = browser.evaluate("[...document.querySelectorAll('#mb-kp-picker-edit .mb-kp-option')].map(b=>b.dataset.code)")
    assert "1796" in hits and "1797" in hits and "1803" not in hits
    browser.command("fill", search, "等比 前n项和公式")
    browser.command("press", "Enter")
    assert browser.evaluate("KnowledgePointState.snapshot().map(row=>row.code)") == ["1796", "1803"]
    assert browser.evaluate("document.activeElement.type==='search'")
    browser.command("press", "ArrowDown")
    assert browser.evaluate("document.activeElement.dataset.code") == "1803"
    browser.command("set", "viewport", "375", "812")
    browser.command("click", popup + ".mb-kp-review")
    browser.command("click", popup + '[data-code="1796"].mb-kp-choice .mb-kp-role:nth-child(2)')
    assert browser.evaluate("KnowledgePointState.snapshot()[0].role") == "auxiliary"
    browser.command("set", "viewport", "1280", "800")
    browser.command("wait", popup + ".mb-kp-option")
    assert browser.evaluate("document.querySelector('#mb-kp-picker-edit .mb-kp-choice').checkVisibility()")
    browser.command("click", popup + ".mb-kp-done")
    assert browser.evaluate("isEditorModified() && document.activeElement.matches('#editKnowledgePointPicker .mb-kp-toggle')")
    assert len(question(browser, qid)["knowledge_points"]) == 1
    save_editor(browser)
    saved = question(browser, qid)
    points = {item['code']:item for item in saved['knowledge_points']}
    assert points["1796"] == {**before[0], "role":"auxiliary"}
    assert points["1803"]["role"] == "main"
    assert saved["category_knowledge"] == "4.3 等比数列"


def test_add_to_unlabeled_import_card_and_drop_stale_actions(browser):
    reset_bank(browser)
    browser.evaluate("""(()=>{
      selectWorkspace('import','导入中心');
      replaceParsedQuestions([1,2].map(i=>({content:'第'+i+'个合成数列题', answer_markdown:'',
        question_type:'detailed_answer',difficulty:'normal',category_compulsory:'选修二',
        category_chapter:'4. 数列',category_knowledge:'4.3 等比数列',image_paths:[]})));
      renderParsedQuestionsList(parsedQuestionsData); importPlaceholder.classList.add('hidden');
      parsedQuestionsWrapper.classList.remove('hidden');return true;
    })()""")
    initial = browser.evaluate("KnowledgePointState.snapshot()")
    browser.command("click", "#parsed-card-0 .card-knowledge-points button")
    popup = "#mb-kp-picker-import "
    browser.command("click", popup + '.mb-kp-option[data-code="1796"]')
    browser.command("click", popup + ".mb-kp-role:nth-child(2)")
    assert browser.evaluate("parsedQuestionsData[0].knowledge_points[0].role") == "auxiliary"
    assert browser.evaluate("document.querySelector('#parsed-card-0 .card-knowledge-points select').value") == 'auxiliary'
    browser.command("press", "Escape")
    assert browser.evaluate("!document.querySelector('#mb-kp-picker-import')")
    browser.command("scrollintoview", "#parsed-card-1 .card-knowledge-points button")
    browser.settle()
    browser.command("click", "#parsed-card-1 .card-knowledge-points button")
    browser.command("wait", popup + ".mb-kp-option")
    assert browser.evaluate("""(()=>{
      const old=document.querySelector('#mb-kp-picker-import .mb-kp-option');
      renderParsedQuestionsList(parsedQuestionsData);
      old.click(); return !document.querySelector('#mb-kp-picker-import') && !parsedQuestionsData[1].knowledge_points?.length;
    })()""")
    assert browser.evaluate("KnowledgePointState.snapshot()") == initial


def test_space_separated_search_matches_bank_draft_and_paper(browser):
    reset_bank(browser)
    rows = [
        dict(content="组合测试等比数列", answer_markdown="使用通项公式"),
        dict(content="通项在前，组合测试等比在后", answer_markdown=""),
        dict(content="组合测试等比数列 ![](/static/uploads/通项.png)", answer_markdown=""),
        dict(content="等差数列组合测试", answer_markdown="使用通项公式"),
    ]
    browser.evaluate("""(async()=>{
      const rows=%s;
      setLocalStorageDrafts(rows.map((q,i)=>({...q,id:'quick-'+i,updated_at:new Date().toISOString()})));
      for (const row of rows) {
        const form=new FormData();
        Object.entries({...row,content:row.content.split(' ![]')[0],question_type:'detailed_answer',difficulty:'normal'})
          .forEach(([k,v])=>form.set(k,v));
        const response=await fetch('/api/questions',{method:'POST',body:form});
        if(!response.ok) throw Error(await response.text());
      }return true;
    })()""" % json.dumps(rows, ensure_ascii=False))
    query = "组合测试　通项   等比"
    browser.command("fill", "#searchInput", query)
    browser.command("press", "Enter")
    browser.command("wait", "--fn", "questionResultSummary.textContent==='共 2 道题'")
    browser.command("click", "#sidebarTab-drafts")
    assert browser.evaluate("questionResultSummary.textContent") == '共 2 道题'
    browser.evaluate("selectWorkspace('paper','智能组卷'); true")
    browser.command("fill", "#paperFilterKeyword", query)
    browser.command("press", "Enter")
    browser.command("wait", "--fn", "!PaperStore.streamPagination.all.loading && PaperStore.bankQuestions.length===2")
