"""Drive the frozen HTTP application and native writer on two independent labs."""
import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from urllib.parse import urlencode

from PIL import Image

from .baseline import PROJECT_ROOT
from .desktop import prepare


def send(proc, request):
    proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def normalized(value):
    if isinstance(value, list):
        return [normalized(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key in ("created_at", "revision", "association_group_id") and item:
            result[key] = True
        elif key == "metadata_json":
            result[key] = json.loads(item)
        else:
            result[key] = normalized(item)
    return result


def compare(a, b, path):
    if a == b:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        if a.keys() != b.keys():
            raise AssertionError(f"{path} keys: {a.keys() ^ b.keys()}")
        for key in a:
            compare(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for index, (first, second) in enumerate(zip(a, b)):
            compare(first, second, f"{path}[{index}]")
    else:
        raise AssertionError(f"{path}: {str(a)[:160]!r} vs {str(b)[:160]!r}")


def run(old, native, project_id):
    assert json.loads(old.stdout.readline())["startup"]["__mathbankWriter"] == "python"
    count = 0
    differences = []
    revisions = (None, None)

    def request(method, path, data=None, *, status=200, confirmed=False):
        nonlocal count, revisions
        count += 1
        headers = {}
        body = b""
        if data is not None:
            if ((path.startswith("/api/questions") and path != "/api/questions/check-duplicates")
                    or path in ("/api/settings/save", "/api/format/fractions")):
                headers["content-type"] = "application/x-www-form-urlencoded"
                body = urlencode({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict))
                                  else v for k, v in data.items()}).encode()
            else:
                headers["content-type"] = "application/json"
                body = json.dumps(data, ensure_ascii=False).encode()
        if confirmed:
            headers["x-question-delete-revision"] = revisions[0]
        resp = send(old, dict(id=count, path=path, method=method, headers=headers,
                              body=base64.b64encode(body).decode()))["response"]
        first = json.loads(base64.b64decode(resp["body"]))
        other = send(native, dict(path=path, method=method, body=data,
                                  revision=revisions[1] if confirmed else None))
        second = other["body"]
        if resp["status"] != status or other["status"] != status:
            raise AssertionError((method, path, resp["status"], other["status"], status))
        if path.endswith("/delete-impact"):
            revisions = first["revision"], second["revision"]
        if status == 200:
            try:
                compare(normalized(first), normalized(second), f"{method} {path}")
            except AssertionError as exc:
                differences.append(str(exc))
        return first

    cases(request)
    item = {**CARD, "import_project_id": project_id, "import_card_id": "question-1",
            "import_draft_revision": 1}
    request("POST", "/api/questions", {**item, "import_draft_revision": 9}, status=409)
    request("POST", "/api/questions", {**item, "content": "未保存的稿件"}, status=409)
    created = request("POST", "/api/questions", item)
    replay = request("POST", "/api/questions", item)
    assert replay["question"]["id"] == created["question"]["id"]
    request("POST", "/api/questions", {**item, "content": "已入库后修改"}, status=409)
    path = f"/api/questions/{created['question']['id']}"
    request("GET", path + "/delete-impact")
    request("DELETE", path, confirmed=True)
    request("POST", "/api/questions", item, status=410)
    if differences:
        raise AssertionError("\n".join(dict.fromkeys(differences)))
    print(f"{count} paired requests passed", flush=True)


IMAGE = "0123456789abcdef0123456789abcdef.png"
TEMP = "abcdef0123456789abcdef0123456789.png"
CARD = dict(content="工程题 $x+1>0$", question_type="detailed_answer", difficulty="normal",
            answer_markdown="解得 $x>-1$。", source="工程 | 例3.1", knowledge_points=[{"code": "1015"}])


def cases(call):
    fraction_cases(call)
    conf = call("GET", "/api/settings")
    fields = {k: v for k, v in conf.items() if isinstance(v, str) and k not in ("mineru_homepage", "mineru_api_docs")}
    chosen = {**fields, "prefer_solve_model": "offline-test", "classify_quality": "precise",
              "zhongzhan_gpt_key": "test-only-synthetic", "zhongzhan_gpt_ocr_model": "custom-version-1 (high)",
              "zhongzhan_gpt_api_protocol": "responses", "mineru_api_token": "dummy-test", "mineru_pdf_figures": "true"}
    call("POST", "/api/settings/save", chosen)
    updated = call("GET", "/api/settings")
    assert updated["zhongzhan_gpt_key"] == "test••••etic"
    call("POST", "/api/settings/save", {**chosen, "zhongzhan_gpt_key": updated["zhongzhan_gpt_key"],
                                        "mineru_api_token": updated["mineru_api_token"]})
    call("GET", "/api/settings")
    call("POST", "/api/settings/save", {"zhongzhan_gpt_api_protocol": "invalid"}, status=400)
    a = call("GET", "/api/config/metadata")
    pic = f"/static/uploads/{IMAGE}"
    one = dict(content=f"函数 $f(x)=x^2$ ![图]({pic})", question_type="detailed_answer",
               difficulty="normal", answer_markdown="解答", review="参见例2.1及2.2。",
               source="合成教材 | 例2.3", category_compulsory="必修一",
               category_chapter="1. 集合与常用逻辑用语", category_knowledge="1.1 集合的概念",
               knowledge_points=[dict(code="1015", status="suggested", evidence={"page": 5})],
               image_layouts={IMAGE: dict(align="left", size="medium")}, image_paths=[pic])
    two = dict(content="证明 $1+1=2$。", question_type="detailed_answer", difficulty="challenge",
               source="合成教材 | 例2.1")
    call("POST", "/api/questions", one)
    call("POST", "/api/questions", two)
    for path in ("categories", "sources", "config/sub-knowledge", "knowledge-points?q=%231015",
                 "knowledge-points?version_code=B&limit=2&offset=4", "knowledge-points?limit=20", "knowledge-points",
                 "questions/association-candidates", "questions/association-candidates?exclude_id=2&page=7",
                 "questions/association-candidates?seq_num=2", "questions/association-candidates?q=%25"):
        call("GET", "/api/" + path)
    call("GET", "/api/config/sub-knowledge?" + urlencode({"compulsory": "必修一"}))
    call("GET", "/api/knowledge-points?" + urlencode({"knowledge": "1.1 集合的概念"}))
    duplicates = "/api/questions/check-duplicates"
    for batch in ([one, two, {**one, "client_key": "same"}],
                  [{**two, "exclude_id": 2}, {**two, "content": "证明 $1+1=3$。"}],
                  [{**one, "image_paths": ["/static/uploads/missing.png"]}, one],
                  [{"content": "已知函数 $f(x)=2x+1$，若 $f(x)=5$，则 $x$ 的值为多少？"},
                   {"content": "已知函数 $f(x)=2x+1$，若 $f(x)=6$，则 $x$ 的值为多少？"}]):
        call("POST", duplicates, {"items": batch})
    call("POST", duplicates, {"items": []}, status=400)
    call("POST", duplicates, {"items": [{**two, "exclude_id": -1}]}, status=400)
    call("GET", "/api/questions/1")
    call("POST", "/api/questions/1/figure_layout", dict(figure_align="center", figure_size="large"))
    call("POST", "/api/questions/1/figure_align", dict(figure_align="bottom_left"))
    call("POST", "/api/questions/1/associate", dict(target_id=2))
    call("GET", "/api/questions/2/associated")
    call("DELETE", "/api/questions/2/associated")
    call("PUT", "/api/questions/2", {**two, "content": "修改后 $x_1$"})
    call("GET", "/api/stats")
    call("GET", "/api/paper/questions?ids=2,1")
    paper = dict(title="合成卷", paper_type="exam_19", questions=[dict(id=1, score=7), dict(id=2, score=12, solution_space_lines=4)])
    call("POST", "/api/paper/save", paper)
    call("GET", "/api/papers")
    call("GET", "/api/papers/1")
    for version in "BSNHX":
        preset = call("GET", f"/api/config/curriculum-presets/{version}")
        call("POST", "/api/config/metadata", preset["metadata"])
        call("GET", "/api/questions/1")
    call("POST", "/api/config/metadata", a)
    call("GET", "/api/questions/2/delete-impact")
    call("PUT", "/api/questions/2", two)
    call("DELETE", "/api/questions/2", confirmed=True, status=409)
    call("GET", "/api/questions/2/delete-impact")
    call("DELETE", "/api/questions/2", confirmed=True)
    call("GET", "/api/questions/1")
    call("GET", "/api/papers")
    call("DELETE", "/api/papers/1")
    call("GET", "/api/questions/1")
    for raw in (
        r"已知$x>0$，则$x$的最小值为\_\_\_\_。",
        r"则$S_n = \_$。",
        r"已知 $x=1$，则结果为 $\fillin$。",
        r"结果为 $$\fillin[width=2cm][$x^2$]$$。",
        r"结果为\fillin\underline{▲}\fillin．",
        r"结果为____\underline{▲}____．",
        r"源码`\_\_\_\_`。链接 https://example.test/a___b/\_\_\_\_ 。"
        r"字面\verb|\_\_\_\_|与\detokenize{a\_b}。数学$a_n+a_{n+1}+a_{\_\_\_\_}$；强调$\underline{a_n}$。"
        r"保留\fillin[2cm][a_n]及$\frac{\fillin}{2}$、\%\#\&\{\}\$。真实填写$x=\_\_\_\_$。",
        r"参考例 2．6及2.7。`例2.8` https://x.test/例2.9 $\text{例2.12}$ "
        r"\(例2.13\) \begin{tikzpicture}例2.14\end{tikzpicture} 参照变式题 1.2.3。",
        "见例2.6～2.9、例x和变式1。再见例2.6和2.7",
        "见例2.6..7",
    ):
        item = dict(content=raw, question_type="fill_in_blank", difficulty="normal", source="合成教材 | 例5.3")
        saved = call("POST", "/api/questions", item)
        call("PUT", f"/api/questions/{saved['question']['id']}", {**item, "content": raw + r" 邻式$a_n+a_{n+1}$。"})
    url = "/static/uploads/tmp/" + TEMP
    temporary = dict(content=f"保留 `![图]({url})`，展示 ![图]({url})", question_type="detailed_answer",
                     difficulty="normal", image_paths=[url], image_layouts={url: dict(align="right", size="large")})
    call("POST", "/api/questions", temporary)
    call("POST", "/api/questions", temporary)
    call("POST", "/api/questions", {**temporary, "image_paths": ["/static/uploads/tmp/" + IMAGE]}, status=400)
    tikz = dict(id="draw-1", image_path=pic, reference_image_path=url, tikz_code=r"\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}")
    call("POST", "/api/questions", {**two, "content_tikz_assets": [tikz]})
    call("POST", "/api/questions", {**two, "content_tikz_assets": [tikz, tikz]}, status=400)


def fraction_cases(call):
    """Use every original parametrized editor example, including source protections."""
    import itertools
    import runpy
    suite = runpy.run_path(str(PROJECT_ROOT / "tests/test_fraction_style.py"))

    def normalize(source):
        return call("POST", "/api/format/fractions", {"text": source})["text"]

    for name, test in suite.items():
        if not name.startswith("test_"):
            continue
        test.__globals__["normalize_fraction_style"] = normalize
        axes = []
        for mark in getattr(test, "pytestmark", ()):
            assert mark.name == "parametrize"
            keys = mark.args[0].split(",")
            axes.append([dict(zip(keys, (item,) if len(keys) == 1 else item))
                         for item in mark.args[1]])
        for parts in itertools.product(*axes):
            test(**{k: v for part in parts for k, v in part.items()})


def check_records(original, candidate):
    def rows(root, table):
        database = root / "math_question_bank.db"
        conn = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            data = []
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                item = dict(row)
                for key in ("created_at", "updated_at"):
                    item.pop(key, None)
                for key in ("image_paths", "image_layouts", "content_tikz_assets", "answer_tikz_assets",
                            "aliases", "visible_image_hashes", "tikz_hashes", "evidence", "scope", "evidence_source", "origin", "reason"):
                    if key in item and table != "question_references":
                        item[key] = json.loads(item[key])
                data.append(normalized(item))
            return data
        finally:
            conn.close()

    for table in ("questions", "question_fingerprints", "question_curriculums", "question_knowledge_points",
                  "question_source_labels", "question_references", "paper_questions", "papers",
                  "knowledge_points", "knowledge_point_curriculums", "question_sub_knowledge",
                  "document_import_receipts", "library_import_receipts"):
        compare(rows(original, table), rows(candidate, table), table)
    for root in (original, candidate):
        uploads = root / "static/uploads"
        assert (uploads / TEMP).read_bytes() == (uploads / "tmp" / TEMP).read_bytes()
        assert (uploads / IMAGE).read_bytes() != (uploads / "tmp" / IMAGE).read_bytes()
    print("Stored rows, promoted images and database integrity passed")


def main():
    original, candidate = prepare(), prepare(True)
    from mathbank.document_projects import DocumentProjectStore
    projects = ".system_generated/document_projects"
    store = DocumentProjectStore(original / projects)
    project_id = store.create(b"%PDF-synthetic", "合成文件.pdf", {}, {})["project_id"]
    store.save_draft(project_id, {"questions": [{**CARD, "project_card_id": "question-1"}]}, 0)
    shutil.copytree(original / projects, candidate / projects)
    for root in original, candidate:
        uploads = root / "static" / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (37, 19), "white").save(uploads / IMAGE)
        (uploads / "tmp").mkdir(exist_ok=True)
        for name in (IMAGE, TEMP):
            Image.new("RGB", (40, 30), "blue").save(uploads / "tmp" / name)
    binary = PROJECT_ROOT / "native/target/debug/examples" / ("writer_probe.exe" if os.name == "nt" else "writer_probe")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    kwargs = dict(text=True, encoding="utf-8", stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
    with subprocess.Popen([sys.executable, "-I", "-B", "-u", "-X", "utf8",
                           PROJECT_ROOT / "native/client/sidecar.py"], cwd=original, stderr=subprocess.DEVNULL, **kwargs) as old, \
            subprocess.Popen([binary, candidate], **kwargs) as native:
        try:
            run(old, native, project_id)
        finally:
            old.stdin.close()
            native.stdin.close()
    assert old.returncode == native.returncode == 0
    check_records(original, candidate)


if __name__ == "__main__":
    main()
