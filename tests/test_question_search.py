"""Image-free, literal search contracts on isolated SQLite and app copies."""

import pytest

from mathbank.question_search import (
    apply_question_search,
    searchable_question_text,
    SQLITE_SEARCH_FUNCTION,
)


@pytest.mark.parametrize("source", [
    "正文 ![](/static/uploads/hash2348.png) 后文",
    "正文 ![可见说明](/static/uploads/hash2348.jpg '图题') 后文",
    '正文 ![可见说明](<https://example.test/a 2348.png> "图题") 后文',
    r"正文 \includegraphics[width=4cm]{/static/uploads/hash2348.png} 后文",
    '<img src="/static/uploads/hash2348.png" alt="可见说明">',
    "<IMG alt='可见说明' SRC='/static/uploads/hash2348.png'>",
    '<img src=/static/uploads/hash2348.png alt="可见说明">',
    '<img src="/static/uploads/a.png" srcset="/static/uploads/b2348.png 2x, https://example.test/c2348.png 3x" alt="可见说明">',
    '<img srcset="/static/uploads/hash2348.png 2x" alt="可见说明">',
    "<img srcset='/static/uploads/hash2348.png 2x' alt='可见说明'>",
    '<img alt="可见说明 > 其他" srcset="/static/uploads/hash2348.png 2x">',
])
def test_image_targets_do_not_match_but_surrounding_text_is_preserved(source):
    masked = searchable_question_text(source)
    assert "2348" not in masked
    assert len(masked) == len(source)
    if "可见说明" in source:
        assert "可见说明" in masked
    if source.startswith("正文"):
        assert masked.startswith("正文") and masked.endswith("后文")


@pytest.mark.parametrize("source", [
    r"正文 $a_{2348}=\frac{2348}{x}$ 后文",
    "![2348可见说明](/static/uploads/other.png)",
    '<img alt="2348可见说明" src="/static/uploads/other.png">',
    '<img alt="可见 srcset=2348 说明" src="/static/uploads/other.png">',
    '''<img alt="可见 src='2348' 说明" src="/static/uploads/other.png">''',
    "`![](/static/uploads/hash2348.png)`",
    "```markdown\n![](/static/uploads/hash2348.png)\n```",
    "    ![](/static/uploads/hash2348.png)\n",
    "<code><img srcset='/static/uploads/hash2348.png 2x'></code>",
    r"\begin{verbatim}\includegraphics{hash2348.png}\end{verbatim}",
    r"\verb|![](/static/uploads/hash2348.png)|",
    r"\![](/static/uploads/hash2348.png)",
    "https://example.test/2348",
    "[字面链接](https://example.test/2348)",
    None,
])
def test_visible_text_formulas_and_literal_code_keep_their_original_text(source):
    masked = searchable_question_text(source)
    if source is None:
        assert masked == ""
    elif "other.png" in source:
        assert "2348" in masked
    else:
        assert masked == source


def test_keyword_shortcut_requires_a_proven_visible_match():
    image = r'![](/static/uploads/needle.png) <IMG SRC="needle.png">'
    assert searchable_question_text("needle " + image, "needle") == "needle " + image
    assert "needle" not in searchable_question_text(image, "needle")
    assert "needle" not in searchable_question_text(
        r"\INCLUDEGRAPHICS{needle.png}" + " ![](other.png)", "needle",
    )
    assert "needle" in searchable_question_text(image + " needle", "needle")


@pytest.fixture
def search_db(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from mathbank.database import Base, Question

    engine = create_engine(f"sqlite:///{tmp_path / 'search.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add_all([
            Question(id=100, content="目标题", display_order=1),
            Question(id=200, content="真正文本 2348 和 #1 和 #999", display_order=3),
            Question(id=300, content="题干 ![可见说明](/static/uploads/body2348.png)", display_order=2),
            Question(id=400, content="普通题", answer_markdown="![解析说明](/static/uploads/answer2348.png)",
                     review="<img srcset='/static/uploads/review2348.png 2x' alt='评析说明'>"),
            Question(id=500, content=r"字面 100%_ 和 $x_{2}=3$", source="来源记录", tags="分类标签"),
        ])
        db.commit()
        yield db
    engine.dispose()


def ids(db, keyword):
    from mathbank.database import Question
    return {item.id for item in apply_question_search(db.query(Question), keyword).all()}


def test_image_targets_excluded_across_question_answer_and_review(search_db):
    assert ids(search_db, "2348") == {200}
    assert ids(search_db, "可见说明") == {300}
    assert ids(search_db, "解析说明") == {400}
    assert ids(search_db, "评析说明") == {400}
    assert ids(search_db, "来源记录") == {500}
    assert ids(search_db, "分类标签") == {500}
    assert ids(search_db, r"$x_{2}=3$") == {500}


