"""Frozen upstream PDF processing contracts; no Git refs or live API required.

The historical cloud baseline is JudgePeach/math-question-bank 1a6e50a4.
The upstream routing is frozen.  Explicit additions for knowledge labels,
teacher-entered titles and cooperative cancellation are removed from a copy
before comparing its AST with that baseline.  Every other statement remains
covered; uploads and transient storage also have real isolated HTTP tests.

The reviewed cloud-PDF coordinator includes partial-page recovery, bounded
preparation overlap, same-task split retry, and preview during source review.
The frozen source anchors and prompts still cover upstream provenance. The
isolated HTTP and browser tests cover the observable behavior.
"""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL_CLOUD_REVISION = "1a6e50a4"
# Portable AST digests generated once from the fixed upstream source at
# 1a6e50a4fcd9ce27c39088ba2d08dc231d23f448 using _ast_key below; confirmed
# identical with Python 3.10, 3.14 and 3.15. Runtime tests never read a Git revision.
FUNCTION_HASHES = {
    "run_pdf_parsing_task": (
        "835ed56f7377c68dab29e906a05bee4456dadab5905d984e9a01f23c0cc6f5a6",
        "ac6699a2e315dcced3edd2eb795b8fc49d51cdcec6fc7016bafa016b7907e458"),
    "parse_paper_text_internal": (
        "8d616efbfc715ab5d7744b6628b9f25bb26eb203d2a78be3111acc2a1529ab67",
        "2f53f5e24d8fbe1d33488a9611cd71de1e4bfbc62f1c96ad0ae8460e46b39052"),
    "post_process_pdf_parsed_questions": (
        "9ee15bb7fdf05ac8bc2cbd444f2b0698d04d3cc70c42bb3a70353f81327b7ce6",
        "bcd76d30669e036bfd3313c906cbccc182698455b293e297e8b5a471d59cb82a"),
    "parse_page_range": (
        "1874f5e6463fad1ae7f0c7e685e1af182103219a7b39f6a1c662ecfb455f3f30",
        "a6af08897a22cd9107c84dbbc872baebf0c41e697f4fd963f2e58b8a4d6f20e1"),
}

# Reviewed routing after the 2026-11-17 PDF workflow changes. The original
# upstream digest above remains fixed for provenance. Before the worker split,
# the complete run function had digest eac2053aa39419305dd9f1e42e738dad102d8e07c2a44364a7989b689710d8c3.
# Hash the worker and its extracted stages together so moving a guard into a helper
# cannot drop that guard from the regression contract.
PDF_WORKER_STAGES_AST = "69eb9ea42fe77c31a0172d1ee665f563717a855950b64322811a6e78c180808d"


def _without_import_review_increment(filename, source):
    """Undo exactly the reviewed Word/PDF recovery integration for comparison.

    Fixed [line, new block, prior block] records, independent of Git and
    the running modules. Both the block and its insertion site are checked.
    No change to the frozen AST or original module digests below.
    """
    changes = json.loads((ROOT / "tests/fixtures/pdf_import_review_delta.json").read_text(encoding="utf-8"))
    assert set(changes) == {"document_pdf_worker.py", "pdf_source_verify.py", "pdf_page_vision.py"}
    lines = source.splitlines(keepends=True)
    for line, current, prior in reversed(changes[filename]):
        start = line - 1
        end = start + len(current.splitlines())
        assert current and start >= 0 and "".join(lines[start:end]) == current, (filename, line)
        lines[start:end] = prior.splitlines(keepends=True)
    return "".join(lines)


