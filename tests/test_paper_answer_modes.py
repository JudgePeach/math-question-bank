"""The teacher layout must not change student copies, numbering or asset ownership."""

from copy import deepcopy
from io import BytesIO
import os
import re
from zipfile import ZipFile

from docx import Document
from PIL import Image
import pytest

from mathbank import paper_export_api
from mathbank.paper_helper import build_latex_document, compile_tex_to_pdf
from mathbank.word_export_helper import build_word_document


def _items():
    return [
        {"question": {"id": n, "content": f"题干{n}。", "answer_markdown": answer,
                      "question_type": kind, "review": "仅供教师评析"}, "solution_space_lines": 10}
        for n, kind, answer in (
            (1, "detailed_answer", "推导甲。"), (2, "single_choice", "选择乙。"),
            (3, "fill_in_blank", ""), (4, "multi_choice", "选择丁。"),
        )
    ]


def _word_text(data):
    return "\n".join(p.text for p in Document(BytesIO(data)).paragraphs)


@pytest.mark.parametrize("paper_type", ["exam", "quiz", "exam_19"])
@pytest.mark.parametrize("mode", ["answers_only", "with_questions"])
def test_teacher_copies_follow_the_paper_and_exclude_working_space(paper_type, mode):
    items = _items()
    if paper_type != "exam_19":
        items.append({"question": {"id": 5, "content": "题干5。", "question_type": "proof",
                                    "answer_markdown": "证明戊。"}})
    original = deepcopy(items)
    options = dict(answer_mode=mode, include_answers=True, section_order=["proof", "detailed_answer"],
                   question_types=[{"value": "proof", "label": "证明题"}])
    tex = build_latex_document("三角函数", "", paper_type, items, **options)
    docx, _ = build_word_document("三角函数", "", paper_type, items, **options)
    word = _word_text(docx)
    expected = [(2, "选择乙"), (4, "选择丁"), (3, "暂无答案与解析"), (1, "推导甲")]
    numbers = [1, 9, 12, 15]
    if paper_type != "exam_19":
        expected = [(5, "证明戊"), expected[-1], *expected[:-1]]
        numbers = [1, 2, 3, 4, 5]
        assert "证明题" in tex and "证明题" in word
    assert [int(n) for n in re.findall(r"% MathBank-Question-Number: (\d+)", tex)] == numbers
    number_pattern = r"^(\d+)\. " if mode == "answers_only" else r"^(\d+)\. (?:（\d+\s分）\n)?题干"
    assert [int(n) for n in re.findall(number_pattern, word, re.M)] == numbers
    for output in (tex, word):
        cursor = 0
        for index, answer in expected:
            if mode == "with_questions":
                cursor = output.index(f"题干{index}", cursor)
            cursor = output.index(answer, cursor)
            assert output.count(answer) == 1
        assert "仅供教师评析" not in output
        if mode == "answers_only":
            assert not re.search(r"题干\d+|答题卡|考试用时|注意事项", output)
    assert r"\mathbanksolutionlines{10}" not in tex
    assert "w:pageBreakBefore" not in Document(BytesIO(docx))._element.xml
    assert items == original


def test_answer_assets_are_selected_before_rendering(tmp_path):
    items = _items()[:1]
    for name, color in (("stem", "blue"), ("answer", "red")):
        Image.new("RGB", (50, 30), color).save(tmp_path / f"{name}.png")
    items[0]["question"].update(content="题干 ![](/static/uploads/stem.png)",
                                answer_markdown="解答 ![](/static/uploads/answer.png)",
                                image_paths=["/static/uploads/stem.png", "/static/uploads/answer.png"])
    for include, mode, names in [(False, "answers_only", ["stem"]),
                                  (True, "answers_only", ["answer"]),
                                  (True, "with_questions", ["stem", "answer"])]:
        options = dict(include_answers=include, answer_mode=mode)
        tex = build_latex_document("配图练习", "", "quiz", items, **options)
        data, diag = build_word_document("配图练习", "", "quiz", items, uploads_dir=tmp_path, **options)
        assert diag["missing_images"] == 0
        with ZipFile(BytesIO(data)) as docx:
            media = [docx.read(path) for path in docx.namelist() if path.startswith("word/media/")]
            assert media == [(tmp_path / f"{name}.png").read_bytes() for name in names]
        assert re.findall(r"(stem|answer)\.png", tex) == names