def test_hash_sequence_is_strict_and_plain_numbers_keep_text_compatibility(search_db):
    assert ids(search_db, "#1") == {100}
    assert ids(search_db, "#2") == {300}
    assert ids(search_db, "  #0002  ") == {300}
    assert ids(search_db, "#999") == set()
    assert ids(search_db, "#0") == set()
    assert ids(search_db, "#" + "9" * 4000) == set()
    assert ids(search_db, "1") == {100, 200, 500}
    assert ids(search_db, "2348") == {200}
    assert ids(search_db, "  ") == {100, 200, 300, 400, 500}


def test_quick_terms_match_across_fields_and_do_not_reinterpret_numbers(search_db):
    assert ids(search_db, "  标签   字面\u3000来源   %_  标签  ") == {500}
    assert ids(search_db, "评析说明\t解析说明 普通") == {400}
    assert ids(search_db, "普通 answer2348") == set()
    assert ids(search_db, "目标题 1") == set()
    assert ids(search_db, "1 #999") == {200}
    assert ids(search_db, "可见说明 2348") == set()
    assert ids(search_db, "可见说明 来源") == set()


def test_pasted_query_stays_bounded_without_dropping_trailing_constraints(search_db):
    from mathbank.database import Question
    words = [f"Term{i:04d}" for i in range(120)]
    search_db.add(Question(id=600, content=" ".join(words) + " ![](/static/uploads/hidden.png)", tags="100%_"))
    search_db.flush()
    query = " ".join(reversed(words)).lower()
    assert ids(search_db, query + " %_") == {600}
    assert ids(search_db, query + " hidden") == set()
    assert ids(search_db, query + " %__") == set()


def test_wildcards_are_literal_and_udf_only_runs_for_raw_candidates(search_db):
    assert ids(search_db, "%_") == {500}
    assert ids(search_db, "100%_") == {500}
    connection = search_db.connection().connection.driver_connection
    calls = []

    def counted(value, keyword):
        calls.append(value)
        return searchable_question_text(value, keyword)

    connection.create_function(SQLITE_SEARCH_FUNCTION, 2, counted, deterministic=True)
    assert ids(search_db, "完全无命中") == set()
    assert calls == []
    assert ids(search_db, "body2348") == set()
    assert calls == ["题干 ![可见说明](/static/uploads/body2348.png)"]


def test_search_does_not_modify_raw_question_fields_or_assets(search_db):
    from sqlalchemy import text

    before = search_db.execute(text("SELECT * FROM questions ORDER BY id")).fetchall()
    for keyword in ("2348", "#2", "%_", "解析说明"):
        ids(search_db, keyword)
    after = search_db.execute(text("SELECT * FROM questions ORDER BY id")).fetchall()
    assert after == before


# This fixture copies runtime source/resources only and forbids external AI/
# network calls. It never imports main against the user's real database.
from test_large_library_api import isolated_app  # noqa: E402,F401


def test_search_api_preserves_pagination_filters_alias_and_raw_details(isolated_app):
    isolated_app(r'''
        first = seed_question(10)
        image = seed_question(20, answer_markdown='![解析图](/static/uploads/a2348.png)',
                              review='<img srcset="/static/uploads/r2348.png 2x" alt="评析说明">')
        image.content = '![可见说明](/static/uploads/b2348.png)'
        literal = seed_question(30, source='来源 2348')
        literal.content = '真正正文 2348'
        literal.tags = '100%_'
        db.commit()
        assert [x['id'] for x in get('/api/questions', q='2348', page=1)['items']] == [30]
        assert get('/api/questions', q='2348', page=1, page_size=1)['total'] == 1
        assert get('/api/questions', search='2348', page=1)['total'] == 1
        assert [x['id'] for x in get('/api/questions', q='2348')] == [30]
        assert get('/api/questions', q='2348', qtype='single_choice', page=1)['total'] == 0
        assert get('/api/questions', q='2348', source='找不到', page=1)['total'] == 0
        assert get('/api/questions', q='%_', page=1)['items'][0]['id'] == 30
        assert get('/api/questions', q='可见说明', page=1)['items'][0]['id'] == 20
        assert get('/api/questions', q='评析说明', page=1)['items'][0]['id'] == 20
        detail = get('/api/questions/20')
        assert detail['content'] == image.content
        assert detail['answer_markdown'] == image.answer_markdown
        assert detail['review'] == image.review
    ''')


def test_quick_terms_apply_before_paging_alongside_literal_rules(isolated_app):
    isolated_app(r'''
        for ident, text, answer in [(10, '等比数列', '求通项公式'), (20, '等差数列', '求通项'),
                                    (30, '通项与等比中项', ''), (40, '等比数列', '求前五项和')]:
            row = seed_question(ident, source='课堂 练习', answer_markdown=answer)
            row.content = text
            row.display_order = ident
        db.commit()
        pages = [get('/api/questions', q='通项  等比', page=i, page_size=1, sort='asc') for i in (1, 2)]
        assert [page['total'] for page in pages] == [2, 2]
        assert [page['items'][0]['id'] for page in pages] == [10, 30]
        assert get('/api/questions', search='等比　通项', page=1)['total'] == 2
        rule = json.dumps(dict(field='answer_markdown', operator='exclude', keyword='公式'))
        assert [q['id'] for q in get('/api/questions', q='通项 等比', search_rule=[rule], page=1)['items']] == [30]
        phrase = json.dumps(dict(field='all', operator='include', keyword='通项 等比'))
        assert get('/api/questions', search_rule=[phrase], page=1)['total'] == 0
    ''')