def _ast_key(node):
    """Serialize semantic fields consistently on Python 3.10 through 3.15.

    ast.dump changed its default handling of empty lists/optional fields.
    Ignore the new defaults for type parameters (3.12) and lazy imports (3.15).
    Nonempty type parameters and explicit lazy imports stay hashed.
    """
    if isinstance(node, ast.AST):
        fields = list(ast.iter_fields(node))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Preserve a nonempty field even on an older AST host used by the
            # portability regression below, where it is absent from _fields.
            if not any(name == "type_params" for name, _ in fields) and hasattr(node, "type_params"):
                fields.append(("type_params", node.type_params))
            fields = [(name, value) for name, value in fields
                      if not (name == "type_params" and value == [])]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            fields = [(name, value) for name, value in fields
                      if not (name == "is_lazy" and value == 0)]
        return type(node).__name__ + "(" + ", ".join(
            name + "=" + _ast_key(value) for name, value in fields) + ")"
    if isinstance(node, list):
        return "[" + ", ".join(_ast_key(value) for value in node) + "]"
    return repr(node)


def test_portable_ast_omits_only_empty_version_added_type_parameters():
    ordinary = ast.parse("def f(x):\n    return x\n").body[0]
    empty = deepcopy(ordinary)
    empty.type_params = []
    assert _ast_key(empty) == _ast_key(ordinary)
    generic = deepcopy(ordinary)
    generic.type_params = [ast.Name(id="T", ctx=ast.Load())]
    assert _ast_key(generic) != _ast_key(ordinary)
    assert "type_params=[Name(id='T'" in _ast_key(generic)
    changed = ast.parse("def f(x):\n    return y\n").body[0]
    assert _ast_key(changed) != _ast_key(ordinary)


@pytest.mark.parametrize("source", ["import demo", "from demo import item"])
def test_portable_ast_preserves_explicit_lazy_imports(source):
    ordinary = _ast_key(ast.parse(source))
    assert "is_lazy" not in ordinary
    if "is_lazy" in ast.Import._fields:
        lazy = _ast_key(ast.parse("lazy " + source))
        assert "is_lazy=1" in lazy
        assert lazy != ordinary


def _replace_statement_block(node, current, original, *, count=1):
    """Allow one exact reviewed increment, never a broad function rewrite."""
    current = ast.parse(current).body
    original = ast.parse(original).body
    signature = [_ast_key(item) for item in current]
    replaced = 0

    def visit(parent):
        nonlocal replaced
        for _name, value in ast.iter_fields(parent):
            if isinstance(value, list):
                index = 0
                while index < len(value):
                    candidate = value[index:index + len(current)]
                    if (len(candidate) == len(current)
                            and all(isinstance(item, ast.AST) for item in candidate)
                            and [_ast_key(item) for item in candidate] == signature):
                        value[index:index + len(current)] = deepcopy(original)
                        replaced += 1
                        index += len(original)
                    else:
                        if isinstance(value[index], ast.AST):
                            visit(value[index])
                        index += 1
            elif isinstance(value, ast.AST):
                visit(value)
    visit(node)
    assert replaced == count, "Reviewed PDF increment changed; inspect it before updating the contract"


