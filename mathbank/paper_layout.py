"""Small shared layout limits for paper previews and editable exports."""
import math

MAX_SOLUTION_SPACE_CM = 30.0
MAX_PAPER_QUESTION_CONTENT = 500_000
SOLUTION_LINE_PX = 21.84
SOLUTION_LINE_BP = SOLUTION_LINE_PX * 72 / 96
SOLUTION_LINE_CM = SOLUTION_LINE_PX * 2.54 / 96
MAX_SOLUTION_LINES = int(MAX_SOLUTION_SPACE_CM / SOLUTION_LINE_CM)

# (font size, nominal leading) in PDF points, before the ctex line spread.
PAPER_LINE_SPREAD = 1.3
ANSWER_MODES = ("with_questions", "answers_only")
PAPER_TYPOGRAPHY_BP = {
    "title": (18, 24),
    "subject": (14, 19),
    "subtitle": (10.5, 16),
    "section": (11, 16),
    "body": (10.5, SOLUTION_LINE_BP),
}


def _paper_integer(value, minimum, maximum, label):
    if isinstance(value, str):
        value = value.strip()
        if value.isdecimal() and len(value) <= 19:
            value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"试卷中包含无效的{label}。")
    return value


def normalized_paper_items(items) -> dict[int, tuple[dict, int]]:
    """Validate the entire cart before saving or exporting. Keep input order and explicit zeros."""
    if not isinstance(items, list) or not items:
        raise ValueError("卷面为空，试卷中至少需要包含一道题目。")
    if len(items) > 200:
        raise ValueError("单份试卷不能超过 200 道题。")
    result = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("试卷题目数据格式不正确。")
        question_id = _paper_integer(item.get("id"), 1, 2**63 - 1, "题目 ID")
        if question_id in result:
            raise ValueError("同一道题不能在一份试卷中重复出现。")
        score = _paper_integer(item.get("score", 5), 0, 100, "题目分值")
        result[question_id] = (item, score)
    return result


def paper_answer_mode(value) -> str:
    """The teacher copy can omit stems. The student copy never uses this setting."""
    if value is None:
        return "with_questions"
    if value not in ANSWER_MODES:
        raise ValueError("请选择「单独答案」或「题目＋答案」。")
    return value


def paper_typography_css() -> str:
    properties = []
    for role, (size, leading) in PAPER_TYPOGRAPHY_BP.items():
        properties.append(f"--paper-{role}-size:{size * 96 / 72:.4f}px")
        # Body paragraphs use ctex's effective baseline distance. Heading
        # rows have their own margins in the browser.
        effective_leading = leading * PAPER_LINE_SPREAD if role == "body" else leading
        properties.append(f"--paper-{role}-leading:{effective_leading * 96 / 72:.4f}px")
    return ".a4-paper-sheet{" + ";".join(properties) + "}"


def solution_space_line_count(item: dict) -> int | None:
    value = item.get("solution_space_lines")
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= MAX_SOLUTION_LINES:
        raise ValueError(f"本题留白须为 0–{MAX_SOLUTION_LINES} 的整数行数。")
    return value


def paper_question_overrides(item: dict) -> dict:
    """Extract validated, optional changes that belong to one paper only."""
    overrides = {}
    page_break = item.get("page_break_after", False)
    if not isinstance(page_break, bool):
        raise ValueError("题后分页须为布尔值。")
    if page_break:
        overrides["page_break_after"] = True
    content = item.get("content_override")
    if content is not None:
        if not isinstance(content, str) or not content.strip() or len(content) > MAX_PAPER_QUESTION_CONTENT:
            raise ValueError("本卷题文须为非空文本，且不能超过 50 万字。")
        overrides["content_override"] = content
    lines = solution_space_line_count(item)
    if lines is not None:
        overrides["solution_space_lines"] = lines
    elif item.get("solution_space") is not None:
        overrides["solution_space"] = normalize_solution_space_cm(item["solution_space"])
    return overrides


def normalize_solution_space_cm(value, default=0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        result = default
    if not math.isfinite(result):
        result = default
    return round(max(0.0, min(MAX_SOLUTION_SPACE_CM, result)), 1)


def item_solution_space_cm(item, question) -> float:
    lines = solution_space_line_count(item)
    if lines is not None:
        return lines * SOLUTION_LINE_CM
    value = item.get("solution_space")
    if value is None or value == "":
        value = question.get("solution_space", 0)
    return normalize_solution_space_cm(value)
