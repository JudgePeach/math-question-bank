"""Exercise the actual CLI in disposable source copies, never the live library."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cli(tmp_path):
    for directory in ("scripts", "mathbank"):
        shutil.copytree(
            ROOT / directory, tmp_path / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.db", ".env", "resources" if directory == "scripts" else "never-match"),
        )
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    environment.pop("PYTHONPATH", None)

    def python(source):
        result = subprocess.run(
            [sys.executable, "-B", "-c", textwrap.dedent(source)],
            cwd=tmp_path, env=environment, text=True, capture_output=True, timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    python(r'''
        import base64, json
        from pathlib import Path
        from mathbank.database import Base, engine, SessionLocal, Question, KnowledgePoint, QuestionKnowledgePoint
        Base.metadata.create_all(engine)
        db = SessionLocal()
        point = KnowledgePoint(code='1136', name='判断或证明函数的单调性', original_name='单调性证明', source='custom')
        point.aliases = ['递增函数证明']
        db.add(point)
        first = Question(id=1, content='完整题干 $f(x)=x^2$，证明给定区间的性质。',
            category_compulsory='必修一', category_chapter='第三章', category_knowledge='3.2',
            question_type='detailed_answer', difficulty='normal', source='甲讲义｜教师版',
            answer_markdown='独立解析甲', review='原书错印说明甲', association_group_id='linked',
            tags='自定义标签甲')
        first.image_paths = ['/static/uploads/standalone.png']
        first.answer_tikz_assets = [{'image_path':'/static/uploads/teacher-only.png', 'tikz_code':'draw(0,0)--(1,1);'}]
        second = Question(id=2, content='完整题干乙 ' + '条件不应截断。' * 40 + '平行四边形▱',
            question_type='detailed_answer', difficulty='challenge', source='乙讲义',
            answer_markdown='独立解析乙', review='评析乙', association_group_id='linked')
        db.add_all([first, second]); db.flush()
        db.add(QuestionKnowledgePoint(question_id=1, point_code='1136', role='main',
            status='confirmed', evidence=json.dumps({'excerpt':'给定区间'}),
            origin=json.dumps({'trace':'审计依据仅按需'})))
        db.commit(); db.close()
        path = Path('static/uploads'); path.mkdir(parents=True)
        (path / 'standalone.png').write_bytes(base64.b64decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1ZkAAAAASUVORK5CYII='))
    ''')

    def run(*arguments, expected=0):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "scripts.search_questions", *arguments],
            cwd=tmp_path, env=environment, text=True, capture_output=True, timeout=30,
        )
        assert result.returncode == expected, result.stdout + result.stderr
        return result

    run.python = python
    run.root = tmp_path
    return run


def test_legacy_markdown_keeps_full_stem_and_answer_opt_in(cli):
    output = cli("-q", "完整题干乙", "-n", "1").stdout
    assert "条件不应截断。" * 40 in output
    assert "独立解析乙" not in output and "评析乙" not in output
    output = cli("-d", "normal", "-a").stdout
    assert "独立解析甲" in output and "原书错印说明甲" in output
    assert "常规题" in output and "### 题目 #1" in output
    assert "teacher-only.png" not in cli("-d", "normal").stdout
    assert "teacher-only.png" in output


def test_json_candidates_and_total_do_not_dump_teacher_content(cli):
    result = json.loads(cli("--format", "json", "-n", "1").stdout)
    assert result["total"] == 2 and len(result["items"]) == 1
    assert result["next_page"] == 2
    candidate = result["items"][0]
    assert "content_preview" in candidate
    assert not {"content", "answer_markdown", "review"}.intersection(candidate)
    assert candidate["seq_num"] == 2 and not {"id", "association_group_id"}.intersection(candidate)
    markdown = cli("-n", "1").stdout
    assert "总命中 2，本次返回 1" in markdown


def test_knowledge_alias_retrieval_catalog_and_source_filters(cli):
    result = json.loads(cli("--knowledge-query", "递增函数证明", "--source", "甲讲义", "--format", "json").stdout)
    assert result["total"] == 1 and result["items"][0]["seq_num"] == 1
    result = json.loads(cli("--knowledge-point", "1136", "--format", "json").stdout)
    assert [item["seq_num"] for item in result["items"]] == [1]
    catalog = json.loads(cli("--catalog", "--knowledge-query", "递增函数证明", "--format", "json").stdout)
    assert catalog["items"][0]["code"] == "1136"


def test_selected_teaching_detail_keeps_review_and_reports_missing(cli):
    result = json.loads(cli("--ids", "1,999", "--format", "json").stdout)
    assert result["missing_count"] == 1
    assert not {"requested_ids", "missing_ids"}.intersection(result)
    detail = result["items"][0]
    assert detail["content"].startswith("完整题干")
    assert detail["answer_markdown"] == "独立解析甲"
    assert detail["review"] == "原书错印说明甲"
    assert "origin" not in detail["knowledge_points"][0]
    evidence = json.loads(cli("--ids", "1", "--profile", "evidence", "--format", "json").stdout)
    assert evidence["items"][0]["knowledge_points"][0]["origin"] == {"trace": "审计依据仅按需"}
    markdown = cli("--ids", "1,999").stdout
    assert "原书错印说明甲" in markdown and "未找到 1 道指定题目" in markdown
    assert "999" not in markdown and "关联组 ID" not in markdown


def test_assets_include_independent_figure_and_local_readable_path(cli):
    result = json.loads(cli("--assets", "--ids", "1", "--format", "json").stdout)
    asset = next(asset for asset in result["items"][0]["assets"]
                 if str(asset.get("url", "")).endswith("standalone.png"))
    assert asset["exists"] is True
    assert Path(asset["local_path"]).is_file()
    assert "standalone.png" in cli("--assets", "--ids", "1").stdout


def test_cli_displays_and_looks_up_web_numbers_in_global_order(cli):
    cli.python('''
        import hashlib
        from mathbank.database import Question, QuestionCurriculum, QuestionReference, SessionLocal
        with SessionLocal() as db:
            first = db.get(Question, 1)
            first.display_order = 40
            db.get(Question, 2).display_order = 30
            db.add(Question(id=9, content='另一道题', display_order=10))
            reference_text = '见例1.2'
            first.review = '原书错印说明甲。' + reference_text
            db.add(QuestionReference(
                id=8151, source_question_id=1, target_question_id=2, field='review',
                start=len(first.review) - len(reference_text), end=len(first.review), text=reference_text,
                field_sha256=hashlib.sha256(first.review.encode()).hexdigest(), resolution_state='resolved',
            ))
            db.add(QuestionCurriculum(id=8191, question_id=1, version_code='B', knowledge='函数性质'))
            db.commit()
    ''')
    database = cli.root / "math_question_bank.db"
    before = hashlib.sha256(database.read_bytes()).hexdigest()

    search = ("-d", "normal", "--source", "甲讲义")
    output = cli(*search).stdout
    assert "### 题目 #3\n" in output and "关联组 ID" not in output
    candidate, = json.loads(cli(*search, "--format", "json").stdout)["items"]
    assert candidate["seq_num"] == 3 and "id" not in candidate

    detail = json.loads(cli("--seq-nums", "#3,9", "--seq-nums", "1", "--format", "json").stdout)
    assert detail["requested_seq_nums"] == [3, 9, 1] and detail["missing_seq_nums"] == [9]
    assert [item["seq_num"] for item in detail["items"]] == [3, 1]
    assert detail["items"][0]["answer_markdown"] == "独立解析甲"
    assert detail["items"][1]["content"] == "另一道题"
    reference, = detail["items"][0]["question_references"]
    assert reference["seq_num"] == 2 and reference["text"] == "见例1.2" and reference["status"] == "resolved"
    assert not {"id", "source_question_id", "target_question_id"}.intersection(reference)
    mapping, = detail["items"][0]["curriculum_mappings"]
    assert mapping["knowledge"] == "函数性质" and not {"id", "question_id"}.intersection(mapping)
    output = cli("--seq-nums", "3,9").stdout
    assert "未找到题号 #9" in output and "### 题目 #3" in output

    asset, = json.loads(cli("--seq-nums", "3", "--assets", "--format", "json").stdout)["items"]
    assert asset["seq_num"] == 3 and "id" not in asset
    assert any(item["url"].endswith("/standalone.png") for item in asset["assets"] if item["url"])
    assert "### 题目 #3" in cli("--assets", "--ids", "1").stdout
    related = json.loads(cli("-r", "1", "--format", "json").stdout)
    assert related["related_status"] == "found" and "related_to" not in related
    assert [item["seq_num"] for item in related["items"]] == [2]
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_keyword_filters_precede_count_and_pagination(cli):
    cli.python(r'''
        from mathbank.database import Question, SessionLocal
        with SessionLocal() as db:
            for qid, content, answer, source in (
                (3, '函数 100%_ $x=1$ ![图示](/static/uploads/模拟卷.png)', '用换元', None),
                (4, '函数 100%_ $x=1$', '用换元', '模拟卷'),
                (5, '函数 100%_ $x=1$', '用换元', '真题'),
                (6, '函数 100%_ $x=1$', '用换元，评析标记', '真题'),
                (7, '函数 100A_ $x=1$', '用换元', '真题'),
                (8, '函数 100%_ $x=1$', '用配方', '真题'),
            ):
                db.add(Question(id=qid, content=content, answer_markdown=answer, source=source,
                                difficulty='normal', question_type='detailed_answer'))
            db.commit()
    ''')
    arguments = (
        "--include", "content= 100%_ ", "--include", "answer_markdown=换元", "--include", "content=x=1",
        "--exclude", "模拟卷", "--exclude", "answer_markdown=评析标记",
        "--type", "detailed_answer", "-q", "函数", "--sort", "asc", "-n", "1", "--format", "json",
    )
    first = json.loads(cli(*arguments).stdout)
    second = json.loads(cli(*arguments, "--page", "2").stdout)
    assert first["total"] == second["total"] == 2
    assert first["next_page"] == 2 and second["next_page"] is None
    assert [item["seq_num"] for item in first["items"] + second["items"]] == [3, 5]


@pytest.mark.parametrize("arguments", [
    ("--ids", "1,bad"), ("--ids", "0"), ("--assets",),
    ("--page", "0"), ("--ids", "1", "--source", "甲"),
    ("--profile", "candidate", "-a"),
    ("--page", "bad"), ("--profile", "bad"),
    ("--ids", "1", "--page", "2"),
    ("--assets", "--ids", "1", "--source", "甲"),
    ("--capabilities", "-q", "甲"),
    ("--catalog", "--source", "甲"),
    ("--seq-nums", "1", "--ids", "1"),
    ("--seq-nums", "#1,1"),
    ("--seq-nums", "#0"),
    ("--seq-nums", "1", "--exclude", "甲"),
    ("--catalog", "--include", "甲"),
    ("--include", "id=1"),
    ("--exclude", "source= "),
    ("--include", "content=" + "字" * 65),
    ("--exclude", "甲") * 9,
])
def test_json_validation_is_machine_readable(cli, arguments):
    result = cli(*arguments, "--format", "json", expected=2)
    error = json.loads(result.stdout)
    assert error["status"] == "error" and error["error"]["message"]
    assert not result.stderr


def test_legacy_python_tuple_group_and_unlimited_are_preserved(cli):
    result = json.loads(cli.python('''
        import json
        from scripts.search_questions import search_questions, get_association_group
        rows = search_questions(limit=-1)
        assert len(rows) == 2 and all(isinstance(row, tuple) and len(row) == 12 for row in rows)
        assert rows[0][8] == '独立解析乙'
        assert search_questions(limit=0) == []
        assert get_association_group(1) == 'linked'
        assert get_association_group(999) is None
        related = search_questions(associated_to_id=1)
        assert [row[0] for row in related] == [2]
        print(json.dumps({'count':len(rows)}))
    '''))
    assert result["count"] == 2
    result = json.loads(cli("-n", "-1", "--format", "json").stdout)
    assert result["total"] == len(result["items"]) == 2


def test_cli_never_mutates_database_and_empty_search_is_success(cli):
    database = cli.root / "math_question_bank.db"
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    for arguments in (("--capabilities",), ("--catalog",), ("--ids", "1"),
                      ("--assets", "--ids", "1"), ("-q", "不存在内容")):
        result = json.loads(cli(*arguments, "--format", "json").stdout)
    assert result["total"] == 0 and result["items"] == []
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before


def test_large_legacy_limits_and_pages_preserve_order(cli):
    cli.python('''
        from mathbank.database import Question, SessionLocal
        db = SessionLocal()
        db.add_all([Question(id=i, content='分页题'+str(i)) for i in range(3, 244)])
        db.commit(); db.close()
    ''')
    result = json.loads(cli("-n", "120", "--page", "2", "--format", "json").stdout)
    assert result["total"] == 243 and result["page"] == 2
    assert [item["seq_num"] for item in result["items"]] == list(range(123, 3, -1))
    result = json.loads(cli("-n", "-1", "--format", "json").stdout)
    assert [item["seq_num"] for item in result["items"]] == list(range(243, 0, -1))


def test_redirected_cp936_environment_still_emits_lossless_utf8(cli):
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="cp936")
    environment.pop("PYTHONPATH", None)
    for arguments in (("--ids", "2", "--format", "json"), ("--ids", "2")):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "scripts.search_questions", *arguments],
            cwd=cli.root, env=environment, capture_output=True, timeout=30,
        )
        assert result.returncode == 0, result.stderr.decode("utf-8")
        output = result.stdout.decode("utf-8")
        assert "平行四边形▱" in output and "�" not in output
        if arguments[-1] == "json":
            assert "▱" in json.loads(output)["items"][0]["content"]
    result = subprocess.run(
        [sys.executable, "-B", "-m", "scripts.search_questions", "--page", "bad", "--format", "json"],
        cwd=cli.root, env=environment, capture_output=True, timeout=30,
    )
    assert result.returncode == 2 and not result.stderr
    assert json.loads(result.stdout.decode("utf-8"))["status"] == "error"


def test_filter_count_group_and_sample_use_the_same_population(cli):
    cli.python("""
        from mathbank.database import SessionLocal, Question
        with SessionLocal() as db:
            db.add_all(Question(id=i, content="分层练习", display_order=400-i, difficulty="normal",
                                question_type="single_choice" if i%2 else "multi_choice",
                                answer_markdown="有解析" if i%4 else "   ", source="测试材料")
                       for i in range(3, 250))
            db.commit()
    """)
    path = cli.root / "math_question_bank.db"
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    filters = ("--source", "测试材料", "--has-answer", "yes", "--has-review", "no",
               "--include", "content=练习", "--unlabeled")
    full = json.loads(cli(*filters, "-n", "-1", "--format", "json").stdout)
    expected = [q["seq_num"] for q in full["items"]]
    assert len(expected) > 100 and len(expected) == int(cli(*filters, "--count").stdout)
    first, second = [json.loads(cli(*filters, "--group-by", "type,difficulty", "-n", "1", "--page",
                                    str(page), "--format", "json").stdout) for page in (1, 2)]
    assert first["total"] == second["total"] == full["total"]
    assert first["group_count"] == 2 and first["next_page"] == 2 and second["next_page"] is None
    groups = first["groups"] + second["groups"]
    assert {g["type"] for g in groups} == {"multi_choice", "single_choice"}
    assert sum(g["count"] for g in groups) == len(expected)
    assert all(g["difficulty"] == "normal" for g in groups)
    assert "单选题" in cli(*filters, "--group-by", "type").stdout
    args = (*filters, "--sample", "20", "--format", "json")
    random_result = json.loads(cli(*args).stdout)
    repeat = json.loads(cli(*args, "--seed", random_result["seed"]).stdout)
    assert random_result == repeat and repeat["next_page"] is None
    sample = json.loads(cli(*args, "--seed", "9班", "--numbers-only").stdout)
    assert sample["total"] == len(expected)
    numbers = [item["seq_num"] for item in sample["items"]]
    assert all(set(q) == {"seq_num"} for q in sample["items"])
    assert len(numbers) == len(set(numbers)) == 20
    assert set(numbers) <= set(expected) and not set(numbers) <= set(expected[:20])
    assert numbers == [q["seq_num"] for q in json.loads(cli(*args, "--seed", "9班").stdout)["items"]]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_seq_ranges_related_groups_and_empty_sample(cli):
    cli.python("""
        from mathbank.database import SessionLocal, Question
        with SessionLocal() as db:
            db.get(Question, 1).display_order=8
            db.get(Question, 2).display_order=1
            db.add(Question(id=123, display_order=2, content='第三题'))
            db.commit()
    """)
    def run(*args):
        return json.loads(cli(*args, "--format", "json").stdout)

    details = run("--seq-nums", "#3,1-2", "--seq-nums", "#4-#6")
    assert details["requested_seq_nums"] == [3, 1, 2, 4, 5, 6]
    assert details["missing_seq_nums"] == [4, 5, 6]
    assert [q["seq_num"] for q in details["items"]] == [3, 1, 2]
    assert all("id" not in item for item in details["items"])
    assert run("--related-seq", "#3", "--numbers-only")["items"] == [{"seq_num": 1}]
    assert run("--related-seq", "1", "--count")["total"] == 1
    assert run("--related-seq", "2", "--count")["related_status"] == "no_group"
    small = run("--sample", "10", "--seed", "0", "--numbers-only")
    assert small["total"] == 3 and len(small["items"]) == 3 and not small["truncated"]
    assert run("--sample", "5", "-q", "完全无匹配")["items"] == []
    assert run("--knowledge-point", "1136", "--knowledge-status", "confirmed", "--count")["total"] == 1
    assert run("--knowledge-point", "1136", "--knowledge-role", "auxiliary", "--count")["total"] == 0
    assert run("--knowledge-point", "1136", "--knowledge-status", "suggested", "--count")["total"] == 0
    assert run("--unlabeled", "--count")["total"] == 2


def test_jsonl_is_one_redacted_question_per_line_with_no_headers(cli):
    cli.python("""
        from mathbank.database import Question, QuestionCurriculum, SessionLocal
        with SessionLocal() as db:
            db.add(QuestionCurriculum(question_id=1, version_code='B', compulsory='练习册'))
            db.add_all(Question(id=i,content='练习题 '+str(i)) for i in range(3, 210))
            db.commit()
    """)
    for extra in [("--profile", "evidence"), ("--numbers-only",), ("--has-review", "yes")]:
        options = ("-n", "-1", *extra)
        expected = json.loads(cli(*options, "--format", "json").stdout)["items"]
        streamed = [json.loads(line) for line in cli(*options, "--format", "jsonl").stdout.splitlines()]
        assert streamed == expected
        assert all("seq_num" in q and "id" not in q and "association_group_id" not in q for q in streamed)
        for item in streamed:
            for mapping in item.get("curriculum_mappings", []):
                assert "id" not in mapping and "question_id" not in mapping
    assert cli("-q", "没有这道题", "--format", "jsonl").stdout == ""
    for args in (("--sample", "0"), ("--sample", "bad"), ("--count",)):
        error = cli(*args, "--format", "jsonl", expected=2)
        assert error.stdout == "" and json.loads(error.stderr)["status"] == "error"


def test_selection_rejects_ambiguous_or_unbounded_inputs(cli):
    for args in [
        ("--seq-nums", "3-2"), ("--seq-nums", "1-3,3-4"), ("--seq-nums", "1-999999999999999999"),
        ("--seq-nums", "0-1"), ("--seq-nums", "1--2"), ("--ids", "1-2"), ("--related-seq", "1,2"),
        ("--related-seq", "100"), ("--related-seq", "#1", "-r", "2"), ("--seed", "x"),
        ("--sample", "101"), ("--sample", "1", "-n", "2"), ("--sample", "4", "--page", "2"),
        ("--group-by", "type,type"), ("--group-by", "type,source,chapter"), ("--group-by", "id"),
        ("--group-by", "source'; DROP TABLE questions; --"), ("--group-by", "type", "--profile", "teaching"),
        ("--count", "-n", "20"), ("--count", "--numbers-only"), ("--numbers-only", "-a"),
        ("--count", "--seq-nums", "1"), ("--unlabeled", "--knowledge-point", "1136"),
        ("--knowledge-status", "suggested"), ("--knowledge-role", "auxiliary"),
        ("--since", "2026-02-29"), ("--since", "2026-02-01", "--until", "2025-12-01"),
        ("--catalog", "--has-answer", "yes"), ("--capabilities", "--since", "2026-01-01"),
    ]:
        error = cli(*args, "--format", "json", expected=2)
        assert json.loads(error.stdout)["status"] == "error", args
    assert cli("--count").stdout.strip() == "2"