def test_strict_sequence_api_uses_global_display_order_and_no_text_fallback(isolated_app):
    isolated_app(r'''
        a = seed_question(10)
        b = seed_question(20)
        c = seed_question(30)
        a.display_order = 3
        b.display_order = 1
        c.display_order = 2
        a.content = '文字含有 #2 和 #999 和数字 2348'
        db.commit()
        assert [x['id'] for x in get('/api/questions', q='#2', page=1)['items']] == [30]
        assert get('/api/questions', q='#2', page=1)['items'][0]['seq_num'] == 2
        assert get('/api/questions', q='#999', page=1)['total'] == 0
        assert get('/api/questions', q='#' + '9' * 4000, page=1)['total'] == 0
        assert get('/api/questions', q='#2', source='不存在', page=1)['total'] == 0
        assert {x['id'] for x in get('/api/questions', q='2', page=1)['items']} == {10, 20, 30}
    ''')


def test_search_rules_filter_before_pagination_and_compose_with_quick_search(isolated_app):
    isolated_app(r'''
        a = seed_question(10, source=None, answer_markdown="用换元法")
        b = seed_question(20, source="旧卷", answer_markdown="用换元法")
        c = seed_question(30, source="新卷", answer_markdown="用换元法")
        d = seed_question(40, source="新卷", answer_markdown="不相关")
        for question in (a, b, c, d):
            question.content = '函数 100%_ ![图示](/static/uploads/旧卷.png)'
            question.display_order = question.id
        c.tags = "旧卷资料"
        db.commit()

        def rule(field, operator, keyword):
            return json.dumps(dict(field=field, operator=operator, keyword=keyword))

        filters = [rule('content', 'include', '  %_  '),
                   rule('answer_markdown', 'include', '换元'),
                   rule('source', 'exclude', '旧卷'),
                   rule('content', 'exclude', '旧卷')]
        first = get('/api/questions', search_rule=filters, page=1, page_size=1, sort='asc')
        second = get('/api/questions', search_rule=filters, page=2, page_size=1, sort='asc')
        assert first['total'] == second['total'] == 2
        assert [item['id'] for item in first['items'] + second['items']] == [10, 30]
        assert get('/api/questions', search_rule=filters, q='#2', page=1)['total'] == 0
        assert get('/api/questions', search_rule=filters, q='#3', page=1)['items'][0]['id'] == 30
        assert get('/api/questions', search_rule=filters, source='新卷', page=1)['total'] == 1
        assert get('/api/questions', search_rule=filters, qtype='single_choice', page=1)['total'] == 0
        assert [item['id'] for item in get('/api/questions', search_rule=filters + [
            rule('all', 'exclude', '旧卷'), rule('content', 'include', '图示'),
        ])] == [10]
        assert get('/api/questions', search_rule=[rule('all', 'include', '#1')], page=1)['total'] == 0

        for invalid in (['invalid JSON'], ['null'], [rule('id', 'include', '10')],
                        [rule('all', 'not', '函数')], [rule('all', 'include', ' ')],
                        [rule('all', 'exclude', '字' * 65)], [rule('all', 'exclude', '\ud800')],
                        filters * 3):
            response = client.get('/api/questions', params={'search_rule': invalid})
            assert response.status_code == 400, response.text
    ''')


def test_source_filter_and_association_search_use_literal_visible_text(isolated_app):
    isolated_app(r"""
        a = seed_question(10, source="卷_甲 100%")
        b = seed_question(20, source="卷乙甲 100分")
        a.content = "题目 ![图上文字](/static/uploads/hidden-name.png)"
        b.content = "另一题 hidden-name"
        db.commit()
        for text in ("卷_甲", "100%"):
            assert [q["id"] for q in get("/api/questions", source=text)] == [10]
            assert get("/api/questions", source=text, page=1)["total"] == 1
        for text, expected in [("hidden-name", 20), ("图上文字", 10), ("卷_甲", 10)]:
            result = get("/api/questions/association-candidates", q=text)
            assert result["total"] == 1
            assert result["items"][0]["id"] == expected
    """)

def test_mixed_case_tex_image_path_alone_is_masked_before_matching(search_db):
    from mathbank.database import Question
    text = r"题图 \IncludeGraphics[width=4cm]{/static/uploads/hidden-417.png}"
    search_db.add(Question(id=600, content=text))
    search_db.flush()
    assert "hidden-417" not in searchable_question_text(text)
    assert ids(search_db, "hidden-417") == set()
    assert ids(search_db, "题图") == {600}
