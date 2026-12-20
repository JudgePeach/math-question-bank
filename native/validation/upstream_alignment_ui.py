"""Fixed-upstream Word and cross-field search checks in actual Windows WebView2."""
import argparse
from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from docx import Document
from docx.oxml import parse_xml

from .p10_pdf_window import evaluate, wait
from .p10_recovery_ui import app
from .p10_word_ui import CREATE_FIXTURE


ROOT = Path(__file__).resolve().parents[2]
UPSTREAM = "d63496f1fed2dbcb891cac176ecb3d2d5f0212b3"
MATH = "http://schemas.openxmlformats.org/officeDocument/2006/math"
Q = lambda value: json.dumps(value, ensure_ascii=False)


def good_word(temp):
    def run(text):
        return f"<m:r><m:t>{text}</m:t></m:r>"

    def text(node, s):
        return f"<m:{node}>" + run(s) + f"</m:{node}>"

    formulas = [
        "<m:bar>" + text("e", "AB") + "</m:bar>",
        "<m:groupChr>" + text("e", "a+b") + "</m:groupChr>",
        "<m:d><m:dPr><m:begChr/><m:sepChr/></m:dPr>" + text("e", "a") + text("e", "b") + "</m:d>",
        '<m:rad><m:radPr><m:degHide m:val="0"/></m:radPr>' + text("deg", "3") + text("e", "x") + "</m:rad>",
    ]
    path = temp/"word-fixture.docx"
    doc = Document()
    for index, expression in enumerate(formulas, 1):
        p = doc.add_paragraph(f"{index}. 上游兼容公式合成样本 ")
        p._p.append(parse_xml(f'<m:oMath xmlns:m="{MATH}">{expression}</m:oMath>'))
        p.add_run("。")
    doc.save(path)
    return path


def oracle(temp, docx):
    # Use the pinned upstream sources, not the earlier frozen comparator or
    # source files in this worktree. Never start the old server or a provider.
    reference = temp/"upstream"
    reference.mkdir()
    archive = subprocess.check_output(["git", "archive", "--format=zip", UPSTREAM, "--", "mathbank"], cwd=ROOT)
    with ZipFile(BytesIO(archive)) as z:
        z.extractall(reference)
    assets = temp/"reference-assets"
    assets.mkdir()
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON", "OPENAI_", "ANTHROPIC_"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    env["PYTHONUTF8"] = "1"
    script = """import json,sys
from pathlib import Path
from mathbank import docx_helper
assert Path(docx_helper.__file__).resolve().is_relative_to(Path.cwd())
result=docx_helper.extract_docx_markdown(Path(sys.argv[1]).read_bytes(),output_dir=Path(sys.argv[2]))
print(json.dumps(dict(success=result['success'], markdown=result['markdown'])))
"""
    return json.loads(subprocess.check_output(
        [sys.executable,"-B","-c",script,str(docx),str(assets)],cwd=reference,env=env
    ))


def word(page, file, expected):
    assert evaluate(page, CREATE_FIXTURE)
    payload = Q(b64encode(file.read_bytes()).decode("ascii"))
    assert evaluate(page, f"fixtureInstall({payload},'上游公式对照.docx'); fixtureClickStart(); true")
    extraction = wait(lambda: evaluate(page, """
      fixtureCalls.find(call=>call.path.endsWith('/word-source') && call.status===200)?.body?.extraction
    """))
    assert extraction["reviews"] == [], extraction["reviews"]
    for expression in expected:
        assert expression in extraction["markdown"], (expression, extraction["markdown"])
        assert evaluate(page, f"fixturePanel.innerText.includes({Q(expression)})"), expression
    assert evaluate(page,"(async()=> (await (await fetch('/api/stats')).json()).total_count===0)()")
    print("WebView2 Word picker: upstream bar, group, suppressed delimiter and visible radical match; no question inserted.",flush=True)


def search(page):
    ids = evaluate(page, """(async()=>{
      const samples=[
        ['合成甲：证明等比数列的数项关系。','归纳后写通项公式。','课堂甲'],
        ['合成乙：等差数列的递推与公差。','直接写出通项。','课堂乙'],
        ['合成丙：通项与等比中项相互转化。','','教师材料'],
        ['合成丁：求等比数列前五项的和。','相消法解。','补充课'],
      ];
      const ids=[];
      for(const [content,answer_markdown,source] of samples){
        const data=new FormData();
        for(const [k,v] of Object.entries({content,answer_markdown,source,question_type:'detailed_answer',difficulty:'normal'}))
          data.set(k,v);
        const r=await fetch('/api/questions',{method:'POST',body:data});
        if(!r.ok)throw Error(await r.text());
        ids.push((await r.json()).question.id);
      }
      return ids;
    })()""")
    assert len(set(ids)) == 4
    assert evaluate(page, """document.getElementById('appNavBank').click();
      const input=document.getElementById('searchInput');
      input.value='通项　等比';input.dispatchEvent(new Event('input',{bubbles:true}));true""")
    shown = wait(lambda: evaluate(page, f"""(() => {{
      const cards=[...document.querySelectorAll('#questionsList [data-id]')].map(el=>Number(el.dataset.id));
      const expected={Q(sorted([ids[0],ids[2]]))};
      return cards.length===2 && [...cards].sort((a,b)=>a-b).every((id,i)=>id===expected[i]) ? cards : null;
    }})()"""))
    assert set(shown) == {ids[0], ids[2]}
    status = evaluate(page, """(async()=>{
      const read=async params=>{
        const response=await fetch('/api/questions?'+new URLSearchParams({page:'1',...params}));
        if(!response.ok)throw Error(await response.text());
        return response.json();
      };
      const sample=await read({q:'通项 等比',page:'1',page_size:'1',sort:'asc'});
      const exact=await read({q:'#2'});
      const include=JSON.stringify({field:'answer_markdown',operator:'exclude',keyword:'公式'});
      const exclude=await read({q:'等比 通项',search_rule:include});
      return [sample.total,sample.items.map(q=>q.id),exact.items.map(q=>q.id),exclude.items.map(q=>q.id)];
    })()""")
    assert status == [2,[ids[0]],[ids[1]],[ids[2]]], status
    print("WebView2 question search: all terms across fields, Unicode whitespace, paging, field exclusion and strict # display lookup.",flush=True)


def main(binary):
    with tempfile.TemporaryDirectory(prefix="MathBank 上游入口对照 ", ignore_cleanup_errors=True) as directory:
        temp = Path(directory)
        exe = Path(shutil.copy2(binary, temp/"MathBank.exe"))
        file = good_word(temp)
        reference = oracle(temp, file)
        expected = (r"\underline{AB}",r"\underbrace{a+b}",r"\left.ab\right)",r"\sqrt[3]{x}")
        assert reference["success"] and all(token in reference["markdown"] for token in expected), reference
        with app(exe, temp/"synthetic", new=True) as page:
            word(page, file, expected)
            search(page)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    main(parser.parse_args().binary)
