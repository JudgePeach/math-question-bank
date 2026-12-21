import json
from pathlib import Path

from PIL import Image
import pytest
from sqlalchemy import event

from mathbank.database import Paper, PaperQuestion, Question, QuestionCurriculum, QuestionReference


def _payload(**overrides):
    payload = {
        "content": "事务测试题",
        "question_type": "single_choice",
        "category_compulsory": "必修一",
        "category_chapter": "第一章",
        "category_knowledge": "集合",
        "difficulty": "medium",
        "source": "测试",
        "answer_markdown": "答案",
        "review": "",
        "tikz_code": "",
        "tags": "",
        "related_question_id": "",
        "image_paths": "[]",
    }
    payload.update(overrides)
    return payload


def _headers():
    from main import LOCAL_TOKEN

    return {"X-Local-Token": LOCAL_TOKEN}


def _write_png(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (4, 4), "white").save(path, format="PNG")


def test_question_and_curriculum_are_one_transaction(client, db_session):
    def reject_curriculum(_session, _flush_context, _instances):
        if any(isinstance(item, QuestionCurriculum) for item in db_session.new):
            raise RuntimeError("simulated curriculum failure")

    event.listen(db_session, "before_flush", reject_curriculum)
    try:
        response = client.post("/api/questions", data=_payload(), headers=_headers())
    finally:
        event.remove(db_session, "before_flush", reject_curriculum)
        db_session.rollback()

    assert response.status_code == 400
    assert db_session.query(Question).count() == 0


def test_failed_create_moves_promoted_temp_image_back(client, db_session):
    import main

    temp_image = Path(main.TMP_UPLOAD_DIR) / "transaction-promotion.png"
    permanent_image = Path(main.UPLOAD_DIR) / temp_image.name
    permanent_image.unlink(missing_ok=True)
    _write_png(temp_image)
    reference = f"/{main.UPLOAD_DIR_REL}/tmp/{temp_image.name}"

    def reject_curriculum(_session, _flush_context, _instances):
        if any(isinstance(item, QuestionCurriculum) for item in db_session.new):
            raise RuntimeError("simulated curriculum failure")

    event.listen(db_session, "before_flush", reject_curriculum)
    try:
        response = client.post(
            "/api/questions",
            data=_payload(image_paths=json.dumps([reference])),
            headers=_headers(),
        )
    finally:
        event.remove(db_session, "before_flush", reject_curriculum)

    try:
        assert response.status_code == 400
        assert temp_image.is_file()
        assert not permanent_image.exists()
        assert db_session.query(Question).count() == 0
    finally:
        temp_image.unlink(missing_ok=True)
        permanent_image.unlink(missing_ok=True)


def test_failed_update_keeps_old_image(client, db_session, monkeypatch):
    import main

    image = Path(main.UPLOAD_DIR) / "transaction-update.png"
    _write_png(image)
    reference = f"/{main.UPLOAD_DIR_REL}/{image.name}"
    question = Question(content="原题", question_type="single_choice")
    question.image_paths = [reference]
    db_session.add(question)
    db_session.commit()

    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("simulated commit failure")),
    )
    response = client.put(
        f"/api/questions/{question.id}",
        data=_payload(content="更新内容", image_paths="[]"),
        headers=_headers(),
    )

    try:
        assert response.status_code == 400
        assert image.is_file()
    finally:
        image.unlink(missing_ok=True)


