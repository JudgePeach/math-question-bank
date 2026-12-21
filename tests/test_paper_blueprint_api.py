"""End-to-end selection and review in a synthetic bank, with no live model."""
import json

from test_paper_selection_api import add, mock_model, no_real_selection_requests, select  # noqa: F401


def validate_choice(client, *questions):
    import main
    return client.post('/api/paper/check-selection', headers={'X-Local-Token': main.LOCAL_TOKEN},
        json={'items': [{'id': q['id'], 'revision': q['selection_revision']} for q in questions]})


def test_groups_exclude_cart_copies_protect_scarce_slots_and_reserve_swaps(client, db_session):
    common = {'category_chapter': '函数', 'source': '本次范围'}
    in_cart = add(db_session, '已选的题文', **common)
    add(db_session, in_cart.content, **common)
    add(db_session, '相同章节但来源不对', category_chapter='函数', source='其他')
    for index in range(5):
        add(db_session, f'求值 {index}', category_knowledge='求值', **common)
    scarce = add(db_session, '定义域是什么？', category_knowledge='定义域', **common)
    rows = [{'chapter': '函数', 'count': 2}, {'chapter': '函数', 'knowledge': '定义域', 'count': 2}]
    result = select(client, keyword='本次范围', blueprint=rows, exclude_ids=[in_cart.id],
                    include_alternatives=True).json()
    summary = result['selection_summary']
    assert result['selection_reading']['model_calls'] == 0
    assert summary['requested'] == 4 and summary['selected'] == 3 and summary['shortfall'] == 1
    wide, narrow = summary['groups']
    assert (wide['selected'], narrow['ids'], narrow['shortfall']) == (2, [scarce.id], 1)
    assert set(result['alternatives']) == {str(i) for i in wide['ids']}
    combined = result['data'] + list(result['alternatives'].values())
    assert len({q['content'] for q in combined}) == len(combined)
    assert all(q['source'] == '本次范围' and q['content'] != in_cart.content for q in combined)
    assert all(q['selection_evidence']['has_source'] for q in combined)
    assert validate_choice(client, *combined).status_code == 200
    assert all(q['usage_count'] == 0 for q in combined)


def test_model_ranking_cannot_use_one_group_to_fill_another(client, db_session, monkeypatch):
    one = add(db_session, '求一个数', category_chapter='集合')
    two = add(db_session, '求另一个数', category_chapter='集合')
    three = add(db_session, '求函数值', category_chapter='函数')
    calls = mock_model(monkeypatch, [99999, one.id, two.id, two.id])
    rows = [{'chapter':'集合', 'count':1}, {'chapter':'函数', 'count':1}]
    response = select(client, prompt='参考一份40题的综合练习', blueprint=rows)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(calls) == 1 and result['selection_engine'] == 'ai_with_local_completion'
    assert [row['ids'] for row in result['selection_summary']['groups']] == [[one.id], [three.id]]
    text = calls[0][0]['messages'][1]['content']
    candidates = json.loads(text.split('【候选试题池】:\n')[1])
    assert {q['id']: q['eligible_groups'] for q in candidates} == {one.id:[1], two.id:[1], three.id:[2]}
    assert {q['id']:q['basis'] for q in result['selection_reading']['selected']} == {
        one.id: 'ai_screening_full_text', three.id:'local_unreviewed'}


def test_adopting_replacement_checks_current_revision(client, db_session):
    for i in range(2):
        add(db_session, f'求集合的子集数 {i}', category_chapter='集合')
    result = select(client, blueprint=[{'chapter':'集合','count':1}], include_alternatives=True).json()
    picked, = result['data']
    replacement = result['alternatives'][str(picked['id'])]
    assert validate_choice(client, replacement).status_code == 200
    assert validate_choice(client, replacement, replacement).status_code == 400
    from mathbank.database import Question
    changed = db_session.get(Question, replacement['id'])
    changed.review = '审阅期间重新评析'
    db_session.commit()
    assert validate_choice(client, replacement).status_code == 409
    assert validate_choice(client, picked).status_code == 200


def test_replacements_remain_within_recognized_task(client, db_session):
    from mathbank.paper_selection_ai import selection_alternatives
    original = add(db_session, '集合的并集')
    same = add(db_session, '集合的交集')
    unrelated = add(db_session, '求导数')
    assert selection_alternatives([original], [original, unrelated], [], [], topics=['集合','导数']) == {}
    assert selection_alternatives([original], [unrelated, same, original], [], [],
                                  topics=['集合','导数'])[original.id].id == same.id


def test_shortfall_counts_candidates_already_allocated_to_other_groups(client, db_session):
    q = add(db_session, '独立题', category_chapter='集合')
    response = select(client, blueprint=[{'chapter':'集合','count':1}, {'chapter':'集合','count':1}]).json()
    first, second = response['selection_summary']['groups']
    assert first['ids'] == [q.id]
    assert second['shortfall'] == second['candidate_count'] == second['allocated_to_other_groups'] == 1


def test_teacher_can_distinguish_text_evidence_from_primary_annotations(client, db_session):
    add(db_session, '求集合的子集数')
    add(db_session, '求导数')
    result = select(client, prompt='选2道题，覆盖集合和导数')
    assert result.status_code == 200
    rows = result.json()['selection_summary']['target_coverage']
    assert rows == [{'target': '集合', 'primary': 0, 'other': 1}, {'target': '导数', 'primary': 0, 'other': 1}]