def _upstream_function_copy(node):
    node = deepcopy(node)
    if node.name == "parse_paper_text_internal":
        index = [arg.arg for arg in node.args.kwonlyargs].index("get_current_curriculum")
        assert node.args.kw_defaults.pop(index) is None
        node.args.kwonlyargs.pop(index)
        model_config = [(arg, value) for arg, value in zip(node.args.kwonlyargs, node.args.kw_defaults)
                        if arg.arg == "model_config"]
        assert len(model_config) == 1 and _ast_key(model_config[0][1]) == _ast_key(ast.Constant(value=""))
        node.args.kwonlyargs.remove(model_config[0][0])
        node.args.kw_defaults.remove(model_config[0][1])
        _replace_statement_block(node,
            'parse_model = model_config or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")',
            'parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")')
        parameters = zip(node.args.kwonlyargs, node.args.kw_defaults)
        pairs = [(arg, value) for arg, value in parameters if arg.arg == "pdf_max_attempts"]
        assert len(pairs) == 1 and _ast_key(pairs[0][1]) == _ast_key(ast.Constant(value=2))
        node.args.kwonlyargs.remove(pairs[0][0])
        node.args.kw_defaults.remove(pairs[0][1])
        calls = [node for node in ast.walk(node) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "request_pdf_paper_completion"]
        assert len(calls) == 1
        limits = [item for item in calls[0].keywords if item.arg == "max_attempts"]
        assert len(limits) == 1 and isinstance(limits[0].value, ast.Name) and limits[0].value.id == "pdf_max_attempts"
        calls[0].keywords.remove(limits[0])
        _replace_statement_block(node, '''
curriculum = copy.deepcopy(get_current_curriculum())
knowledge_catalog = copy.deepcopy(load_ai_knowledge_catalog())
system_instructions = build_pdf_parse_system_prompt(curriculum, generate_answers_bool, knowledge_catalog)
''', '''
system_instructions = build_pdf_parse_system_prompt(get_current_curriculum(), generate_answers_bool)
''')
        _replace_statement_block(node, '''
for question in parsed_questions:
    bind_ai_knowledge_catalog(question, knowledge_catalog)
''', "")
        _replace_statement_block(node,
            "validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)",
            "validate_import_knowledge(parsed_questions, get_current_curriculum())", count=2)
    elif node.name == "post_process_pdf_parsed_questions":
        # Only the two filesystem dependencies moved from process globals into
        # required keyword-only parameters; preserve the upstream body check.
        for arg_name, original_name in (("temp_upload_dir", "TMP_UPLOAD_DIR"), ("upload_url_prefix", "UPLOAD_DIR_REL")):
            index = next(i for i, arg in enumerate(node.args.kwonlyargs) if arg.arg == arg_name)
            assert node.args.kw_defaults.pop(index) is None
            node.args.kwonlyargs.pop(index)
            for ref in ast.walk(node):
                if isinstance(ref, ast.Name) and ref.id == arg_name:
                    ref.id = original_name
        _replace_statement_block(node, '''
knowledge_catalog = (load_ai_knowledge_catalog() if any(
    not hasattr(question.get("knowledge_points"), "catalog") for question in parsed_questions) else [])
for question in parsed_questions:
    if "knowledge_points" in question:
        annotate_ai_knowledge_points(question, knowledge_catalog)
''', "")
    return node