def test_saving_question_replaces_then_removes_single_tikz_reference(
    client, db_session
):
    import main

    rendered = Path(main.UPLOAD_DIR) / "reference-lifecycle-rendered.png"
    old_reference = Path(main.UPLOAD_DIR) / "reference-lifecycle-old.png"
    new_reference = Path(main.UPLOAD_DIR) / "reference-lifecycle-new.png"
    for path in (rendered, old_reference, new_reference):
        _write_png(path)
    rendered_url = f"/{main.UPLOAD_DIR_REL}/{rendered.name}"
    old_url = f"/{main.UPLOAD_DIR_REL}/{old_reference.name}"
    new_url = f"/{main.UPLOAD_DIR_REL}/{new_reference.name}"
    question = Question(
        content=f"![TikZ]({rendered_url})",
        question_type="single_choice",
        tikz_code="\\begin{tikzpicture}\\end{tikzpicture}",
        tikz_reference_image_path=old_url,
    )
    question.image_paths = [rendered_url, old_url]
    db_session.add(question)
    db_session.commit()

    try:
        replaced = client.put(
            f"/api/questions/{question.id}",
            data=_payload(
                content=f"![TikZ]({rendered_url})",
                tikz_code="\\begin{tikzpicture}\\end{tikzpicture}",
                tikz_reference_image_path=new_url,
                image_paths=json.dumps([rendered_url, new_url]),
            ),
            headers=_headers(),
        )
        assert replaced.status_code == 200
        assert not old_reference.exists()
        assert new_reference.exists()
        assert replaced.json()["question"]["image_paths"] == [rendered_url]
        assert replaced.json()["question"]["tikz_reference_image_path"] == new_url

        removed = client.put(
            f"/api/questions/{question.id}",
            data=_payload(
                content=f"![TikZ]({rendered_url})",
                tikz_code="\\begin{tikzpicture}\\end{tikzpicture}",
                tikz_reference_image_path="",
                image_paths=json.dumps([rendered_url]),
            ),
            headers=_headers(),
        )
        assert removed.status_code == 200
        assert not new_reference.exists()
        assert rendered.exists()
        assert removed.json()["question"]["tikz_reference_image_path"] == ""
    finally:
        for path in (rendered, old_reference, new_reference):
            path.unlink(missing_ok=True)


def test_multiple_content_tikz_assets_replace_and_delete_independently(
    client, db_session
):
    import main

    paths = {
        name: Path(main.UPLOAD_DIR) / f"content-multi-{name}.png"
        for name in ("render-one", "render-two", "ref-one", "ref-two", "ref-new")
    }
    for path in paths.values():
        _write_png(path)
    urls = {
        name: f"/{main.UPLOAD_DIR_REL}/{path.name}" for name, path in paths.items()
    }
    tikz_code = "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}"
    first = {
        "id": "content_tikz_one",
        "image_path": urls["render-one"],
        "tikz_code": tikz_code,
        "instruction": "第一幅",
        "reference_image_path": urls["ref-one"],
    }
    second = {
        "id": "content_tikz_two",
        "image_path": urls["render-two"],
        "tikz_code": tikz_code,
        "instruction": "第二幅",
        "reference_image_path": urls["ref-two"],
    }
    question = Question(
        content=(
            f"![TikZ]({urls['render-one']})\n\n"
            f"![TikZ]({urls['render-two']})"
        ),
        question_type="single_choice",
        tikz_code=tikz_code,
        tikz_reference_image_path=urls["ref-one"],
    )
    question.content_tikz_assets = [first, second]
    question.image_paths = list(urls.values())[:-1]
    db_session.add(question)
    db_session.commit()

    try:
        replaced_first = {
            **first,
            "reference_image_path": urls["ref-new"],
        }
        replaced = client.put(
            f"/api/questions/{question.id}",
            data=_payload(
                content=question.content,
                image_paths=json.dumps([
                    urls["render-one"],
                    urls["render-two"],
                    urls["ref-new"],
                    urls["ref-two"],
                ]),
                content_tikz_assets=json.dumps([replaced_first, second]),
            ),
            headers=_headers(),
        )
        assert replaced.status_code == 200
        assert not paths["ref-one"].exists()
        assert paths["ref-two"].exists()
        assert paths["ref-new"].exists()
        assert len(replaced.json()["question"]["content_tikz_assets"]) == 2

        removed = client.put(
            f"/api/questions/{question.id}",
            data=_payload(
                content=f"![TikZ]({urls['render-two']})",
                image_paths=json.dumps([urls["render-two"], urls["ref-two"]]),
                content_tikz_assets=json.dumps([second]),
            ),
            headers=_headers(),
        )
        assert removed.status_code == 200
        assert not paths["render-one"].exists()
        assert not paths["ref-new"].exists()
        assert paths["render-two"].exists()
        assert paths["ref-two"].exists()
        assert removed.json()["question"]["content_tikz_assets"] == [second]
    finally:
        for path in paths.values():
            path.unlink(missing_ok=True)