@pytest.mark.parametrize("mode", ["answers_only", "with_questions"])
def test_saved_mode_and_all_export_endpoints(client, db_session, monkeypatch, mode):
    from main import LOCAL_TOKEN
    from mathbank.database import Question

    question = Question(content="原题文", answer_markdown="参考结论", question_type="detailed_answer")
    db_session.add(question)
    db_session.commit()
    headers = {"X-Local-Token": LOCAL_TOKEN}
    payload = {"title": "排版验证", "paper_type": "quiz", "answer_mode": mode,
               "questions": [{"id": question.id, "content_override": "本卷题文", "solution_space": 5}]}
    response = client.post("/api/paper/save", headers=headers, json=payload)
    assert response.status_code == 200
    detail = client.get(f"/api/papers/{response.json()['paper_id']}").json()["data"]
    assert detail["answer_mode"] == mode
    assert detail["questions"][0]["content_override"] == "本卷题文"
    assert detail["questions"][0]["question"]["content"] == "原题文"

    def export(route, **extra):
        response = client.post(f"/api/paper/export/{route}", headers=headers, json={**payload, **extra})
        assert response.status_code == 200, response.text[:200]
        return response.content

    def check(student, teacher):
        assert "参考结论" not in student and "本卷题文" in student
        assert "参考结论" in teacher and ("本卷题文" in teacher) == (mode == "with_questions")
        assert "原题文" not in student + teacher

    compiled = []

    def compile_pdf(source, images):
        compiled.append(source)
        return b"%PDF-1.7\n", ""

    monkeypatch.setattr(paper_export_api, "compile_tex_to_pdf", compile_pdf)
    for route in ("tex", "bundle"):
        with ZipFile(BytesIO(export(route))) as package:
            check(package.read("试卷正文.tex").decode(), package.read("参考答案与解析.tex").decode())
    check(*compiled)
    export("pdf", target="paper")
    export("pdf", target="answers")
    check(*compiled[-2:])
    assert compiled[:2] == compiled[2:]
    with ZipFile(BytesIO(export("word"))) as package:
        student, teacher = [path for path in package.namelist() if path.endswith(".docx")]
        assert ("_参考答案与解析" in teacher) == (mode == "answers_only")
        check(_word_text(package.read(student)), _word_text(package.read(teacher)))
    check(*[_word_text(export("word", as_single_docx=True, include_answers=include)) for include in (False, True)])
    for path in ("save", "export/tex", "export/bundle", "export/pdf", "export/word"):
        invalid = {**payload, "answer_mode": "unknown", "target": "answers"}
        assert client.post(f"/api/paper/{path}", headers=headers, json=invalid).status_code == 400


@pytest.mark.skipif(os.environ.get("MATHBANK_TEST_EXPORT_NATIVE") != "1", reason="requires XeLaTeX")
@pytest.mark.parametrize("mode", ["answers_only", "with_questions"])
def test_native_answer_pdf_has_visible_numbers_and_formulas(mode):
    import pymupdf

    items = _items()
    items[0]["question"]["answer_markdown"] += r" $x=\frac{17}{23}$。"
    tex = build_latex_document("考试练习", "", "exam_19", items, include_answers=True, answer_mode=mode)
    data, log = compile_tex_to_pdf(tex, [])
    assert data, log[-1800:]
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        text = "".join("".join(page.get_text().split()) for page in pdf)
    assert ("题干" in text) == (mode == "with_questions")
    offsets = [text.index(token) for token in ("1.", "选择乙", "9.", "选择丁", "12.", "暂无答案与解析",
                                              "15.", "推导甲", "17", "23")]
    assert offsets == sorted(offsets)