@pytest.mark.parametrize("function", FUNCTION_HASHES)
def test_cloud_pdf_functions_allow_only_reviewed_increments_over_original_ast(function):
    owner = {
        "run_pdf_parsing_task": "mathbank/document_pdf_worker.py",
        "parse_page_range": "mathbank/document_pdf_worker.py",
        "post_process_pdf_parsed_questions": "mathbank/document_questions.py",
        "parse_paper_text_internal": "mathbank/paper_parse.py",
    }[function]
    source = (ROOT / owner).read_text(encoding="utf-8")
    functions = {node.name: node for node in ast.parse(source).body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if function == "run_pdf_parsing_task":
        source = _without_import_review_increment("document_pdf_worker.py", source)
        stages = [node for node in ast.parse(source).body if isinstance(node, (ast.ClassDef, ast.FunctionDef))]
        assert hashlib.sha256(_ast_key(stages).encode()).hexdigest() == PDF_WORKER_STAGES_AST
        return
    node = functions[function]
    original_source, original_ast = FUNCTION_HASHES[function]
    if function == "parse_page_range":
        assert hashlib.sha256(ast.get_source_segment(source, node).encode()).hexdigest() == original_source
    canonical = _upstream_function_copy(node)
    assert hashlib.sha256(_ast_key(canonical).encode()).hexdigest() == original_ast


def test_original_processor_has_no_new_local_draft_or_parallel_rules():
    body = (ROOT / "mathbank" / "document_pdf_worker.py").read_text(encoding="utf-8")
    for name in ("execute_legacy_pdf_parse", "execute_pdf_local_draft", "structured_fragments",
                 "PdfFigurePipeline", "run_pdf_pipeline", "run_project_legacy_parse",
                 "request_pdf_parallel_split", "request_pdf_full_context_split"):
        assert name not in body
    assert "prepare_pdf_task_plan" in body
    assert "request_pdf_hybrid" in body
    assert "verify_pdf_source_suspicions" in body
    # The upstream source retained proven native/transcript metadata routing;
    # forcing every plan to full-body API would be another behavioral change.
    assert 'pdf_plan["mode"] in {"hybrid", "whole_metadata"}' in body
    assert 'max_workers=min(len(plan.pages_requiring_ocr), ocr_capacity.total)' in body
    assert "iter_pdf_page_requests(" in body
    assert "ocr_capacity.page_slot(input_bytes, check_cancelled=check_request_cancelled)" in body


MODULE_HASHES = {
    "pdf_figures.py": "ac4da7da10dfcf9630e234019e9a8030f4d2765481572ddec296d795b5112b16",
    "pdf_inspector_helper.py": "c4e17353afa406daf9990ba8d533f2dca16ed10908bb82c534fab0c8a4dd3fbf",
    "pdf_page_vision.py": "c2362c7f64f4397f07e488dcc4aca5d970347d305cc9b528ee61e3db7bdd86ef",
    "pdf_region_vision.py": "a6a7c95882f12a8aab05da4fc061b865d037399e2bc2754be5bd1a3cecee43bd",
    "pdf_source_verify.py": "c1bfb8096abdf289044bf2a54d5c3abc1822b56835f9ba7459a7ec4bc3d249c6",
    "pdf_vision_request.py": "43a13a271ebe5ef67cb67ed2625fdcd293bf591dbee265fd94a6aacb75f0fa10",
}

# Reviewed 2026-10-25: only page diagnostics may be cleaned/ignored locally;
# markdown, figure identities, completeness and response finish remain strict.
# Keep the upstream module hash above as the original provenance baseline.
PDF_PAGE_DIAGNOSTICS_SHA256 = "7c29d3028404dc62237c1c35ebf7f1fdecd6cc9b18b5598d29c9f77716b79f51"

# Reviewed 2026-10-28: usable page/region text survives malformed or missing
# auxiliary layout fields. Missing finish metadata is accepted only after
# content validation; explicit truncation and region identities remain strict.
PDF_AUXILIARY_TOLERANCE_SHA256 = {
    "pdf_page_vision.py": "e813c4aa0f241575554cbe8dd2825ccedf7ce38fd8dfb48bf0215d98e3bf8ffd",
    "pdf_region_vision.py": "f8ab5a99ece470c50b98a53ba5c9946cebd4b0dd457e3ee3028eabccbfeb770b",
}


# Reviewed in the PDF test branch: guard corrupt choice grids and refine
# figure crops from physical source evidence. Preserve older provenance above.
PDF_FIDELITY_MODULE_SHA256 = {'pdf_figures.py': '0040446c7e9e3f0d3c2a52090041e7bbc038635c480e13f7def10fa933fc1c5a', 'pdf_inspector_helper.py': '73f30b1dc0f51f6cdc8767f0cf5cebb764b3822f449327c1fa46fa404987da94'}


@pytest.mark.parametrize("filename", MODULE_HASHES)
def test_cloud_pdf_modules_match_original_bytes(filename):
    content = (ROOT / "mathbank" / filename).read_bytes()
    if filename == "pdf_figures.py":
        # Only the two local vector-crop hooks are new. Retain the previous
        # byte contract for candidate checks, slot selection and paid requests.
        source = content.decode("utf-8")
        for current, previous in (
            ('            **({"vector_labels_extended": True} if refined.get("vector_labels_extended") else {}),\n', ''),
            ('                    vector_options = ({"layout": (info, figure, figures)}\n'
             '                                      if not info.get("full_page_image") and any(\n'
             '                                          c.get("type") == "vector" for c in info["candidates"]) else {})\n'
             '                    path = crop_pdf_figure(page, figure["bbox"], output_dir, url_prefix,\n'
             '                                           f"pdf_figure_{task_id}_{page_index}_{figure[\'id\']}", **vector_options)',
             '                    path = crop_pdf_figure(page, figure["bbox"], output_dir, url_prefix,\n'
             '                                           f"pdf_figure_{task_id}_{page_index}_{figure[\'id\']}")'),
        ):
            assert source.count(current) == 1
            source = source.replace(current, previous)
        content = source.encode("utf-8")
    if filename in {"pdf_source_verify.py", "pdf_page_vision.py"}:
        content = _without_import_review_increment(filename, content.decode("utf-8")).encode("utf-8")
    if filename in PDF_FIDELITY_MODULE_SHA256:
        assert hashlib.sha256(content).hexdigest() == PDF_FIDELITY_MODULE_SHA256[filename]
        return
    if filename in PDF_AUXILIARY_TOLERANCE_SHA256:
        assert hashlib.sha256(content).hexdigest() == PDF_AUXILIARY_TOLERANCE_SHA256[filename]
        return
    if filename == "pdf_vision_request.py":
        # The single-image/new callers may request one attempt; old PDF callers
        # retain the same default two-attempt budget and transport behavior.
        source = content.decode("utf-8")
        increments = [
            ("    max_attempts: int = PDF_VISION_MAX_ATTEMPTS,\n", ""),
            ('    if type(max_attempts) is not int or not 1 <= max_attempts <= PDF_VISION_MAX_ATTEMPTS:\n'
             '        raise ValueError("PDF 请求最多允许1或2次尝试。")\n', ""),
            ("range(1, max_attempts + 1)", "range(1, PDF_VISION_MAX_ATTEMPTS + 1)"),
            ('"max_attempts": max_attempts', '"max_attempts": PDF_VISION_MAX_ATTEMPTS'),
            ("retrying=retryable and number < max_attempts", "retrying=retryable and number < PDF_VISION_MAX_ATTEMPTS"),
        ]
        for current, original in increments:
            assert source.count(current) == 1
            source = source.replace(current, original)
        content = source.encode("utf-8")
    assert hashlib.sha256(content).hexdigest() == MODULE_HASHES[filename]


PROMPT_PAGE_INFO = {
    "page_index": 2,
    "candidates": [
        {"id": "p3-r1", "bbox": [120, 160, 460, 580], "type": "raster",
         "native_box_eligible": True, "native_bbox_points": [32, 45, 132, 165],
         "private_diagnostic": "not-model-data"},
        {"id": "p3-v1", "bbox": [510, 610, 830, 880], "type": "vector",
         "native_box_eligible": False},
    ],
    "figure_slots": [{"id": "p3-s1", "label": "图1"}],
}
PROMPT_SOURCE = '16. 如图，$f(x)=\\dfrac{x+1}{x-1}$。\n[插图待补: 图1]\n求函数的定义域。'
PROMPT_CURRICULUM = {
    "必修一": {"3. 函数的概念与性质": ["3.1 函数的概念及其表示"]},
    "选修一": {"3. 圆锥曲线的方程": []},
}
PROMPT_HASHES = {
    "common_ocr": "e8fcc55b4ae71227aab446e985ef53ad6d13b370b48d92d1b14f8eea2e56d70e",
    "visual_fidelity": "48c66a4789adfe7317d41cae38a1f896c409fe138834d81e7adc990eadc05452",
    "structured_output": "0d6f1268827c7ddb8563e90ba9274a9bacdb2ac2cc3bfa3f3cdb20fc861258bd",
    "page_vision": "84a1fff5da490b94458e6989b8b8708fb48de72d946b67eebed1bcc01e567953",
    "layout": "badaa41235ac862f14fe72fa3f668e7af3769844379da6d2ad507bb793b82b35",
    "parse_extract": "8932113bdb616d093643c90113b5f9cbf873f4df04e968c3aa1c1c33442e82e6",
    "parse_generate": "502b481838209420ca7b671219dafeaa82761728887c294f537c4928f43df1c8",
    "region_figures": "08c5141d98b8649d066544ac22be5744a404dba1395bd316b74bcfa18c7f9d7b",
    "region_text": "3a81e78d607f18b2dc49a89fdb0c7ae024d3ce0063c4486d05b930b042fc0bff",
}


@pytest.mark.parametrize("name", PROMPT_HASHES)
def test_cloud_pdf_paid_prompt_outputs_match_original_golden(name):
    """Hash actual strings sent by original builders, including shared literals.

    Expected digests were generated once by executing prompts.py from the
    frozen upstream revision. Runtime tests neither fetch Git nor execute a
    historical fixture which could accidentally change with current code.
    """
    from mathbank import prompts

    regions = [{"id": "r1", "page_info": PROMPT_PAGE_INFO},
               {"id": "r2", "page_info": {"candidates": []}}]
    values = {
        "common_ocr": lambda: prompts.PDF_ORIGINAL_COMMON_OCR_PROMPT,
        "visual_fidelity": lambda: prompts.PDF_VISUAL_FIDELITY_RULE,
        "structured_output": lambda: prompts.PDF_STRUCTURED_OUTPUT_INSTRUCTIONS,
        "page_vision": lambda: prompts.build_pdf_page_vision_prompt(PROMPT_PAGE_INFO),
        "layout": lambda: prompts.build_pdf_layout_prompt(PROMPT_SOURCE, PROMPT_PAGE_INFO),
        "parse_extract": lambda: prompts.build_pdf_parse_system_prompt(PROMPT_CURRICULUM, False),
        "parse_generate": lambda: prompts.build_pdf_parse_system_prompt(PROMPT_CURRICULUM, True),
        "region_figures": lambda: prompts.build_pdf_region_vision_prompt(regions, include_figures=True),
        "region_text": lambda: prompts.build_pdf_region_vision_prompt(regions, include_figures=False),
    }
    value = values[name]()
    if name == "page_vision":
        wire_example = (
            r'转义示例（不抄内容）：{"markdown":"第一行\n$x\\ne 0$，$\\frac{1}{x}$，$\\begin{cases}x=1\\\\y=2\\end{cases}$"}。'
            r"公式命令在JSON中以两个反斜杠开头，公式内不得用换行符代替反斜杠。代数式、关系符和负号逐个核对。"
        )
        assert value.count(wire_example) == 1
        value = value.replace(wire_example, "")
        continuation = (
            "跨页例外：本页末只有前三项时，choices内只写所见三项并闭合，下一页首单独的（D）保留原标号。"
            "page_complete只核对本页可见内容，正常跨页不算缺失，不猜补或在正文加说明。"
            "保留原题号形式，主问题、分节标题和答案区各题分别另起一行。tabular列数须与每行实际单元格数一致。同题多空在同一个原题号下依次抄录。warnings只列未解决的疑点，不重复描述正常排版或已解释的候选。")
        assert value.count(continuation) == 1
        value = value.replace(continuation, "")
    if name in {"parse_extract", "parse_generate"}:
        from mathbank.ai_knowledge_points import build_ai_knowledge_prompt
        addition = build_ai_knowledge_prompt()
        field = '      "knowledge_points": [],\n'
        assert value.count(addition) == value.count(field) == 1
        value = value.replace(addition, "").replace(field, "")
        # The reviewed field-name cleanup is shared by several JSON protocols.
        # Preserve the frozen body-generation prompt around that exact change.
        current = ("确定最终章节后，只有该章内唯一且有依据的小节才可写入当前输出协议的小节字段；"
                   "若该章涉及多个小节且不能可靠确定唯一主小节，小节字段必须为空字符串，表示整章待细分。"
                   "小节字段名称或路径码须服从本次JSON协议，不新增其他字段。"
                   "以上目录先后规则仅决定教材定位；独立knowledge_points仍按各小问直接目标与实际解析区分main/auxiliary，"
                   "不能将较后章节、解题中用到的模块或核心方法自动当作主要考查。")
        original = ("确定最终章节后，只有该章内唯一且有依据的小节才可写入 `knowledge`；若该章涉及多个小节且不能可靠确定唯一主小节，"
                    "`knowledge` 必须为空字符串，表示整章待细分。")
        assert value.count(current) == 1
        value = value.replace(current, original)
    expected = ("65d121a77b28a165e8fdc6241173f873eec660b6df51daa6f2319a40925d16b4"
                if name == "page_vision" else PROMPT_HASHES[name])
    assert hashlib.sha256(value.encode("utf-8")).hexdigest() == expected