def test_delete_only_removes_image_after_commit_and_last_reference(
    client, db_session, monkeypatch
):
    import main

    image = Path(main.UPLOAD_DIR) / "transaction-shared.png"
    _write_png(image)
    reference = f"/{main.UPLOAD_DIR_REL}/{image.name}"
    first = Question(content="题目一", question_type="single_choice")
    second = Question(content="题目二", question_type="single_choice")
    first.image_paths = [reference]
    second.image_paths = [reference]
    db_session.add_all([first, second])
    db_session.commit()
    first_id, second_id = first.id, second.id

    response = client.delete(f"/api/questions/{first_id}", headers=_headers())
    assert response.status_code == 200
    assert image.is_file()

    original_commit = db_session.commit
    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("simulated commit failure")),
    )
    failed = client.delete(f"/api/questions/{second_id}", headers=_headers())
    assert failed.status_code == 400
    assert image.is_file()

    monkeypatch.setattr(db_session, "commit", original_commit)
    succeeded = client.delete(f"/api/questions/{second_id}", headers=_headers())
    try:
        assert succeeded.status_code == 200
        assert not image.exists()
    finally:
        image.unlink(missing_ok=True)


def test_post_commit_cleanup_failure_does_not_report_update_failure(
    client, db_session, monkeypatch
):
    question = Question(content="原题", question_type="single_choice")
    db_session.add(question)
    db_session.commit()
    question_id = question.id

    monkeypatch.setattr(
        "mathbank.question_write_assets.QuestionWriteAssets.delete_unreferenced_question_assets",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("locked")),
    )
    response = client.put(
        f"/api/questions/{question_id}",
        data=_payload(content="已成功更新"),
        headers=_headers(),
    )

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.get(Question, question_id).content == "已成功更新"


def test_post_commit_cleanup_failure_does_not_report_delete_failure(
    client, db_session, monkeypatch
):
    question = Question(content="待删除", question_type="single_choice")
    db_session.add(question)
    db_session.commit()
    question_id = question.id

    monkeypatch.setattr(
        "mathbank.question_write_assets.QuestionWriteAssets.delete_unreferenced_question_assets",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("locked")),
    )
    response = client.delete(
        f"/api/questions/{question_id}",
        headers=_headers(),
    )

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.get(Question, question_id) is None


def test_create_succeeds_when_post_commit_export_scheduling_fails(
    client, db_session, monkeypatch
):
    import main

    def reject_background_task(_self, _function, *args, **kwargs):
        raise RuntimeError("simulated scheduler failure")

    monkeypatch.setattr(main.BackgroundTasks, "add_task", reject_background_task)

    response = client.post(
        "/api/questions",
        data=_payload(content="创建已提交"),
        headers=_headers(),
    )

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.query(Question).filter_by(content="创建已提交").count() == 1


def test_update_succeeds_when_post_commit_export_scheduling_fails(
    client, db_session, monkeypatch
):
    import main

    question = Question(content="待更新", question_type="single_choice")
    db_session.add(question)
    db_session.commit()
    question_id = question.id

    def reject_background_task(_self, _function, *args, **kwargs):
        raise RuntimeError("simulated scheduler failure")

    monkeypatch.setattr(main.BackgroundTasks, "add_task", reject_background_task)

    response = client.put(
        f"/api/questions/{question_id}",
        data=_payload(content="更新已提交"),
        headers=_headers(),
    )

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.get(Question, question_id).content == "更新已提交"


@pytest.mark.parametrize("operation", ["create", "update"])
@pytest.mark.parametrize("failure_stage", ["refresh", "sequence", "serialize"])
def test_committed_question_write_returns_minimal_success_when_response_fails(
    client, db_session, monkeypatch, operation, failure_stage
):
    question_id = None
    if operation == "update":
        question = Question(content="原题", question_type="single_choice")
        db_session.add(question)
        db_session.commit()
        question_id = question.id

    def fail(*_args, **_kwargs):
        raise RuntimeError(f"simulated post-commit {failure_stage} failure")

    if failure_stage == "refresh":
        monkeypatch.setattr(db_session, "refresh", fail)
    elif failure_stage == "sequence":
        monkeypatch.setattr("mathbank.question_write_api.sequence_mapping", fail)
    else:
        monkeypatch.setattr(Question, "to_dict", fail)

    if operation == "create":
        response = client.post(
            "/api/questions",
            data=_payload(content="已提交新题"),
            headers=_headers(),
        )
    else:
        response = client.put(
            f"/api/questions/{question_id}",
            data=_payload(content="已提交更新"),
            headers=_headers(),
        )

    assert response.status_code == 200
    committed_id = response.json()["question"]["id"]
    assert response.json() == {
        "status": "success",
        "question": {"id": committed_id},
    }
    db_session.expire_all()
    stored = db_session.get(Question, committed_id)
    assert stored is not None
    assert stored.content == ("已提交新题" if operation == "create" else "已提交更新")


