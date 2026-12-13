"""Compare the Rust schema-16 read path with AgentReader on a frozen P0 fixture.

Run from the repository root after building native/crates/cli:
  python -m native.validation.p3_reader_parity --run p0-<id> --size 10000 \
      --binary native/target/debug/mathbank.exe

The selected P0 database is copied into a private, ignored validation directory;
all reads occur on that copy and its hash plus the original fixture hashes are
checked before and after the CLI calls.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from PIL import Image

from mathbank.agent_reads import AgentReader
from scripts import search_questions as legacy
from native.validation.baseline import LAB, write_json
from native.validation.measure import require, stats


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def family(path: Path) -> list[Path]:
    return [candidate for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm"))
            if candidate.is_file()]


def family_hashes(path: Path) -> dict[str, str]:
    return {candidate.name: digest(candidate) for candidate in family(path)}


def copy_snapshot(source: Path, target: Path) -> None:
    for candidate in family(source):
        suffix = candidate.name[len(source.name):]
        shutil.copy2(candidate, Path(f"{target}{suffix}"))


def flags(case: dict) -> list[str]:
    output: list[str] = []
    names = {
        "query": "--query", "source": "--source", "question_type": "--type",
        "difficulty": "--difficulty", "compulsory": "--compulsory",
        "chapter": "--chapter", "knowledge": "--knowledge",
        "version_code": "--version", "active_version_code": "--active-version",
        "page": "--page", "page_size": "--page-size", "sort": "--sort",
        "knowledge_point_mode": "--knowledge-point-mode",
        "knowledge_point_role": "--knowledge-point-role",
        "knowledge_point_status": "--knowledge-point-status",
        "related_to": "--related-to",
        "knowledge_query": "--knowledge-query",
    }
    for key, option in names.items():
        value = case.get(key)
        if value is not None and value != "":
            output.extend([option, str(value)])
    for code in case.get("knowledge_point_codes", []):
        output.extend(["--knowledge-point-code", code])
    for rule in case.get("search_rules", []):
        output.extend(["--search-rule", json.dumps(rule, ensure_ascii=False, separators=(",", ":"))])
    if case.get("knowledge_point_unlabeled"):
        output.append("--knowledge-point-unlabeled")
    return output


def invoke(binary: Path, command: str, root: Path, arguments: list[str]) -> dict:
    result = subprocess.run(
        [str(binary), command, str(root), *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    require(result.returncode == 0, f"Rust {command} command failed ({result.returncode})")
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError(f"Rust {command} did not return JSON") from exc
    require(isinstance(value, dict), f"Rust {command} returned an unexpected shape")
    return value


def legacy_parity(binary: Path, root: Path, reader: AgentReader) -> int:
    cases = [
        ["-q", "函数", "-n", "3"], ["-r", "1", "-n", "-1", "-a"],
        ["--ids", "10,7", "--ids", "99999999"], ["--seq-nums", "#10", "--assets"],
        ["--catalog", "--knowledge-query", "代入", "-n", "3"],
        ["--include", "source=合成教材", "--exclude", "错印", "-n", "2", "-a"],
        ["--format", "json", "-n", "113", "--page", "2", "--no-seq-num"],
        ["--format=json", "-q", "7", "-t", "single_choice", "-d", "normal"],
        ["--knowledge-point", "local:synth-01", "--knowledge-mode", "all",
         "--version-code", "A", "--profile", "evidence", "--format", "json", "-n", "5"],
        ["--seq-nums", "#10,1,99999999", "--assets", "--format", "json"],
        ["--capabilities", "--format", "json"],
    ]
    for n, arguments in enumerate(cases):
        args = legacy.build_parser().parse_args(arguments)
        result, action, answers = legacy._read(reader, args)
        if args.format == "json":
            same(invoke(binary, "search", root, arguments), result, f"CLI JSON {n}")
        else:
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                legacy._markdown(result, action, answers)
            run = subprocess.run([binary, "search", root, *arguments], capture_output=True,
                                 check=True, encoding="utf-8", timeout=60)
            require(run.stdout == output.getvalue(), f"CLI markdown mismatch {n}")
    for invalid in (["--ids", "1", "-q", "x"], ["-a", "--profile", "candidate"],
                    ["-n", "-1", "--page", "2"], ["--assets"], ["--sort", "invalid"]):
        run = subprocess.run([binary, "search", root, "--format=json", *invalid],
                             capture_output=True, encoding="utf-8", timeout=20)
        require(run.returncode == 2 and json.loads(run.stdout)["status"] == "error", "CLI invalid flags")
    return len(cases)


def search_case(reader: AgentReader, case: dict) -> dict:
    return reader.search(
        query=case.get("query", ""),
        source=case.get("source", ""),
        compulsory=case.get("compulsory", ""),
        chapter=case.get("chapter", ""),
        knowledge=case.get("knowledge", ""),
        knowledge_point_codes=case.get("knowledge_point_codes"),
        knowledge_query=case.get("knowledge_query", ""),
        knowledge_point_mode=case.get("knowledge_point_mode", "any"),
        knowledge_point_role=case.get("knowledge_point_role", "main"),
        knowledge_point_status=case.get("knowledge_point_status", "all"),
        qtype=case.get("question_type", ""),
        difficulty=case.get("difficulty", ""),
        page=case.get("page", 1),
        page_size=case.get("page_size", 20),
        related_to=case.get("related_to"),
        sort=case.get("sort", "desc"),
        version_code=case.get("version_code", "A"),
        profile="candidate",
        search_rules=case.get("search_rules"),
    )


def same(actual, expected, label):
    if isinstance(expected, dict):
        require(isinstance(actual, dict) and actual.keys() == expected.keys(),
                f"{label}: field names differ")
        for key, value in expected.items():
            same(actual[key], value, f"{label}.{key}")
    elif isinstance(expected, list):
        require(isinstance(actual, list) and len(actual) == len(expected), f"{label}: array size differs")
        for i, value in enumerate(expected):
            same(actual[i], value, f"{label}[{i}]")
    else:
        require(type(actual) is type(expected) and actual == expected, f"{label}: value differs")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="private P0 run name")
    parser.add_argument("--size", type=int, default=10000)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--probe", type=Path, help="reader_probe example executable")
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--report", default=None, help="private report basename")
    args = parser.parse_args()
    require(bool(re.fullmatch(r"p0-[a-zA-Z0-9_-]+", args.run)), "invalid P0 run name")
    require(args.size in (10000, 50000, 100000), "expected a standard synthetic P0 size")
    binary = args.binary.resolve(strict=True)
    require(binary.is_file(), "Rust CLI binary is missing")
    source_db = (LAB / args.run / str(args.size) / "bank.db").resolve(strict=True)
    require(source_db.is_relative_to(LAB.resolve()), "fixture escaped the private validation area")
    original_hashes = family_hashes(source_db)
    require(bool(original_hashes), "fixture database is missing")

    expected_cases = [
        {"query": "函数", "page": 1, "page_size": 20, "sort": "desc"},
        {"query": r"\frac", "page": 2, "page_size": 13, "sort": "asc"},
        {"query": "函数专题 7", "page": 1, "page_size": 10, "sort": "id_asc"},
        {"source": "合成教材", "compulsory": "必修", "chapter": "函数",
         "knowledge": "求值", "version_code": "A", "active_version_code": "A",
         "page": 3, "page_size": 17, "sort": "id_desc"},
        {"knowledge_point_codes": ["local:synth-01"], "knowledge_point_status": "confirmed",
         "knowledge_point_role": "main", "page": 2, "page_size": 19, "sort": "id_asc"},
        {"query": "#7", "page": 1, "page_size": 20, "sort": "desc"},
        {"query": "7", "page": 1, "page_size": 20, "sort": "desc"},
        {"query": "%", "page": 1, "page_size": 20, "sort": "desc"},
        {"query": "_", "page": 1, "page_size": 20, "sort": "desc"},
        {"search_rules": [
            {"field": "source", "operator": "include", "keyword": "合成教材"},
            {"field": "review", "operator": "exclude", "keyword": "不存在"},
        ], "page": 4, "page_size": 11, "sort": "asc"},
        {"related_to": 1, "page": 1, "page_size": 20, "sort": "id_asc"},
        {"related_to": 3}, {"related_to": 99999999},
        {"query": "uploads", "page_size": 3},
        {"knowledge_query": "代入", "knowledge_point_mode": "all"},
        {"knowledge_query": "#1229"}, {"version_code": "B", "page_size": 2},
        {"page": 999999}, {"query": "Not_A_Match"},
    ]

    with tempfile.TemporaryDirectory(prefix="p3-read-", dir=LAB) as private_dir:
        work = Path(private_dir)
        project = work / "project"
        project.mkdir()
        uploads = project / "static" / "uploads"
        uploads.mkdir(parents=True)
        Image.new("RGB", (37, 19), "white").save(uploads / "0123456789abcdef0123456789abcdef.png")
        metadata = project / "data_backup" / "custom_metadata.json"
        metadata.parent.mkdir()
        write_json(metadata, {"curriculum_version": "A", "difficulties": [{"value": "normal", "label": "常规"}],
                              "question_types": [{"value": "custom", "label": "测试"}]})
        copied_db = project / "math_question_bank.db"
        copy_snapshot(source_db, copied_db)
        copied_hashes = family_hashes(copied_db)
        cases_report = []
        web_report = {}
        with AgentReader(copied_db, uploads_dir=uploads, metadata_path=metadata,
                         active_version_code="A", include_local_paths=True) as local:
            legacy_count = legacy_parity(binary, project, local)
        if args.probe:
            baseline = json.loads(source_db.with_name("api.json").read_text(encoding="utf-8"))
            require(1 <= args.rounds <= 100, "invalid rounds")
            replay = subprocess.run([args.probe.resolve(strict=True), copied_db, str(args.rounds), *baseline],
                                    check=True, capture_output=True, encoding="utf-8", timeout=180)
            for line in replay.stdout.splitlines():
                sample = json.loads(line)
                route = sample["path"]
                same(sample["response"], baseline[route], route)
                web_report[route] = {"open_ms": stats([p[0] for p in sample["times"]]),
                                     "total_ms": stats([p[1] for p in sample["times"]])}
            require(web_report.keys() == baseline.keys(), "missing API response")
        with AgentReader(
            copied_db,
            uploads_dir=uploads,
            metadata_path=metadata,
            active_version_code="A",
        ) as reference:
            before_capabilities = reference.capabilities()
            rust_capabilities = invoke(binary, "capabilities", project, [])
            same(rust_capabilities, before_capabilities, "capabilities")
            same(invoke(binary, "assets", project, ["--ids", "10,1,99999999"]),
                 reference.assets([10, 1, 99999999]), "assets")
            same(invoke(binary, "get", project, ["--seq-nums", "#10,1,99999999"]),
                 reference.get_questions(seq_nums=[10, 1, 99999999]), "sequences")
            for keyword in ("代入", "#1229", "#local:synth-01"):
                same(invoke(binary, "knowledge-points", project, ["--query", keyword]),
                     reference.knowledge_points(keyword), "catalogue")
            require(rust_capabilities.get("read_only") is True, "Rust did not report query-only access")
            require(rust_capabilities.get("schema_version") == before_capabilities["schema_version"],
                    "schema version mismatch")
            rust_count = rust_capabilities.get("question_count", rust_capabilities.get("total_questions"))
            require(rust_count == before_capabilities["total_questions"], "question count mismatch")

            for index, case in enumerate(expected_cases):
                expected = search_case(reference, case)
                actual = invoke(binary, "agent-search", project, flags(case))
                same(actual, expected, f"case {index} search")
                if args.size == 10000 and index in {0, 1, 13, 18}:
                    same(invoke(binary, "agent-search", project, ["--index", *flags(case)]),
                         expected, f"case {index} indexed")
                expected_ids = [item["id"] for item in expected["items"]]
                actual_ids = [item["id"] for item in actual.get("items", [])]
                require(actual_ids == expected_ids, f"case {index}: question ID/order mismatch")
                for key in ("total", "page", "page_size", "total_pages"):
                    require(actual.get(key) == expected.get(key), f"case {index}: {key} mismatch")
                if expected_ids:
                    get_flags = ["--ids", ",".join(map(str, expected_ids)), "--profile", "evidence",
                                 "--version", case.get("version_code", "A"), "--active-version", "A"]
                    rust_details = invoke(binary, "get", project, get_flags)
                    python_details = reference.get_questions(
                        ids=expected_ids, profile="evidence", include_answers=True,
                        version_code=case.get("version_code", "A"), include_seq_num=True,
                    )
                    same(rust_details, python_details, f"case {index} evidence")
                cases_report.append({"case": index, "ids": len(expected_ids), "total": expected["total"]})

        require(family_hashes(copied_db) == copied_hashes, "Rust changed the copied SQLite snapshot")
    require(family_hashes(source_db) == original_hashes, "validation changed the P0 fixture")
    report_name = args.report or f"p3-{platform.system()}-{platform.machine()}-{args.size}.json"
    require(bool(re.fullmatch(r"p3-[a-zA-Z0-9_-]+\.json", report_name)), "invalid report basename")
    report_path = (LAB / report_name).resolve()
    require(report_path.parent == LAB.resolve(), "report escaped private validation area")
    write_json(report_path, {
        "stage": "P3",
        "system": platform.system(),
        "architecture": platform.machine(),
        "schema_version": 16,
        "synthetic_question_count": args.size,
        "cases": cases_report,
        "legacy_cases": legacy_count,
        "web": web_report,
        "readonly_hashes_unchanged": True,
    })
    print(report_name)


if __name__ == "__main__":
    main()
