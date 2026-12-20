"""Replay search fixture IDs against the locally archived upstream Python code."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parents[3]
FROZEN = "d63496f1fed2dbcb891cac176ecb3d2d5f0212b3"
CHANGE = "e3e839dd1dca0622dee470e208c3593d4dcc9e05"


def compare(source):
    sys.path.insert(0, str(source.resolve()))
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from mathbank import question_search
    from mathbank.database import Base, Question
    from mathbank.knowledge_points import apply_knowledge_point_filters
    from mathbank.question_ordering import sequence_order

    assert Path(question_search.__file__).resolve().is_relative_to(source.resolve())
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        sqlite = connection.connection.driver_connection
        question_search.register_search_functions(sqlite)
        sqlite.executescript((TESTS / "frozen_search_fixture.sql").read_text(encoding="utf-8"))
    items = json.loads((TESTS / "frozen_search_cases.json").read_text(encoding="utf-8"))
    with Session(engine) as session:
        for case in items:
            params = case["params"]
            text = params.get("q") or params.get("search")
            if "tail" in case:
                text = " ".join([*(f"term{i:04d}" for i in reversed(range(120))), case["tail"]])
            query = question_search.apply_question_search(session.query(Question.id), text)
            try:
                query = question_search.apply_question_search_rules(query, params.get("search_rule", []))
                query = apply_knowledge_point_filters(
                    query,
                    params.get("knowledge_point_codes", []),
                    match_mode=params.get("knowledge_point_mode", "any"),
                    role_scope=params.get("knowledge_point_role", "main"),
                    status_scope=params.get("knowledge_point_status", "all"),
                    unlabeled=params.get("knowledge_point_unlabeled", False),
                )
            except ValueError:
                assert case.get("error"), case["name"]
                continue
            assert not case.get("error"), case["name"]
            row_count = query.count()
            size = params.get("page_size", 20)
            num = min(params.get("page", 1), max(1, (row_count + size - 1) // size))
            rows = query.order_by(*sequence_order()).offset(size * (num - 1)).limit(size).all()
            actual = {"total": row_count, "ids": [item[0] for item in rows]}
            assert actual == {key: case[key] for key in actual}, (case["name"], actual)
    print(f"Fixed Python {FROZEN}: all {len(items)} shared synthetic search cases pass.")


def run():
    # Never load working-tree Python, open a real bank, or fetch anything.
    subprocess.run(["git", "diff", "--exit-code", CHANGE, FROZEN, "--", "mathbank/question_search.py"],
                   cwd=REPO, check=True)
    source_tar = subprocess.check_output(
        ["git", "archive", "--format=zip", FROZEN, "--", "mathbank"], cwd=REPO
    )
    with tempfile.TemporaryDirectory(prefix="mathbank-frozen-search-") as directory:
        with zipfile.ZipFile(io.BytesIO(source_tar)) as archive:
            archive.extractall(directory)
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("MATHBANK_", "PYTHON"))
               and not key.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
        subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--compare", directory],
                       cwd=directory, env=env, check=True)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--compare":
        compare(Path(sys.argv[2]))
    else:
        run()