def test_asset_cleanup_loads_question_references_only_once(
    db_session, monkeypatch, tmp_path
):
    from mathbank.question_write_assets import QuestionWriteAssets

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    from mathbank.asset_lifecycle import register_asset_store
    register_asset_store(upload_dir, tmp_path / "retained")
    first = upload_dir / "first.png"
    second = upload_dir / "second.png"
    _write_png(first)
    _write_png(second)
    calls = 0
    original = QuestionWriteAssets.referenced_question_assets

    def count_reference_load(assets, session):
        nonlocal calls
        calls += 1
        return original(assets, session)

    assets = QuestionWriteAssets(upload_dir, "static/uploads", upload_dir / "tmp")
    monkeypatch.setattr(QuestionWriteAssets, "referenced_question_assets", count_reference_load)

    removed = assets.delete_unreferenced_question_assets(
        db_session,
        [
            "/static/uploads/first.png",
            "/static/uploads/second.png",
        ],
    )

    assert removed == 2
    assert calls == 1


def test_question_delete_cascades_paper_link_and_recalculates_total(
    client, db_session
):
    first = Question(content="试卷题一", question_type="single_choice")
    second = Question(content="试卷题二", question_type="single_choice")
    paper = Paper(title="关系约束测试", total_score=12)
    db_session.add_all([first, second, paper])
    db_session.flush()
    db_session.add_all(
        [
            PaperQuestion(
                paper_id=paper.id,
                question_id=first.id,
                order_index=1,
                score=5,
            ),
            PaperQuestion(
                paper_id=paper.id,
                question_id=second.id,
                order_index=2,
                score=7,
            ),
        ]
    )
    db_session.commit()
    first_id, paper_id = first.id, paper.id

    response = client.delete(
        f"/api/questions/{first_id}", headers=_headers()
    )

    assert response.status_code == 200
    db_session.expire_all()
    assert db_session.query(PaperQuestion).filter_by(paper_id=paper_id).count() == 1
    assert db_session.get(Paper, paper_id).total_score == 7


def test_delete_preview_uses_printed_numbers_and_counts_incoming_references(client, db_session):
    target = Question(content="待删除填空题", question_type="fill_in_blank")
    single = Question(content="保留选择题", question_type="single_choice")
    written = Question(content="保留解答题", question_type="detailed_answer")
    quiz = Paper(
        title="周测 <示例>", paper_type="quiz", total_score=11,
        metadata_json=json.dumps({"section_order": ["detailed_answer", "fill_in_blank"]}),
    )
    exam = Paper(title="高考练习", paper_type="exam_19", total_score=9)
    db_session.add_all([target, single, written, quiz, exam])
    db_session.flush()
    target_id, quiz_id, exam_id = target.id, quiz.id, exam.id
    db_session.add_all([
        PaperQuestion(paper_id=quiz_id, question_id=target_id, order_index=2, score=0),
        PaperQuestion(paper_id=quiz_id, question_id=single.id, order_index=5, score=4),
        PaperQuestion(paper_id=quiz_id, question_id=written.id, order_index=8, score=7),
        PaperQuestion(paper_id=exam_id, question_id=single.id, order_index=3, score=4),
        PaperQuestion(paper_id=exam_id, question_id=target_id, order_index=9, score=5),
    ])
    for source_id, destination_id, field, start in (
        (written.id, target_id, "answer_markdown", 0),
        (written.id, target_id, "review", 5),
        (target_id, single.id, "content", 2),
    ):
        db_session.add(QuestionReference(
            source_question_id=source_id, target_question_id=destination_id,
            field=field, start=start, end=start + 2, text="例1",
            field_sha256="0" * 64, resolution_state="resolved",
        ))
    db_session.commit()

    response = client.get(f"/api/questions/{target_id}/delete-impact")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    preview = response.json()
    assert preview["seq_num"] == 1
    assert preview["papers"] == [
        {"paper_id": quiz_id, "title": "周测 <示例>", "total_before": 11, "total_after": 11,
         "questions": [{"number": 2, "position": 1, "score": 0}]},
        {"paper_id": exam_id, "title": "高考练习", "total_before": 9, "total_after": 4,
         "questions": [{"number": 12, "position": 2, "score": 5}]},
    ]
    assert (preview["referencing_question_count"], preview["reference_count"]) == (1, 2)
    assert db_session.get(Question, target_id) is not None
    assert db_session.get(Paper, exam_id).total_score == 9


def test_confirmed_delete_rechecks_impact_changed_after_preview(client, db_session):
    question = Question(content="用于确认的示例题", question_type="single_choice")
    db_session.add(question)
    db_session.flush()
    question_id = question.id
    db_session.commit()
    endpoint = f"/api/questions/{question_id}"

    preview = client.get(f"{endpoint}/delete-impact").json()
    assert preview["papers"] == []
    assert preview["reference_count"] == 0

    paper = Paper(title="确认前新保存的试卷", paper_type="quiz", total_score=5)
    db_session.add(paper)
    db_session.flush()
    paper_id = paper.id
    db_session.add(PaperQuestion(paper_id=paper_id, question_id=question_id, order_index=1, score=5))
    db_session.commit()

    headers = {**_headers(), "X-Question-Delete-Revision": preview["revision"]}
    assert client.delete(endpoint, headers=headers).status_code == 409
    assert db_session.get(Question, question_id) is not None
    assert db_session.get(Paper, paper_id).total_score == 5

    preview = client.get(f"{endpoint}/delete-impact").json()
    assert preview["papers"][0]["title"] == "确认前新保存的试卷"
    # The fixture shares one Session across requests. Close the GET snapshot as
    # the normal request dependency would before the DELETE acquires a write lock.
    db_session.rollback()
    headers["X-Question-Delete-Revision"] = preview["revision"]
    assert client.delete(endpoint, headers=headers).status_code == 200
    assert client.get(f"{endpoint}/delete-impact").status_code == 404
    assert db_session.get(Paper, paper_id).total_score == 0


def test_metadata_file_and_cache_are_restored_when_db_commit_fails(
    client, db_session, monkeypatch, tmp_path
):
    import main

    metadata_path = tmp_path / "custom_metadata.json"
    old_metadata = {
        "question_types": [{"value": "single_choice", "label": "单选题"}],
        "difficulties": [{"value": "medium", "label": "中等"}],
        "curriculum": {"必修一": {"1. 集合与常用逻辑用语": ["集合"]}},
    }
    old_text = json.dumps(old_metadata, ensure_ascii=False, indent=2)
    metadata_path.write_text(old_text, encoding="utf-8")
    monkeypatch.setattr(main, "METADATA_FILE", str(metadata_path))
    monkeypatch.setattr(main, "METADATA_CACHE", old_metadata)
    monkeypatch.setattr(
        db_session,
        "commit",
        lambda: (_ for _ in ()).throw(RuntimeError("simulated commit failure")),
    )
    new_metadata = {
        **old_metadata,
        "question_types": [{"value": "detailed_answer", "label": "解答题"}],
    }

    response = client.post(
        "/api/config/metadata",
        json=new_metadata,
        headers=_headers(),
    )

    assert response.status_code == 500
    assert metadata_path.read_text(encoding="utf-8") == old_text
    assert main.METADATA_CACHE == old_metadata


def test_metadata_save_succeeds_when_post_commit_export_scheduling_fails(
    client, db_session, monkeypatch, tmp_path
):
    import main

    metadata_path = tmp_path / "custom_metadata.json"
    old_metadata = {
        "question_types": [{"value": "single_choice", "label": "单选题"}],
        "difficulties": [{"value": "medium", "label": "中等"}],
        "curriculum": {"必修一": {"第一章": ["集合"]}},
    }
    metadata_path.write_text(
        json.dumps(old_metadata, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    monkeypatch.setattr(main, "METADATA_FILE", str(metadata_path))
    monkeypatch.setattr(main, "METADATA_CACHE", old_metadata)

    def reject_background_task(_self, _function, *args, **kwargs):
        raise RuntimeError("simulated scheduler failure")

    monkeypatch.setattr(main.BackgroundTasks, "add_task", reject_background_task)
    new_metadata = {
        **old_metadata,
        "question_types": [{"value": "detailed_answer", "label": "解答题"}],
    }

    response = client.post(
        "/api/config/metadata",
        json=new_metadata,
        headers=_headers(),
    )

    assert response.status_code == 200
    expected_metadata = {**new_metadata, "curriculum_version": "B"}
    assert json.loads(metadata_path.read_text(encoding="utf-8")) == expected_metadata
    assert main.METADATA_CACHE == expected_metadata
