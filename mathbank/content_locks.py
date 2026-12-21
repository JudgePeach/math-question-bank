"""Lossless source-fragment locks for AI-assisted document splitting.

The model sees formulas in their original sentences and is asked for stable
references. ID-less output is checked against local source positions before
restoring exact source bytes; uncertain results remain available for review.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import Counter, defaultdict
import re
import unicodedata
from typing import Any

from mathbank.question_assets import _mask_literals, markdown_literal_ranges


_LOCK_TAG = "mathbank-math"


class ContentLockIntegrityError(ValueError):
    """Raised when a splitting response loses or duplicates protected content."""


@dataclass(frozen=True)
class ContentLock:
    lock_id: str
    original: str


def _is_escaped(value: str, index: int) -> bool:
    backslashes = 0
    cursor = index - 1
    while cursor >= 0 and value[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _find_math_end(value: str, start: int, delimiter: str) -> int:
    cursor = start + len(delimiter)
    while cursor < len(value):
        end = value.find(delimiter, cursor)
        if end < 0:
            return -1
        if not _is_escaped(value, end):
            return end + len(delimiter)
        cursor = end + len(delimiter)
    return -1


_MATH_ENVIRONMENTS = (
    "equation", "equation*", "align", "align*", "gather", "gather*",
    "aligned", "alignedat", "gathered", "split", "multline", "multline*",
    "eqnarray", "eqnarray*", "displaymath", "math", "array", "cases",
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix",
    "smallmatrix",
)


def _next_math_span(source: str, cursor: int) -> tuple[int, int] | None:
    candidates: list[tuple[int, str, str]] = []
    for opening, closing in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        start = source.find(opening, cursor)
        while start >= 0 and _is_escaped(source, start):
            start = source.find(opening, start + len(opening))
        if start >= 0:
            candidates.append((start, opening, closing))
    for environment in _MATH_ENVIRONMENTS:
        opening = rf"\begin{{{environment}}}"
        start = source.find(opening, cursor)
        while start >= 0 and _is_escaped(source, start):
            start = source.find(opening, start + len(opening))
        if start >= 0:
            candidates.append((start, opening, rf"\end{{{environment}}}"))
    if not candidates:
        return None
    start, opening, closing = min(candidates, key=lambda item: (item[0], -len(item[1])))
    end = _find_math_end(source, start, closing)
    if end < 0:
        return None
    return start, end


def _literal_math_scan_source(value: str, literal_ranges) -> str:
    """Keep offsets, but literal delimiter examples cannot stop real math scans."""
    if not literal_ranges:
        return value
    chars = list(value)
    for left, right in literal_ranges:
        for index in range(max(0, left), min(len(value), right)):
            if chars[index] not in "\r\n":
                chars[index] = " "
    return "".join(chars)


def _is_choice_answer_blank(source: str, start: int, end: int) -> bool:
    """The empty answer bracket immediately before choices is layout, not math."""
    value = source[start:end].strip()
    for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
        if value.startswith(opening) and value.endswith(closing):
            value = value[len(opening):-len(closing)]
            break
    value = re.sub(r'\\(?:left|right)\b', '', value)
    spacing = r'(?:(?:\\(?:quad|qquad|enspace|thinspace|space)\b|\\[,;:! ])\s*)+'
    if re.fullmatch(r'\s*' + spacing, value):
        return bool(re.search(r'[（(][ \t]*$', source[:start]) and re.match(
            r'\s*[）)][ \t]*[。．.]?\s*(?:\\begin\{choices\}|(?:\*\*)?A[.．、])', source[end:]
        ))
    if not re.fullmatch(r'\(\s*(?:(?:\\(?:quad|qquad|enspace|thinspace|space)\b|\\[,;:! ])\s*)*\)', value):
        return False
    return bool(re.match(r'\s*[。．.]?\s*(?:\\begin\{choices\}|(?:\*\*)?A[.．、])', source[end:]))


def _strip_choice_answer_blanks(value: str) -> str:
    spans = []
    cursor = 0
    while cursor < len(value):
        span = _next_math_span(value, cursor)
        if span is None:
            break
        if _is_choice_answer_blank(value, *span):
            spans.append(span)
        cursor = span[1]
    for start, end in reversed(spans):
        value = value[:start] + value[end:]
    return value


def lock_visible_math(value: str, scope: str, *, literal_ranges=()) -> tuple[str, list[ContentLock]]:
    """Wrap common balanced TeX math forms while keeping formulas visible."""
    source = str(value or "")
    safe_scope = re.sub(r"[^A-Za-z0-9_-]", "", str(scope or "DOCX"))[:48] or "DOCX"
    parts: list[str] = []
    locks: list[ContentLock] = []
    cursor = 0
    formula_index = 0
    metadata_ranges = _paper_metadata_ranges(source)
    scan_source = _literal_math_scan_source(source, literal_ranges)

    while cursor < len(source):
        span = _next_math_span(scan_source, cursor)
        if span is None:
            parts.append(source[cursor:])
            break
        start, end = span
        literal_end = max((right for left, right in literal_ranges if left < end and start < right), default=None)
        if literal_end is not None:
            parts.append(source[cursor:literal_end])
            cursor = literal_end
            continue
        original = source[start:end]
        if (not original.strip() or _is_choice_answer_blank(source, start, end)
                or any(left <= start and end <= right for left, right in metadata_ranges)):
            parts.append(source[cursor:end])
            cursor = end
            continue

        formula_index += 1
        lock_id = f"MBM_{safe_scope}_{formula_index:04d}"
        parts.append(source[cursor:start])
        parts.append(f'<{_LOCK_TAG} id="{lock_id}">{original}</{_LOCK_TAG}>')
        locks.append(ContentLock(lock_id=lock_id, original=original))
        cursor = end

    return "".join(parts), locks


def _reference_literal_ranges(value: str, *, tex_comments: bool = True) -> list[tuple[int, int]]:
    """Literal examples cannot supply a mathematical shell around an ID."""
    ranges = []
    for pattern in (
        r"```[\s\S]*?(?:```|$)", r"~~~[\s\S]*?(?:~~~|$)", r"(`+)[^\n]*?\1(?!`)",
        r"\\begin\{(tikzpicture|verbatim\*?|Verbatim\*?|lstlisting|minted|comment)\}[\s\S]*?(?:\\end\{\1\}|$)",
        r"(?i)<(code|pre)\b[^>]*>[\s\S]*?(?:</\1\s*>|$)",
        r"\\(?:verb|Verb|lstinline)\*?(?:\[[^\]\n]*\])?([^\w\s{])[^\n]*?\1",
        r"\\mintinline(?:\[[^\]\n]*\])?\{[^{}\n]*\}([^\w\s{])[^\n]*?\1",
        r"!?\[[^\[\]\n]*\]\([^\n)]*\)", r"(?i)https?://[^\s<>]+",
    ):
        ranges.extend(match.span() for match in re.finditer(pattern, value))
    literal = re.compile(
        r"\\(?:(?:detokenize|url|path)|lstinline\*?(?:\[[^\]\n]*\])?"
        r"|mintinline(?:\[[^\]\n]*\])?\{[^{}\n]*\})\s*\{"
    )
    for match in literal.finditer(value):
        if _is_escaped(value, match.start()):
            continue
        depth, end = 1, match.end()
        while end < len(value) and depth:
            if not _is_escaped(value, end):
                depth += (value[end] == '{') - (value[end] == '}')
            end += 1
        ranges.append((match.start(), end))
    if tex_comments:
        ranges.extend(match.span() for match in re.finditer(r'%[^\n]*', value)
                      if not _is_escaped(value, match.start()))
    return ranges


def _reference_shell_spans(value: str, references: list[re.Match], *, tex_comments: bool = True) -> dict[tuple[int, int], tuple[int, int]]:
    """Locate only whole whitespace-padded math shells containing one reference.

    Mask complete reference nodes before scanning, since their read-only XML
    bodies may already contain dollar delimiters. The returned offsets still
    refer to the untouched model text; no formula/source comparison is changed.
    """
    literal_ranges = [span for span in _reference_literal_ranges(value, tex_comments=tex_comments)
                      if not any(match.start() <= span[0] < match.end() for match in references)]
    masked = list(value)
    for left, right in (match.span() for match in references):
        masked[left:right] = ['\n' if char == '\n' else ' ' for char in value[left:right]]
    probe = ''.join(masked)
    # Prefer whichever complete construct opens first. A URL inside genuine
    # math must not conceal its closing dollar, including in the strict path
    # after an earlier reference has already been restored to that math.
    literals = sorted(literal_ranges, key=lambda span: (span[0], -span[1]))
    spans, literal_ranges, cursor, index = set(), [], 0, 0
    opening_pattern = re.compile(r'\$|\\[([]|\\begin\{(?:' + '|'.join(map(re.escape, _MATH_ENVIRONMENTS)) + r')\}')
    while cursor < len(probe):
        while index < len(literals) and literals[index][0] < cursor:
            index += 1
        literal = literals[index] if index < len(literals) else None
        span = _next_math_span(probe, cursor)
        if literal is not None and (span is None or literal[0] <= span[0]):
            if span is None and any(not _is_escaped(probe, match.start())
                                    for match in opening_pattern.finditer(probe, cursor, literal[0])):
                break  # An earlier unterminated math opener stays uncertain.
            literal_ranges.append(literal)
            cursor = literal[1]
        elif span is not None:
            spans.add(span)
            cursor = span[1]
        else:
            break
    result = {}
    for reference in references:
        start, end = reference.span()
        if any(left <= start and end <= right for left, right in literal_ranges):
            continue
        left, right = start, end
        while left and value[left - 1].isspace():
            left -= 1
        while right < len(value) and value[right].isspace():
            right += 1
        for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
            begin, finish = left - len(opening), right + len(closing)
            if (begin < 0 or value[begin:left] != opening or value[right:finish] != closing
                    or _is_escaped(value, begin) or _is_escaped(value, right)
                    or (begin, finish) not in spans):
                continue
            if opening.startswith('$') and ((begin and value[begin - 1] == '$')
                                            or (finish < len(value) and value[finish] == '$')):
                continue
            result[start, end] = begin, finish
            break
    return result


def _restore_lock_in_text(value: str, lock: ContentLock) -> tuple[str, int, bool]:
    text = str(value or "")
    token_pattern = re.compile(r"\[\[\s*" + re.escape(lock.lock_id) + r"\s*\]\]")
    tag_pattern = re.compile(
        rf"<{_LOCK_TAG}\b[^>]*\bid\s*=\s*(['\"])"
        + re.escape(lock.lock_id)
        + rf"\1[^>]*>(.*?)</{_LOCK_TAG}\s*>",
        flags=re.DOTALL | re.IGNORECASE,
    )
    token_matches = list(token_pattern.finditer(text))
    tag_matches = list(tag_pattern.finditer(text))
    count = len(token_matches) + len(tag_matches)
    modified = any(match.group(2) != lock.original for match in tag_matches)
    if count == 1:
        reference = (token_matches or tag_matches)[0]
        shells = _reference_shell_spans(text, list(_REFERENCE.finditer(text)))
        start, end = shells.get(reference.span(), reference.span())
        text = text[:start] + lock.original + text[end:]
    return text, count, modified


def restore_visible_math(
    questions: list[dict[str, Any]],
    locks: list[ContentLock],
) -> dict[str, int]:
    """Restore every lock exactly once across question content and original answers."""
    report = {
        "math_locks_created": len(locks),
        "math_locks_restored": 0,
        "math_locks_overwritten": 0,
        "math_locks_missing": 0,
        "math_locks_duplicated": 0,
    }
    missing: list[str] = []
    duplicated: list[str] = []
    evidence_owners: dict[tuple[int, str], set[str]] = defaultdict(set)

    # Work on copies: a later missing ID must not leave earlier formulas restored.
    staged = [dict(question) for question in questions]
    for lock in locks:
        occurrences: list[tuple[int, dict[str, Any], str, str, int, bool]] = []
        total = 0
        for q_index, question in enumerate(staged):
            for field in ("content", "answer_markdown"):
                field_value = question.get(field, "")
                if not isinstance(field_value, str):
                    continue
                restored, count, modified = _restore_lock_in_text(field_value, lock)
                if count:
                    occurrences.append((q_index, question, field, restored, count, modified))
                    total += count
        if total == 0:
            missing.append(lock.lock_id)
            continue
        if total != 1:
            duplicated.append(lock.lock_id)
            continue
        q_index, question, field, restored, _count, modified = occurrences[0]
        question[field] = restored
        evidence_owners[q_index, field].add(lock.lock_id)
        report["math_locks_restored"] += 1
        if modified:
            report["math_locks_overwritten"] += 1

    report["math_locks_missing"] = len(missing)
    report["math_locks_duplicated"] = len(duplicated)
    if missing or duplicated:
        details = []
        if missing:
            details.append("丢失 " + ", ".join(missing[:6]))
        if duplicated:
            details.append("重复 " + ", ".join(duplicated[:6]))
        raise ContentLockIntegrityError(
            "AI 拆题时未完整保留公式定位标记（" + "；".join(details) + "），"
            "系统已停止本次结果，避免公式静默丢失或串题。"
        )
    _restore_knowledge_point_evidence(staged, locks, evidence_owners)
    for question, restored_question in zip(questions, staged):
        question.update(restored_question)
    return report


@dataclass(frozen=True)
class _Formula:
    start: int
    end: int
    formula: str
    lock_id: str | None = None
    overwritten: bool = False


@dataclass(frozen=True)
class _SourcePart:
    text: str
    number: int | None
    field: str
    formulas: tuple[_Formula, ...]
    owner: int | None = None
    source_start: int = 0
    source_end: int = 0


@dataclass(frozen=True)
class _NumericAtom:
    start: int
    end: int
    literal: str
    formula: _Formula | None = None


@dataclass(frozen=True)
class _NumericComparison:
    signature: str
    numbers: tuple[_NumericAtom, ...]
    formulas: tuple[_Formula, ...]


_REFERENCE = re.compile(
    r'<mathbank-math\b[^>]*>.*?</mathbank-math\s*>'
    r'|\[\[\s*MBM_[A-Za-z0-9_-]+\s*\]\]'
    r'|\bMBM_[A-Za-z0-9_-]+\b', re.DOTALL | re.IGNORECASE,
)
_KNOWLEDGE_REFERENCE = re.compile(
    r'<mathbank-math\b[^>]*>.*?</mathbank-math\s*>'
    r'|\[\[\s*MBM_[A-Za-z0-9_-]+\s*\]\]', re.DOTALL | re.IGNORECASE,
)
_KNOWLEDGE_TAG_OPEN = re.compile(
    r'''<mathbank-math\s+id\s*=\s*(["'])(MBM_[A-Za-z0-9_-]+)\1\s*>''',
    re.IGNORECASE,
)


def _knowledge_evidence_references(value: str, *, tex_comments=True):
    """Only complete protocol references outside literal examples are active."""
    references = list(_KNOWLEDGE_REFERENCE.finditer(value))
    literals = [span for span in _reference_literal_ranges(value, tex_comments=tex_comments)
                if not any(ref.start() <= span[0] < ref.end() for ref in references)]
    return [ref for ref in references
            if not any(left <= ref.start() and ref.end() <= right for left, right in literals)]


def _restore_knowledge_point_evidence(questions, locks, owners, *, tex_comments=True):
    """Restore point quotes from trusted locks owned by this question/field."""
    from .ai_knowledge_points import restore_ai_knowledge_evidence
    by_id = {lock.lock_id: lock for lock in locks}
    for q_index, question in enumerate(questions):
        def restore_text(value, source_field):
            if not isinstance(source_field, str):
                return value
            references = _knowledge_evidence_references(value, tex_comments=tex_comments)
            shells = _reference_shell_spans(value, references, tex_comments=tex_comments)
            allowed = owners.get((q_index, source_field), set())
            replacements = []
            for reference in references:
                raw = reference.group()
                if raw.startswith('[['):
                    lock_id = raw[2:-2].strip()
                else:
                    opening = raw[:raw.find('>') + 1]
                    tag = _KNOWLEDGE_TAG_OPEN.fullmatch(opening)
                    lock_id = tag[2] if tag else None
                if lock_id not in allowed or lock_id not in by_id:
                    continue
                start, end = shells.get(reference.span(), reference.span())
                replacements.append((start, end, by_id[lock_id].original))
            for start, end, original in sorted(replacements, reverse=True):
                value = value[:start] + original + value[end:]
            return value
        restore_ai_knowledge_evidence(question, restore_text)


# A bracketed number by itself is usually a subquestion. Only the full
# exam-score declaration makes it a top-level heading. Keep the two existing
# capture groups for all readers of this pattern.
_POINTS = r'(?:\d{1,3}|\$[ \t]*\d{1,3}[ \t]*\$)'
_EXAM_SCORE = r'[（(][ \t]*本小?题[ \t]*(?:满分[ \t]*)?' + _POINTS + r'[ \t]*分[ \t]*[）)]'
_NUMBER = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?(?:\\noindent[ \t]*)?'
    r'(?:(?:\\(?:textbf|textit|textrm)[ \t]*\{)|\*\*|__)?[ \t]*(?:【[ \t]*)?'
    r'(?:(?!(?:(?:\\(?:textbf|textit|textrm)[ \t]*\{)|\*\*|__)?[ \t]*\d{1,3}[ \t]*(?:\}|\*\*|__)?[ \t]*[：:])'
    r'(?:题(?:目)?[ \t]*)?(?:(?:\\(?:textbf|textit|textrm)[ \t]*\{)|\*\*|__)?[ \t]*(\d{1,3})'
    r'[ \t]*(?:(?:\}|\*\*|__)[ \t]*)?(?:\\\.(?!\d)|[.．、](?!\d)|[：:])'
    r'|(?:第[ \t]*(?=\d{1,3}[ \t]*题)|[（(][ \t]*(?=\d{1,3}[ \t]*[）)]))'
    r'(\d{1,3})[ \t]*(?:题[：:]?|[）)][ \t]*' + _EXAM_SCORE + r'))'
    r'[ \t]*(?:】[ \t]*)?(?:\}|\*\*|__)?[ \t]*',
    re.MULTILINE,
)
_SECTION_NAME = r'(?:单项选择题|多项选择题|单选题|多选题|选择题|填空题|解答题)'
_ORDINAL = r'[一二三四五六七八九十]+(?:\*\*|__)?(?:[、､．.]|[ \t　]+(?=' + _SECTION_NAME + r'))'
_HEADING = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?'
    r'(?:\\(?:section|subsection)\*?[ \t]*\{|\\textbf[ \t]*\{|\*\*|__)?'
    r'(?:' + _ORDINAL + r'|参考答案|答案与解析|试题解析|参考解析'
    r'|数学[ \t　]*参考答案(?:[及与]多维细目表)?[ \t]*$'
    r'|多维细目表[ \t]*$(?=\s*\\begin\{tabular\}))',
    re.MULTILINE,
)
_ANSWER_LABEL = r'【(?:[^【】\n]{0,12})?(?:答案|解析|解答|详解|分析)】'
_ANSWER_START = re.compile(
    r'(?:\n\s*|(?=【))(?:' + _ANSWER_LABEL + r'|(?:参考答案|答案|解答|解)[：:])'
    r'|\\begin\{(?:solution|answer)\}',
)
_SOURCE_ANSWER_TOKEN = re.compile(
    _ANSWER_LABEL + r'|(?:参考答案|答案|解析|详解|分析|解答|解)[：:]'
    r'|\\begin\{(?:solution|answer)\}',
)
_SOURCE_ANSWER_STYLE = re.compile(r'\\(?:textbf|textit|textrm)[ \t]*\{[ \t\r\n]*$')


@dataclass(frozen=True)
class SourceAnswerBoundary:
    """An exact source event, including owned label wrappers and line whitespace."""

    start: int
    end: int
    label_start: int
    label_end: int
    wrappers: tuple[tuple[int, int, int, int], ...] = ()


def _source_style_group_end(source: str, opening: int, end: int) -> int | None:
    depth = 0
    escaped = False
    for position in range(opening, end):
        character = source[position]
        if character == '\\':
            escaped = not escaped
            continue
        if escaped:
            escaped = False
            continue
        if character == '{':
            depth += 1
        elif character == '}':
            depth -= 1
            if depth == 0:
                return position + 1
    return None


def _source_answer_table_ranges(source: str) -> list[tuple[int, int]]:
    stack = []
    ranges = []
    for match in re.finditer(r'\\(begin|end)\{(tabular\*?|tabularx|longtable|tblr|longtblr|talltblr)\}', source):
        action, name = match.groups()
        if action == 'begin':
            stack.append((name, match.start()))
        elif stack and stack[-1][0] == name:
            _, start = stack.pop()
            if not stack:
                ranges.append((start, match.end()))
        elif stack:
            # An unbalanced table does not license a plain label inside it.
            ranges.append((stack[0][1], len(source)))
            stack.clear()
    if stack:
        ranges.append((stack[0][1], len(source)))
    return ranges


def find_source_answer_start(
    source: str, start: int = 0, end: int | None = None, *,
    excluded_ranges=None, table_ranges=None, literal_mask: str | None = None,
) -> SourceAnswerBoundary | None:
    """Locate one source answer role without changing text or offsets.

    Bare labels are roles only at a physical line start, including complete
    textbf/textit/textrm or **/__ wrappers. Explicit bracket/environment labels
    retain their historical inline behavior; callers can then reject an inline
    boundary. New plain labels never split a table cell. Known legacy bracket
    labels remain available for the existing one-cell answer-table comparison.
    """
    end = len(source) if end is None else end
    if excluded_ranges is None:
        literal = markdown_literal_ranges(source)
        excluded_ranges = [*literal, *[(item.start, item.end) for item in _formulas(source, literal_ranges=literal)]]
    if table_ranges is None:
        table_ranges = _source_answer_table_ranges(source)
    if literal_mask is None:
        literal_mask = _mask_literals(source, tex_comments=False)
    for label in _SOURCE_ANSWER_TOKEN.finditer(source, start, end):
        if (literal_mask[label.start():label.end()] != source[label.start():label.end()]
                or any(left < label.end() and label.start() < right for left, right in excluded_ranges)):
            continue
        left = label.start()
        wrappers = []
        for _ in range(4):
            prefix_start = max(start, left - 96)
            style = _SOURCE_ANSWER_STYLE.search(source[prefix_start:left])
            if style:
                wrapper_start = prefix_start + style.start()
                if _is_escaped(source, wrapper_start):
                    break
                opening = source.find('{', wrapper_start, left)
                closing = _source_style_group_end(source, opening, end)
                if closing is None or closing < label.end():
                    break
                wrappers.append((wrapper_start, closing, opening + 1, closing - 1))
                left = wrapper_start
                continue
            marker = source[left - 2:left] if left - 2 >= start else ''
            if marker in ('**', '__') and not _is_escaped(source, left - 2):
                if left - 3 >= start and source[left - 3] == marker[0]:
                    break
                closing = source.find(marker, label.end(), end)
                if closing >= 0:
                    wrappers.append((left - 2, closing + 2, left, closing))
                    left -= 2
                    continue
            break
        line_start = source.rfind('\n', start, left) + 1
        line_start = max(start, line_start)
        at_line_start = not source[line_start:left].strip()
        explicit = label.group().startswith(('【', r'\begin'))
        if not explicit and (not at_line_start or any(a <= label.start() < b for a, b in table_ranges)):
            continue
        boundary_start = left
        if at_line_start:
            while boundary_start > start and source[boundary_start - 1].isspace():
                boundary_start -= 1
        removed_start, boundary_end = label.start(), label.end()
        for wrapper_start, wrapper_end, body_start, body_end in wrappers:
            if not (source[body_start:removed_start] + source[boundary_end:body_end]).strip():
                removed_start, boundary_end = wrapper_start, wrapper_end
        return SourceAnswerBoundary(boundary_start, boundary_end, label.start(), label.end(), tuple(wrappers))
    return None


def strip_source_answer_label(value: str) -> str:
    """Consume only a leading owned role label, preserving real body emphasis."""
    boundary = find_source_answer_start(value)
    if boundary is None or value[:boundary.start].strip():
        return value
    left, right = boundary.label_start, boundary.label_end
    for start, end, body_start, body_end in boundary.wrappers:
        if not (value[body_start:left] + value[right:body_end]).strip():
            left, right = start, end
    return (value[:left] + value[right:]).strip()
_FOOTER_DOT_CONTENT = r'(?:\\(?:cdot|bullet)(?![A-Za-z])|[·•⋅∙])'
_FOOTER_DOT = (
    r'(?:' + _FOOTER_DOT_CONTENT + r'|\$\$[ \t]*' + _FOOTER_DOT_CONTENT + r'[ \t]*\$\$'
    r'|\$[ \t]*' + _FOOTER_DOT_CONTENT + r'[ \t]*\$'
    r'|\\\([ \t]*' + _FOOTER_DOT_CONTENT + r'[ \t]*\\\)'
    r'|\\\[[ \t]*' + _FOOTER_DOT_CONTENT + r'[ \t]*\\\])'
)
_FOOTER_SUBJECT = r'数[ \t]*(?:[学學](?:[ \t]*[试試][ \t]*[题題卷])?|试)'
_PAGE_FOOTER = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*|__|\\textbf[ \t]*\{)?'
    r'(?:(?:(?:高|初)[ \t]*[一二三][ \t]*)?' + _FOOTER_SUBJECT
    + r'[ \t]*(?:' + _FOOTER_DOT + r'[ \t]*)?)?'
    r'第[ \t]*\d+[ \t]*页(?:(?:[ \t]*[/／][ \t]*|[ \t　]+)共[ \t]*\d+[ \t]*页'
    r'|[ \t]*[（(][ \t]*共[ \t]*\d+[ \t]*页[ \t]*[）)])'
    r'(?:\*\*|__|\})?[ \t]*$', re.MULTILINE,
)
_LEADING_SCORE = re.compile(
    r'[ \t\r\n]*[（(][ \t]*' + _POINTS + r'[ \t]*分[ \t]*[）)]'
    r'(?=[ \t\r\n]|已知|若|如图|设|在|求|证明|为|$)')
_NOTICE_HEADING = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*|__|\\textbf[ \t]*\{)?'
    r'(?:注意事项|考生须知|考生注意|答题须知)[ \t]*[:：]?(?:\*\*|__|\})?[ \t]*$', re.MULTILINE,
)
_QUESTION_SECTION = re.compile(
    r'^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*|__|\\textbf[ \t]*\{)?'
    + _ORDINAL + r'[ \t]*' + _SECTION_NAME, re.MULTILINE,
)
_PUBLISHER_LINE = re.compile(
    r'^[ \t]*(?:获取|领取)最新(?:模拟卷|试卷|试题)(?:及全解析)?(?:[,，]请|可)关注(?:公众号)?[：:][ \t]*'
    r'(?!.*(?:已知|条件|函数|满足|则|若|求|设|参数))[\u3400-\u9fffA-Za-z]{2,24}[ \t]*$', re.M,
)


def _page_footer_ranges(value: str) -> list[tuple[int, int]]:
    """Recognize whole footer lines, never an outer mathematical expression.

    A subject label, an optional *single separator*, and standard page counts
    form the contract. Only that separator may be in math delimiters. A real
    multiplication, an unknown subject or surrounding prose cannot match.
    """
    matches = list(_PAGE_FOOTER.finditer(value))
    if '关注' in value and matches:
        # Only an isolated subscription notice at a physical page boundary.
        # Text which happens to quote the same line in a problem is retained.
        ends = {item.end() for item in matches}
        for line in _PUBLISHER_LINE.finditer(value):
            if len(value[:line.start()].rstrip()) in ends or not value[:line.start()].strip():
                matches.append(line)
        matches.sort(key=lambda m: m.start())
    if not matches:
        return []
    spans, cursor = [], 0
    while cursor < len(value):
        span = _next_math_span(value, cursor)
        if span is None:
            break
        spans.append(span)
        cursor = span[1]
    # A quoted code/example block can legitimately contain a footer-looking
    # line as its subject matter. Its line is not physical page metadata.
    literal_ranges = []
    opened = None
    for token in re.finditer(r'^[ \t]{0,3}(`{3,}|~{3,})[^\n]*$', value, re.MULTILINE):
        fence = token.group(1)
        if opened is None:
            opened = (token.start(), fence[0], len(fence))
        elif fence[0] == opened[1] and len(fence) >= opened[2]:
            literal_ranges.append((opened[0], token.end()))
            opened = None
    if opened:
        literal_ranges.append((opened[0], len(value)))
    for token in re.finditer(r'\\begin\{(verbatim\*?|Verbatim|lstlisting|minted)\}', value):
        closing = re.search(r'\\end\{' + re.escape(token.group(1)) + r'\}', value[token.end():])
        literal_ranges.append((token.start(), token.end() + closing.end() if closing else len(value)))
    return [(match.start(), match.end()) for match in matches
            if not any(start < match.start() < end or start < match.end() < end for start, end in spans)
            and not any(start <= match.start() and match.end() <= end for start, end in literal_ranges)]


def _comparison_layout(value: str) -> str:
    """Mask proven paper metadata in a same-length comparison copy only."""
    for start, end in reversed(_page_footer_ranges(value)):
        value = value[:start] + ' ' * (end - start) + value[end:]
    stripped = value.lstrip()
    number = _NUMBER.match(stripped)
    if number:
        score = _LEADING_SCORE.match(value, len(value) - len(stripped) + number.end())
        if score:
            value = value[:score.start()] + ' ' * len(score.group()) + value[score.end():]
    return value


def _question_metadata_layout(value: str, question: dict[str, Any]) -> str:
    """Mask verified metadata only when it was actually moved out of the stem."""
    number = _NUMBER.match(value.lstrip())
    if number is None:
        return value
    cursor = len(value) - len(value.lstrip()) + number.end()
    output = str(question.get('content') or '').lstrip()
    output_number = _NUMBER.match(output)
    output_cursor = output_number.end() if output_number else 0
    type_labels = {'单选题': 'single_choice', '单项选择题': 'single_choice',
                   '多选题': 'multi_choice', '多项选择题': 'multi_choice',
                   '填空题': 'fill_in_blank', '解答题': 'detailed_answer'}
    for _ in range(2):
        label = re.match(r'[ \t]*[（(]([^\n（）()]{1,100})[）)][ \t]*', value[cursor:])
        if label is None:
            break
        title = label.group(1).strip()
        expected_type = type_labels.get(title)
        type_matches = expected_type is not None and question.get('question_type') == expected_type
        source_matches = (
            re.fullmatch(r'(?:19|20)\d{2}[ \t]*[·•・.．—\-][ \t]*[\u3400-\u9fffA-Za-z0-9 ·•・.．—\-]{2,90}', title)
            and re.search(r'(?:月考|期中|期末|联考|高考|中考|竞赛|模拟|测试)(?:数学)?(?:试题|试卷|卷)?$', title)
            and re.search(r'中学|附中|附校|[一二三四五六七八九十百\d]+中|高中|初中|小学|学校|高[一二三]|初[一二三]|高考|中考|全国(?:卷|联考)', title)
            and not re.search(r'已知|满足|至少|至多|共有|元素|人数|每[人班组]|求|若|则|且', title)
            and not re.search(r'[零一二三四五六七八九十百千万\d]+[ \t]*(?:维|元|次|个|人|分)', title)
            and re.sub(r'\s+', '', str(question.get('source') or '')) == re.sub(r'\s+', '', title)
        )
        if not type_matches and not source_matches:
            break
        end = cursor + label.end()
        retained = re.match(r'[ \t]*[（(]([^\n（）()]{1,100})[）)][ \t]*', output[output_cursor:])
        if retained is not None and re.sub(r'\s+', '', retained.group(1)) == re.sub(r'\s+', '', title):
            # Keep identical visible prefixes on both sides of strict text,
            # formula and image-position comparison. The metadata field being
            # populated does not imply that the model removed the prefix.
            cursor = end
            output_cursor += retained.end()
            continue
        value = value[:cursor] + ' ' * (end - cursor) + value[end:]
        cursor = end
    return value


def _administrative_numeric_view(body: str) -> str | None:
    """Project only delimited positive integer atoms for template validation.

    This primitive deliberately does not call _formulas or preamble helpers:
    those helpers use the resulting administrative ranges when reading locks.
    Expressions, variables, signs and partial math stay ordinary source data.
    """
    spans, cursor = [], 0
    while cursor < len(body):
        span = _next_math_span(body, cursor)
        if span is None:
            break
        start, end = span
        raw, number = body[start:end], None
        for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
            if raw.startswith(opening) and raw.endswith(closing):
                inner = raw[len(opening):-len(closing)].strip()
                if re.fullmatch(r'[1-9][0-9]*', inner):
                    number = inner
                break
        if number is None:
            return None
        spans.append((start, end, number))
        cursor = end
    for start, end, number in reversed(spans):
        body = body[:start] + number + body[end:]
    return body


def _plain_metadata_line(value: str) -> str:
    value = value.strip()
    value = re.sub(r"^#{1,6}[ \t]*", "", value)
    for _ in range(2):
        value = re.sub(r"\\(?:textbf|textrm|textit|underline)\{([^{}]*)\}", lambda m: m.group(1), value)
    if value.startswith("**") and value.endswith("**"):
        value = value[2:-2].strip()
    return value


def _is_section_administration(annotation: str) -> bool:
    """Consume only score/count/explicit response-format clauses completely.

    Unknown parenthetical prose is shared question data, not harmless metadata.
    This is a whitelist, so new synonyms for mathematical assumptions cannot
    become eligible merely because they miss a keyword blacklist.
    """
    # A zero score is legal specifically in a complete marking instruction.
    annotation = re.sub(r"(?<=得)\s*\$0\$\s*(?=分)", "0", annotation)
    view = _administrative_numeric_view(annotation)
    if view is None:
        return False
    compact = re.sub(r"[\s，,。；;、､．]", "", view)
    compact = re.sub(r"(?<!\d)\.|\.(?!\d)", "", compact)
    score = r"\d+(?:\.\d+)?"
    patterns = (
        r"(?:(?:本|该)(?:题|小题|大题|部分|节))?[共有]\d+小?题",
        r"每(?:小?题|空)" + score + r"分",
        r"(?:共计?|满分|总分)" + score + r"分",
        r"(?:第)?\d+题(?:第[一二三四五六七八九十1234567890]+空" + score + r"分)+",
        r"(?:(?:在?每小?题(?:给出|列出)的)(?:四个)?|四个)备?选项中(?:只有一(?:项|个)是?符合题目要求的?|"
        r"只有一个(?:选项)?是正确的|有多个选项是?符合题目要求的?|有多项是?符合题目要求的?|至少有一个是符合题目要求的)",
        r"每小题中有多个符合题意的正确选项",
        r"在每小题给出的四个选项中选出符合题目要求的一项",
        r"在每小题列出的四个选项中选出符合题目要求的一项",
        r"不选多选错选均不得分",
        r"(?:[：:]?其中)?第\d+小题" + score + r"分",
        r"\d+题" + score + r"分",
        r"全部选对(?:的)?得" + score + r"分",
        r"(?:不选)?有?选错(?:的)?得" + score + r"分",
        r"部分选对(?:的)?得部分分?",
        r"(?:选对一部分|部分选对)(?:的)?得" + score + r"分",
        r"(?:解答[题时]?(?:应|必须)|解答题|请)写出(?:必要的)?文字说明证明过程[或及]演算步骤",
        r"解答应写出文字说明演算步骤或证明过程",
        r"把答案填在(?:题|答题卡)中的横线上",
        r"请(?:将|把)(?:你认为)?(?:正确的)?(?:答案|选项)填涂?在答题[卷卡纸]的?相应的?位置上?",
    )
    cursor = 0
    while cursor < len(compact):
        matches = [re.match(pattern, compact[cursor:]) for pattern in patterns]
        ends = [match.end() for match in matches if match]
        if not ends:
            return False
        cursor += max(ends)
    return bool(compact)


def _section_declaration(line: str):
    # "答题" alone is not a section label. Only the explicit written-work
    # rubric can establish this abbreviated heading.
    if re.match(r"^[一二三四五六七八九十]+[、.．]答题[：:]", line) and "证明过程" in line:
        line = line.replace("答题", "解答题", 1)
    match = re.fullmatch(r"(?:" + _ORDINAL + r"[ \t]*)?"
        r"(" + _SECTION_NAME + r"|参考答案与解析|参考答案|答案与解析|试题解析|参考解析)"
        r"(.*)", line)
    if not match:
        return None
    tail = match.group(2).strip()
    if not tail or tail in {":", "："}:
        return match.group(1), ""
    if tail.startswith(("（", "(")):
        close = "）" if tail[0] == "（" else ")"
        if not tail.endswith(close):
            return None
        annotation = tail[1:-1]
    elif tail.startswith((":", "：")):
        annotation = tail[1:].strip()
    else:
        return None
    return (match.group(1), annotation) if _is_section_administration(annotation) else None


def _paper_metadata_ranges(source: str) -> list[tuple[int, int]]:
    ranges = _page_footer_ranges(source) + _preamble_instruction_ranges(source)
    # Page OCR often encloses score/count numerals in dollars. Keep every
    # genuine formula locked unless the *entire* section line is understood.
    if "分" in source:
        if "$" in source:
            for heading in _NUMBER.finditer(source):
                # A complete bracketed exam heading already consumed its
                # score. Do not lock that integer as a mathematical formula.
                if "$" in heading[0]:
                    ranges.append(heading.span())
                    continue
                score = _LEADING_SCORE.match(source, heading.end())
                if score and "$" in score[0]:
                    ranges.append(score.span())
        for heading in _QUESTION_SECTION.finditer(source):
            end = source.find("\n", heading.start())
            end = len(source) if end < 0 else end
            line = source[heading.start():end]
            if len(line) <= 600 and _section_declaration(_plain_metadata_line(line)):
                ranges.append((heading.start(), end))
    return ranges


def _is_exam_administration(body: str) -> bool:
    """Match complete administrative statements, not arbitrary preamble prose."""
    comparison = _administrative_numeric_view(body)
    if comparison is None:
        return False
    plain = re.sub(r'\s+', '', comparison).replace('．', '.').replace('､', '、')
    patterns = (
        # Paper composition, full score and time limit. Extra questions after
        # these clauses do not match the complete statement.
        r'(?:本试卷(?:(?:分试题卷(?:和|与)答题卷两部分|共\d+页)[。.,，]?)?)?'
        r'(?:满分|总分)\d+分[，,。.]?(?:考试时间|考试用时|用时)\d+分钟[。.!！]?',
        r'(?:请)?(?:用|使用)黑色(?:字迹的)?(?:钢笔(?:或签字笔)?|签字笔)'
        r'在(?:答题卡|答题纸)(?:上)?(?:指定的?|相应的?)(?:答题)?区域'
        r'(?:[（(]黑色边框[）)])?内(?:作答|答题)'
        r'(?:[，,]超出(?:答题)?区域的?(?:作答|答案)无效)?[。.!！]?',
        r'考试结束(?:后)?[，,]?(?:只需|只须|只|请|须|必须)?(?:上交|交回|交)答题[卡纸卷][。.!！]?',
        r'本(?:试题|试)?卷(?:共\d+页[，,。.]?)?满分\d+分[，,。.]?考试时间\d+分钟[。.;；]?',
        r'答题前[，,]请将自己的学校、姓名等填写在答题卡上[。.]?',
        r'回答选择题时[，,]选出每小题答案后[，,]用(?:2B)?铅笔把答题卡上对应题目的答案标号涂黑[。.]?',
        r'回答非选择题时[，,]将答案写在答题卡上[。.]?',
        r'答卷前[，,]考生务必将自己的姓名[、.]准考证号填写在答题卡上[。.]?',
        r'回答选择题时[，,]选出每小题答案后[，,]用铅笔把答题卡上对应题目的答案标号涂黑[。.]'
        r'如需改动[，,]用橡皮擦干净后[，,]再选涂其[它他]答案标号[。.]回答非选择题时[，,]将答案写在答题卡上[。.,，]写在本试卷上无效[。.]?',
        r'考试结束后[，,]将本试卷和答题卡一并交回[。.]?',
        r'本试卷分为第Ⅰ卷（选择题）和第Ⅱ卷（非选择题）两部分[，,]共\d+分[，,]考试时间\d+分钟[。.]?',
        r'答题前[，,]在答题[纸卷卡](?:指定区域|上)填写(?:班级|姓名|考场号?|试场号|座位号|准考证号|学号|[、及和]){2,18}'
        r'(?:[，,]?并填涂(?:相应数字|卡号)|[（(]填涂[）)])?[。.;；]?',
        r'所有答案必须写在答题[纸卷卡]上[，,]写在试题?卷上无效[。.;；]?',
        r'(?:本试题?卷分选择题和非选择题两部分[.，,]全?卷?共\d+页|本试卷分试题卷和答题卷)[，,]'
        r'满分\d+分[，,]考试时间\d+分钟[。.]?',
        r'考试范围[：:]必修第[一二三]册（第[一二三四五六七八九十]+章至第[一二三四五六七八九十]+章(?:第\d+节)?）[。.]?',
        r'(?:考生)?答题前[，,]请?务必将自己的姓名、(?:准考证号|考号、班级)用黑色字迹的签字笔或钢笔'
        r'(?:填写在答题[纸卷卡]上|分别填在试题卷和答题卷规定的位置上)[。.,，]?',
        r'答题时[，,]请按照答题卷上“注意事项”的要求[，,]在答题卷相应的位置上规范作答[，,]'
        r'在本试题卷上的作答一律无效[。.]?',
        r'考生作答时[，,]请将答案答在答题卡上[。.]选择题每小题选出答案后[，,]用2B铅笔把答题卡上对应题目的答案标号涂黑[；;]'
        r'非选择题请用直径0\.5毫米黑色墨水签字笔在答题卡上各题的答题区域内作答[，,]超出答题区域书写的答案无效[，,]在试题卷、草稿纸上作答无效[。.]?',
    )
    return any(re.fullmatch(pattern, plain) for pattern in patterns)


def _preamble_instruction_ranges(source: str) -> list[tuple[int, int]]:
    """Ignore explicit response instructions inside a bounded exam preamble.

    Both the standalone notice heading and the first real question-section
    heading are required. Strict templates may contain delimited positive
    integer metadata. All other formulas and unknown paragraphs remain source
    evidence. Returned coordinates always refer to the untouched source.
    """
    section = _QUESTION_SECTION.search(source)
    if section is None:
        return []
    notice = next((match for match in _NOTICE_HEADING.finditer(source, 0, section.start())), None)
    if notice is None or _NUMBER.search(source, 0, notice.start()):
        return []
    numbers = list(_NUMBER.finditer(source, notice.end(), section.start()))
    ignored = []
    for index, number in enumerate(numbers):
        end = numbers[index + 1].start() if index + 1 < len(numbers) else section.start()
        body = _plain_metadata_line(source[number.end():end])
        body = re.sub(r'\n+\s*(?:选择题部分|第[ⅠI]卷)$', '', body)
        if ((re.match(r'(?:非)?选择题的作答[ \t]*[:：]', body)
                and '答题卡' in body and _next_math_span(body, 0) is None) or _is_exam_administration(body)):
            ignored.append((number.start(), end))
    # Some Word producers change run styles between the ordinal and its
    # period. Compare the *whole* line after unwrapping those styles, retaining
    # exact offsets even for a heading like \textbf{1}\textbf{．...}.
    for line in re.finditer(r'(?m)^[^\n]{1,640}$', source[notice.end():section.start()]):
        body = _plain_metadata_line(line.group())
        match = _NUMBER.match(body)
        left, right = notice.end() + line.start(), notice.end() + line.end()
        if (match and not any(a <= left and right <= b for a, b in ignored)
                and _is_exam_administration(body[match.end():])):
            ignored.append((left, right))
    return sorted(ignored)


def _preamble_instruction_starts(source: str) -> set[int]:
    return {start for start, _ in _preamble_instruction_ranges(source)}


def _formulas(value: str, by_id: dict[str, ContentLock] | None = None,
              *, shell_ids: set[str] | None = None, tex_comments: bool = True,
              literal_ranges=()) -> list[_Formula]:
    """Read model references before math so a tagged formula is one occurrence."""
    references = list(_REFERENCE.finditer(value)) if by_id is not None else []
    references = [ref for ref in references if not any(left <= ref.start() < right for left, right in literal_ranges)]
    by_id = by_id or {}
    shells = _reference_shell_spans(value, references, tex_comments=tex_comments) if shell_ids else {}
    result: list[_Formula] = []
    cursor = 0
    metadata_ranges = _paper_metadata_ranges(value)
    scan_value = _literal_math_scan_source(value, literal_ranges)
    for reference in [*references, None]:
        raw = reference.group() if reference else ''
        id_match = re.search(r'MBM_[A-Za-z0-9_-]+', raw)
        lock_id = id_match.group() if id_match else '__unknown_reference__'
        reference_span = (shells.get(reference.span(), reference.span())
                          if reference is not None and shell_ids and lock_id in shell_ids else
                          reference.span() if reference is not None else (len(value), len(value)))
        limit = reference_span[0]
        while cursor < limit:
            span = _next_math_span(scan_value[:limit], cursor)
            if span is None:
                break
            start, end = span
            literal_end = max((right for left, right in literal_ranges if left < end and start < right), default=None)
            if literal_end is not None:
                cursor = literal_end
                continue
            if (not _is_choice_answer_blank(value, start, end)
                    and not any(left <= start and end <= right for left, right in metadata_ranges)):
                result.append(_Formula(start, end, value[start:end]))
            cursor = end
        if reference is None:
            break
        lock = by_id.get(lock_id)
        inner = re.search(r'>(.*?)</', raw, re.DOTALL)
        result.append(_Formula(
            reference_span[0], reference_span[1],
            lock.original if lock else '〔无法识别的公式来源，请对照原文〕',
            lock_id, bool(lock and inner and inner.group(1) != lock.original),
        ))
        cursor = reference_span[1]
    return result


_MATH_RELATION_SPELLINGS = {
    r'\le': r'\leq', '≤': r'\leq',
    r'\ge': r'\geq', '≥': r'\geq',
    r'\ne': r'\neq', '≠': r'\neq',
    r'\lt': '<', r'\gt': '>',
}
_MATH_LITERAL_COMMANDS = {
    r'\verb', r'\Verb', r'\lstinline', r'\mintinline', r'\detokenize',
    r'\url', r'\nolinkurl', r'\path', r'\href',
}
_EMPTY_UNDERLINE = re.compile(
    r"(?<!\\)\\underline[ \t]*\{[ \t]*\\hspace\*?[ \t]*\{[ \t]*"
    r"\d+(?:\.\d+)?(?:cm|mm|em|ex|pt)[ \t]*\}[ \t]*\}"
)


def _math_key(value: str) -> tuple[str, ...]:
    """Compare literal math spellings, preserving expressions and script extent."""
    value = value.strip()
    for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
        if value.startswith(opening) and value.endswith(closing):
            value = value[len(opening):-len(closing)]
            break
    # Tokenize control words before removing spaces: ``\sin x`` must never
    # compare equal to the different command ``\sinx``. Text macro arguments
    # retain their spaces and nested braces verbatim.
    tokens: list[str] = []
    cursor = 0
    token_pattern = re.compile(r'\\[A-Za-z]+|\\.|[^\s]', re.DOTALL)
    # These commands expose token spellings as literal text/paths, and their
    # argument/delimiter syntax varies. Keep the entire formula opaque rather
    # than treating braces, aliases or spaces inside them as math formatting.
    # Do not attempt to parse or infer arbitrary custom TeX macro expansion.
    if any(match.group() in _MATH_LITERAL_COMMANDS for match in token_pattern.finditer(value)):
        return ('literal-math-source', value)
    while cursor < len(value):
        match = token_pattern.search(value, cursor)
        if not match:
            break
        token = match.group()
        cursor = match.end()
        if re.fullmatch(r'\\(?:text[A-Za-z]*|mbox|hbox|operatorname)', token):
            opening = cursor
            while opening < len(value) and value[opening].isspace():
                opening += 1
            if opening < len(value) and value[opening] == '{':
                end, depth = opening + 1, 1
                while end < len(value) and depth:
                    if not _is_escaped(value, end):
                        depth += (value[end] == '{') - (value[end] == '}')
                    end += 1
                if depth == 0:
                    token += value[opening:end]
                    cursor = end
        tokens.append(r'\frac' if token == r'\dfrac' else _MATH_RELATION_SPELLINGS.get(token, token))
    # TeX permits one ASCII letter/digit script without braces. Only remove
    # this optional wrapper, never general groups or multi-token script scopes:
    # x^{2} == x^2, whereas x^{12} != x^12 and x_{a+b} != x_a+b.
    # Text/operator macro arguments above stay opaque. Visible \{...\}, font
    # and vector macros, slanted relations and unknown commands stay distinct.
    key: list[str] = []
    cursor = 0
    while cursor < len(tokens):
        if (tokens[cursor] in ('^', '_') and cursor + 3 < len(tokens)
                and tokens[cursor + 1] == '{' and tokens[cursor + 3] == '}'
                and re.fullmatch(r'[A-Za-z0-9]', tokens[cursor + 2])):
            key.extend((tokens[cursor], tokens[cursor + 2]))
            cursor += 4
        else:
            key.append(tokens[cursor])
            cursor += 1
    return tuple(key)


def _plain_key(value: str) -> str:
    """Discard layout while retaining words, numbers, and option positions."""
    # Compare canonical answer-slot decoration in this copy only. Source
    # evidence and genuine geometric triangle markers remain unchanged.
    from mathbank.fillin_placeholders import normalize_fillin_placeholder_clusters
    value = normalize_fillin_placeholder_clusters(value)
    if r'\hspace' in value:
        # Empty underlines have no textual operand. Never strip \underline{x}
        # or an underline which embeds a nonempty expression beside spacing.
        literals = _reference_literal_ranges(value, tex_comments=False)
        value = _EMPTY_UNDERLINE.sub(lambda m: m[0] if any(
            a <= m.start() < b for a, b in literals) else r'\fillin', value)
    # Older valid JSON responses sometimes encoded the layout macro \fillin
    # with a single backslash, decoding \f into U+000C. Compare that exact
    # broken blank marker as the same macro; never alter the source evidence
    # or repair unrelated controls, words, or mathematical commands here.
    value = re.sub(r'\x0cillin(?![A-Za-z])', lambda _: r'\fillin', value)
    value = _comparison_layout(value)
    value = _strip_choice_answer_blanks(value.replace('[EXTRACTED_ORIGINAL]', '')).strip()
    number_match = _NUMBER.match(value)
    if number_match:
        value = value[number_match.end():]
    value = strip_source_answer_label(value)
    value = re.sub(r'^\s*\\(?:item|question|qitem)\b(?:\[[^\]]*\])?', '', value)
    value = re.sub(r'!\[[^\]]*\]\([^\n)]*\)', '', value)
    value = re.sub(r'\\includegraphics(?:\[[^\]]*\])?\{[^{}]*\}', '', value)
    value = re.sub(r'\\(?:begin|end)\{(?:choices|enumerate|questions|question|solution|answer)\}(?:\[[^\]]*\])?', '', value)
    value = re.sub(r'(?<![A-Za-z])([A-H])[.．、:：]', lambda m: 'OPTION' + m.group(1), value)
    item_index = 0
    def option(_match: re.Match[str]) -> str:
        nonlocal item_index
        item_index += 1
        return 'OPTION' + chr(64 + item_index)
    value = re.sub(r'\\item(?:\[[^\]]*\])?', option, value)
    value = re.sub(r'\\(?:textbf|textit|textrm|emph|noindent|question|qitem|paren|fillin)\b', '', value)
    value = re.sub(_ANSWER_LABEL + r'|^(?:参考答案|答案|解答|解)[：:]', '', value)
    # Bare numeric data is common in Word paragraphs, not just in math spans.
    # Preserve decimal points and visible operators; changing 20% to 20, or
    # 1.5 to 15, must never be certified as a harmless layout change.
    value = value.translate(str.maketrans({'（': '(', '）': ')', '％': '%', '＋': '+', '－': '-', '＝': '='}))
    value = re.sub(r'\(\s*\)', '', value)
    value = re.sub(r'(?<=\d)[.．](?=\d)', 'MATHBANKDECIMALPOINT', value)
    return re.sub(r'[^\w+\-=<>%‰‱°×÷±∓√∞∈∉∪∩⊂⊆⊃⊇≤≥≠≈∥⊥∠△^/():\[\]]+|_', '', value, flags=re.UNICODE)


def _skeleton(value: str, formulas: list[_Formula] | tuple[_Formula, ...]) -> str:
    parts: list[str] = []
    cursor = 0
    for formula in formulas:
        parts.append(value[cursor:formula.start])
        # A word placeholder survives normalization and preserves each slot.
        parts.append('MATHBANKFORMULASLOT')
        cursor = formula.end
    parts.append(value[cursor:])
    return _plain_key(''.join(parts)).replace('MATHBANKFORMULASLOT', '⟦FORMULA⟧')


_NUMERIC_LITERAL = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:\\%|%)?')


def _numeric_literal(formula: str) -> str | None:
    value = formula.strip()
    for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
        if value.startswith(opening) and value.endswith(closing):
            value = value[len(opening):-len(closing)].strip()
            return value.replace(r'\%', '%') if _NUMERIC_LITERAL.fullmatch(value) else None
    return None


def _numeric_comparison(value: str, formulas: list[_Formula] | tuple[_Formula, ...]) -> _NumericComparison | None:
    """Compare number atoms in prose/math without discarding locks or positions.

    Decimal points, signs, percentages, numeric boundaries and prose positions
    survive. Non-numeric expressions remain ordinary protected formula slots.
    This comparison copy is never returned as user content.
    """
    value = _comparison_layout(value)
    if 'mathbanknumericstart' in value:
        return None
    prefix = _NUMBER.match(value.lstrip())
    if prefix and not value.lstrip()[prefix.end():].strip():
        prefix = None  # A standalone answer "28." is not a question heading.
    cursor = len(value) - len(value.lstrip()) + prefix.end() if prefix else 0
    # This fallback only changes numeric delimiters. The ordinary prose key
    # intentionally discards presentation punctuation; it must not discard an
    # unparsed operator, combining mark or subscript next to a numeric atom.
    # Keep such expressions on the strict comparison path instead.
    prose = []
    prose_cursor = cursor
    for formula in formulas:
        if formula.start < cursor:
            return None
        prose.append(value[prose_cursor:formula.start])
        prose_cursor = formula.end
    prose.append(value[prose_cursor:])
    prose_text = re.sub(
        r'!\[[^\]]*\]\([^\n)]*\)|\\includegraphics(?:\[[^\]]*\])?\{[^{}]*\}',
        '', ''.join(prose),
    )
    if any(char in "_$^*'`·•′″‴⁗" or (ord(char) > 127 and (unicodedata.category(char)[0] in 'SM'
                                                        or unicodedata.category(char) == 'Pd'))
           for char in prose_text):
        return None
    chunks: list[str] = []
    segments: list[tuple[int, int, int, int, _Formula | None]] = []
    other_formulas: list[_Formula] = []
    length = 0

    def append(text: str, start: int, end: int, formula: _Formula | None = None) -> None:
        nonlocal length
        chunks.append(text)
        segments.append((length, length + len(text), start, end, formula))
        length += len(text)

    for formula in formulas:
        if formula.start < cursor:
            return None
        append(value[cursor:formula.start], cursor, formula.start)
        number = _numeric_literal(formula.formula)
        if number is None:
            append('MATHBANKFORMULASLOT', formula.start, formula.end, formula)
            other_formulas.append(formula)
        else:
            append(number, formula.start, formula.end, formula)
        cursor = formula.end
    append(value[cursor:], cursor, len(value))
    flat = ''.join(chunks)
    replacements = []
    atoms: dict[str, _NumericAtom] = {}
    for index, match in enumerate(_NUMERIC_LITERAL.finditer(flat)):
        intersecting = [segment for segment in segments
                        if segment[4] is not None and segment[0] < match.end() and match.start() < segment[1]]
        if len(intersecting) > 1:
            return None  # $2$$8$ must not certify the single original atom 28.
        formula = None
        if intersecting:
            left, right, original_start, original_end, formula = intersecting[0]
            if not (match.start() <= left <= right <= match.end()):
                return None
            if flat[match.start():left] not in ('', '+', '-') or flat[right:match.end()] not in ('', '%', r'\%'):
                return None  # Do not certify partial wrapping such as $2$8.
            start = original_start - (left - match.start())
            end = original_end + (match.end() - right)
        else:
            segment = next((segment for segment in segments if segment[4] is None
                            and segment[0] <= match.start() and match.end() <= segment[1]), None)
            if segment is None:
                return None
            start = segment[2] + match.start() - segment[0]
            end = start + len(match.group())
        # Letter-only IDs keep the number tokenizer from reading its own tokens.
        suffix, ordinal = '', index
        while True:
            suffix = chr(65 + ordinal % 26) + suffix
            ordinal = ordinal // 26 - 1
            if ordinal < 0:
                break
        marker = 'mathbanknumericstart' + suffix + 'mathbanknumericend'
        atoms[marker] = _NumericAtom(start, end, match.group().replace(r'\%', '%'), formula)
        replacements.append((match.start(), match.end(), marker))
    for start, end, marker in reversed(replacements):
        flat = flat[:start] + marker + flat[end:]
    signature = _plain_key(flat).replace('MATHBANKFORMULASLOT', '⟦FORMULA⟧')
    visible_atoms = []

    def restore_atom(match):
        atom = atoms[match.group()]
        visible_atoms.append(atom)
        return '⟦NUMBER:' + atom.literal + '⟧'

    signature = re.sub(r'mathbanknumericstart[A-Z]+mathbanknumericend', restore_atom, signature)
    if sum(atom.formula is not None for atom in visible_atoms) != len(formulas) - len(other_formulas):
        return None  # A layout-removal rule must not hide a numeric source lock.
    return _NumericComparison(signature, tuple(visible_atoms), tuple(other_formulas))


def _image_positions(value: str, formulas: list[_Formula] | tuple[_Formula, ...], *, numeric: bool = False) -> list[tuple[str, str]]:
    """Compare each image's path and its local prose/formula/option position."""
    image_pattern = re.compile(
        r'!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:[ \t]+[^)]*)?\s*\)'
        r'|\\includegraphics(?:\[[^\]]*\])?\{([^{}]+)\}',
    )
    result = []
    for match in image_pattern.finditer(value):
        prefix = value[:match.start()]
        prefix_formulas = [formula for formula in formulas if formula.end <= match.start()]
        comparison = _numeric_comparison(prefix, prefix_formulas) if numeric else None
        position = comparison.signature if comparison else _skeleton(prefix, prefix_formulas)
        result.append((next(group for group in match.groups() if group is not None), position))
    return result


_BARE_MATH_ALIASES = {
    'le': '≤', 'leq': '≤', 'leqslant': '≤', 'ge': '≥', 'geq': '≥', 'geqslant': '≥', 'lt': '<', 'gt': '>',
    'ne': '≠', 'neq': '≠', 'in': '∈', 'notin': '∉', 'cap': '∩', 'cup': '∪',
    'subseteq': '⊆', 'supseteq': '⊇', 'subset': '⊂', 'supset': '⊃',
    'forall': '∀', 'exists': '∃', 'infty': '∞', 'emptyset': '∅', 'varnothing': '∅',
    'times': '×', 'div': '÷', 'pm': '±', 'mp': '∓', 'mid': '|',
}
_BARE_SCRIPTS = dict(zip('⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉ᵢ',
                        ['^' + str(n) for n in range(10)] + ['_' + str(n) for n in range(10)] + ['_i']))
_IMAGE_REFERENCE = re.compile(
    r'!\[[^\]]*\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:[ \t]+[^)]*)?\s*\)'
    r'|\\includegraphics(?:\[[^\]]*\])?\{([^{}]+)\}',
)


def _bare_math_spelling(value: str) -> str:
    """Only literal Unicode/TeX spellings, never algebra or inferred typography."""
    value = value.translate(str.maketrans({'，': ',', '；': ';', '：': ':', '．': '.',
                                         '（': '(', '）': ')', '∣': '|',
                                         '＋': '+', '－': '-', '＝': '=', '％': '%'}))
    value = ''.join(_BARE_SCRIPTS.get(char, char) for char in value)
    value = re.sub(r'\\([A-Za-z]+)', lambda m: _BARE_MATH_ALIASES.get(m.group(1), m.group()), value)
    value = value.replace(r'\{', '{').replace(r'\}', '}').replace(r'\%', '%')
    # Braces around one script atom do not change that script's extent.
    return re.sub(r'([_^])\{([A-Za-z0-9])\}', r'\1\2', value)


def _real_domain_context(value: str) -> bool:
    """Every R in this question must already denote a written number domain."""
    if re.search(r'向量|矩阵', value):
        return False
    occurrences = list(re.finditer(r'(?<![A-Za-z])R(?![A-Za-z])', value))
    def has_suffix(end: int) -> bool:
        following = value[end:].lstrip()[:1]
        return bool(following) and (
            following in '_^0123456789([（{\'′″‴⁗'
            or unicodedata.category(following).startswith('M')
            or unicodedata.decomposition(following).startswith(('<sub>', '<super>'))
        )
    return bool(occurrences) and all(
        re.search(r'(?:[∈∉]|\\(?:in|notin)\b|(?:定义域|值域)(?:为|是))\s*$', value[:match.start()])
        and not has_suffix(match.end())
        for match in occurrences
    )


def _unwrapped_simple_math(value: str, *, real_domain: bool = False, prefix: str = '') -> str | None:
    for opening, closing in (('$$', '$$'), ('$', '$'), (r'\(', r'\)'), (r'\[', r'\]')):
        if value.startswith(opening) and value.endswith(closing):
            inner = value[len(opening):-len(closing)]
            if real_domain:
                inner = re.sub(r'(\\(?:in|notin)\b\s*|[∈∉]\s*)\\mathbf\s*\{R\}', r'\1 R', inner)
                if re.fullmatch(r'\s*\\mathbf\s*\{R\}\s*', inner) and re.search(r'(?:定义域|值域)(?:为|是)\s*$', prefix):
                    inner = 'R'
            inner = re.sub(r'([_^])\{([A-Za-z0-9])\}', r'\1\2', inner)
            # Raw TeX groups are invisible. Only escaped braces can prove the
            # visible set braces of Word prose (apart from one-atom scripts).
            if re.search(r'(?<!\\)[{}]', inner):
                return None
            inner = _bare_math_spelling(inner)
            inner = re.sub(r'\\(?:fillin|paren)\b', '', inner)
            if re.search(r'[_^](?![A-Za-z0-9])', inner):
                return None
            # Unknown macros, text, font changes, and environments need review.
            if inner.strip() and re.fullmatch(r'[A-Za-z0-9\s,.;:+\-*/=<>!|{}()\[\]_^%≤≥≠∈∉∩∪⊆⊇⊂⊃∀∃∞∅×÷±∓°]+', inner):
                return inner
            return None
    return None


def _delimited_plain_key(value: str) -> str | None:
    """Protect numeric boundaries and every extra math symbol from prose cleanup."""
    value = _strip_choice_answer_blanks(value)
    if 'mathbankdelimited' in value or '$' in value:
        return None
    value = _comparison_layout(value)
    prefix = _NUMBER.match(value)
    if prefix:
        value = value[prefix.end():]
    value = _IMAGE_REFERENCE.sub('', value)
    value = _bare_math_spelling(value)
    value = re.sub(r'(?<![A-Za-z])([A-H])[.．、:：]', lambda m: 'OPTION' + m.group(1), value)
    # Leave known document layout to the established prose normalizer. Unknown
    # naked commands must not turn into ordinary words after slash removal.
    commands = re.findall(r'\\([A-Za-z]+)', value)
    if any(command not in {'begin', 'end', 'item', 'fillin', 'paren', 'noindent'} for command in commands):
        return None
    atoms: dict[str, str] = {}
    def protect(match: re.Match[str]) -> str:
        # Alphabetic IDs cannot be confused with the document's number atoms.
        index, suffix = len(atoms), ''
        while True:
            suffix = chr(65 + index % 26) + suffix
            index = index // 26 - 1
            if index < 0:
                break
        marker = 'mathbankdelimited' + suffix + 'end'
        atoms[marker] = match.group().strip()
        return marker
    def protect_math_atom(match: re.Match[str]) -> str:
        token = match.group().strip()
        # Unicode spaces are matched by the non-ASCII branch. Keep them as
        # separators; indexing an empty stripped token used to abort the task.
        if not token:
            return match.group()
        char = token[0]
        if (char.isdigit() or char in '{},;!、_|^*\'"`.．·•′″‴⁗'
                or unicodedata.category(char)[0] in 'SMN'
                or unicodedata.category(char) == 'Pd'):
            return protect(match)
        return match.group()
    # Structural environment braces are layout; mathematical braces are not.
    value = re.sub(r'\\(?:begin|end)\{(?:choices|enumerate|questions|question|solution|answer)\}', '', value)
    value = re.sub(r'[0-9]+(?:[.．][0-9]+)?|[.．][0-9]+|(?<=[A-Za-z0-9])[ \t]*[.．][ \t]*(?=[A-Za-z0-9])|[{},;!、_|^*\'"`·•′″‴⁗]|[^\x00-\x7f\u3400-\u9fff]',
                   protect_math_atom, value)
    key = _plain_key(value)
    markers = re.compile(r'mathbankdelimited[A-Z]+end')
    return markers.sub(lambda m: '⟦' + atoms[m.group()] + '⟧', key)


def _delimited_prose_layout(value: str, formulas, chosen: dict[int, int]) -> str:
    """Mask only prose commas at two explicit paragraph/formula boundaries."""
    def outside_groups(position: int) -> bool:
        depth = 0
        cursor = 0
        for formula in [*formulas, None]:
            limit = min(position, formula.start) if formula is not None else position
            for char in value[cursor:limit]:
                if char in '([{（［':
                    depth += 1
                elif char in ')]}）］':
                    depth -= 1
                    if depth < 0:
                        return False
            if formula is None or formula.end >= position:
                break
            cursor = formula.end
        return depth == 0
    masks = []
    start = 0
    previous = None
    for formula_index, following in enumerate([*formulas, None]):
        end = following.start if following is not None else len(value)
        prose = value[start:end]
        if following is not None and formula_index in chosen:
            # “满足，$...$” and “满足 $...$”; not a,b, a Chinese math
            # argument, or a separator inside any existing/new formula.
            comma = re.search(r'满足[ \t]*([,，])[ \t]*$', prose)
            if comma and outside_groups(start + comma.start(1)):
                masks.append(start + comma.start(1))
        for comma in re.finditer(r'[,，](?=[ \t]*\n[ \t]*\n\s*(?:则|所以|因此|当|若|由|故|综上))', prose):
            prefix = value[:start + comma.start()].rstrip()
            closing = prefix.endswith((')', ']', '）', '］'))
            if previous is not None and len(prefix) == previous.end:
                inner = _unwrapped_simple_math(previous.formula)
                closing = inner is not None and inner.rstrip().endswith((')', ']'))
            if closing and outside_groups(start + comma.start()):
                masks.append(start + comma.start())
        if following is not None:
            start = following.end
            previous = following
    for index in reversed(masks):
        value = value[:index] + ' ' + value[index + 1:]
    return value


def _delimited_equivalence(source: str, expected: tuple[_Formula, ...], value: str,
                           actual: list[_Formula], *, locate_only: bool = False,
                           context: str | None = None, allow_layout_only: bool = False) -> list[tuple[_Formula, _Formula]] | None:
    """Allow extra delimiters around bare math only with a unique local alignment.

    Existing source formulas stay atomic and keep strict math keys/IDs. The
    additional model formulas may only re-encode the exact visible bare text.
    This comparison never edits source text, source offsets, or extra formulas.
    """
    if len(source) > 50000 or len(value) > 50000 or len(actual) > 500 or len(expected) > 500:
        return None
    # This path only addresses additional delimiters. It must not use formula
    # values to disambiguate existing identical-prose source questions.
    if (len(actual) < len(expected) or len(actual) == len(expected) and not allow_layout_only
            or 'MATHBANKLOCKSLOT' in source or 'MATHBANKLOCKSLOT' in value):
        return None
    keys = [_math_key(formula.formula) for formula in actual]
    real_domain = _real_domain_context(source if context is None else context)
    def projection(text: str, formulas, chosen: dict[int, int]) -> str | None:
        text = _delimited_prose_layout(text, formulas, chosen)
        chunks, cursor = [], 0
        for index, formula in enumerate(formulas):
            chunks.append(text[cursor:formula.start])
            if index in chosen:
                chunks.append('MATHBANKLOCKSLOT' + chr(65 + chosen[index] // 26) + chr(65 + chosen[index] % 26))
            else:
                plain = _unwrapped_simple_math(formula.formula, real_domain=real_domain,
                                               prefix=text[:formula.start])
                if plain is None or formula.lock_id:
                    return None
                if text[:formula.start].rstrip().endswith(('^', '_')) or text[formula.end:].lstrip().startswith(('^', '_')):
                    return None
                # Keep number atoms on either side of a delimiter separate:
                # neither $2$8 nor $2$$8$ proves the original literal 28.
                chunks.append(' ' + plain + ' ')
            cursor = formula.end
        chunks.append(text[cursor:])
        return _delimited_plain_key(''.join(chunks))
    expected_key = projection(source, expected, {index: index for index in range(len(expected))})
    if expected_key is None:
        return None
    paths: list[list[int]] = [[]]
    projection_budget = 10_000_000
    for slot, formula in enumerate(expected):
        # Repeated Word formulas are common. Bound *locally compatible* paths,
        # not all combinations of equal formulas: even seven occurrences of x
        # otherwise exhaust the path limit after one bare x gains delimiters.
        # The prefix ends after a protected slot so it retains its full prose,
        # option and numeric context. Locating still does not use formula values.
        expected_prefix = projection(source[:formula.end], expected[:slot + 1],
                                     {index: index for index in range(slot + 1)})
        if expected_prefix is None:
            return None
        next_paths = []
        key = _math_key(formula.formula)
        for path in paths:
            stop = len(actual) - (len(expected) - slot) + 1
            for index in range(path[-1] + 1 if path else 0, stop):
                if not locate_only and keys[index] != key:
                    continue
                selection = [*path, index]
                projection_budget -= actual[index].end
                if projection_budget < 0:
                    return None
                actual_prefix = projection(value[:actual[index].end], actual[:index + 1],
                                           {chosen: position for position, chosen in enumerate(selection)})
                if actual_prefix == expected_prefix:
                    next_paths.append(selection)
                    if len(next_paths) > 32:
                        return None
        paths = next_paths
        if not paths:
            return None
    matches = []
    for path in paths:
        chosen = {index: slot for slot, index in enumerate(path)}
        if projection(value, actual, chosen) != expected_key:
            continue
        source_images, actual_images = [], []
        for text, formulas, selection, target in ((source, expected, {i: i for i in range(len(expected))}, source_images),
                                                 (value, actual, chosen, actual_images)):
            for image in _IMAGE_REFERENCE.finditer(text):
                before = [f for f in formulas if f.end <= image.start()]
                target.append((next(group for group in image.groups() if group is not None),
                               projection(text[:image.start()], before, {i: slot for i, slot in selection.items() if i < len(before)})))
        if source_images == actual_images:
            matches.append([(formula, actual[index]) for formula, index in zip(expected, path)])
        if len(matches) > 1:
            return None
    return matches[0] if len(matches) == 1 else None


def _answer_table_comparison_layout(source: str) -> str:
    """Mask only a complete one-cell table whose sole payload starts an answer.

    Some Word exports put just the explanation in a one-cell border. Keep all
    payload bytes/offsets; multiple columns/rows, merged or nested tables and
    tables containing a stem never qualify for this comparison-only mask.
    """
    table = re.compile(r'\\begin\{tabular\}\{\|?[clr]\|?\}([\s\S]*?)\\end\{tabular\}')
    protected = [(formula.start, formula.end) for formula in _formulas(source)]
    protected.extend((match.start(), match.end()) for match in re.finditer(r'```[\s\S]*?```', source))
    table_events = list(re.finditer(r'\\(begin|end)\{(tabular\*?|tabularx|longtable|tblr|longtblr|talltblr)\}', source))
    masks = []
    for match in table.finditer(source):
        if any(left <= match.start() < right for left, right in protected):
            continue
        ancestors = []
        malformed = False
        for event in table_events:
            if event.start() >= match.start():
                break
            action, name = event.groups()
            if action == 'begin':
                ancestors.append(name)
            elif not ancestors or ancestors.pop() != name:
                malformed = True
        if ancestors or malformed:
            continue
        start, end = match.start(1), match.end(1)
        while start < end and source[start].isspace():
            start += 1
        if source.startswith(r'\hline', start):
            start += len(r'\hline')
        while start < end and source[start].isspace():
            start += 1
        while end > start and source[end - 1].isspace():
            end -= 1
        if source[:end].endswith(r'\hline'):
            end -= len(r'\hline')
        while end > start and source[end - 1].isspace():
            end -= 1
        if source[:end].endswith('\\\\'):
            end -= 2
        while end > start and source[end - 1].isspace():
            end -= 1
        body = source[start:end]
        if not re.match(r'(?:' + _ANSWER_LABEL + r'|(?:参考答案|答案|解答|解)[：:])', body):
            continue
        if re.search(r'&|\\\\|\\(?:hline|multicolumn|multirow|begin|end)\b', body):
            continue
        if _NUMBER.search(body):
            continue
        masks.extend(((match.start(), start), (end, match.end())))
    for start, end in reversed(sorted(masks)):
        source = source[:start] + ' ' * (end - start) + source[end:]
    return source


def _comparable_answer(value: str, source: str) -> str:
    """Ignore a redundant plain summary only when the source explicitly says it.

    PDF splitters commonly prepend ``C`` or ``19`` to otherwise verbatim source
    explanations. This is not a license to derive an answer, ignore a conflicting
    result, or drop the explanation. Spaces preserve every formula/image offset.
    """
    token = r'(?:[A-H]{1,8}|[+-]?\d+(?:\.\d+)?)'
    header = re.match(r'^\s*(?:\[EXTRACTED_ORIGINAL\]\s*)?(' + token + r')[ \t]*\n(?:[ \t]*\n)?', value)
    if not header or not value[header.end():].strip():
        return value
    source_value = source.lstrip()
    source_number = _NUMBER.match(source_value)
    if source_number:
        source_value = source_value[source_number.end():]
    source_value = strip_source_answer_label(source_value).lstrip()
    first_line = source_value.splitlines()[0].strip() if source_value else ''
    # The source's own summary is part of the evidence, including when its
    # value differs. Never discard a candidate summary and accidentally hide
    # that difference. Only explicit, complete presentation wrappers qualify.
    source_summary = re.fullmatch(token, first_line) or re.fullmatch(
        r'\\(?:textbf|textit|textrm)\{[ \t]*' + token + r'[ \t]*\}'
        r'|\*\*' + token + r'\*\*|__' + token + r'__', first_line,
    )
    if source_summary:
        return value
    explicit = re.compile(
        r'(?:故[ \t]*选|(?:故[ \t]*)?答案[ \t]*(?:为|是))[ \t]*[:：]?[ \t]*'
        r'(?:\$[ \t]*(' + token + r')[ \t]*\$|(' + token + r')(?=[ \t]*[。．.,，\n]|[ \t]*$))'
    )
    layout = _comparison_layout(source)
    literal = markdown_literal_ranges(layout)
    literal_mask = _mask_literals(layout, tex_comments=False)
    formulas = _formulas(layout, literal_ranges=literal)
    results = {
        match.group(1) or match.group(2) for match in explicit.finditer(layout)
        if literal_mask[match.start():match.end()] == layout[match.start():match.end()]
        and not any(left < match.end() and match.start() < right for left, right in literal)
        and not any(formula.start <= match.start() < formula.end for formula in formulas)
    }
    if results == {header.group(1)}:
        return ' ' * header.end() + value[header.end():]
    return value


def _source_parts(source: str, locks: list[ContentLock], *, excluded_literal_ranges=()) -> list[_SourcePart]:
    source_formulas = _formulas(source, literal_ranges=excluded_literal_ranges)
    # The caller supplies the same source it locked. Do not guess if it differs.
    source_formulas = [
        _Formula(span.start, span.end, span.formula,
                 locks[index].lock_id if index < len(locks) and locks[index].original == span.formula else None)
        for index, span in enumerate(source_formulas)
    ]
    ignored_instructions = _preamble_instruction_starts(source)
    literal_ranges = [(match.start(), match.end()) for match in re.finditer(
        r'\\begin\{(?:verbatim\*?|Verbatim|lstlisting|minted)\}[\s\S]*?\\end\{(?:verbatim\*?|Verbatim|lstlisting|minted)\}'
        r'|<!--[\s\S]*?-->', source)]
    literal_ranges.extend(excluded_literal_ranges)
    fence_start = None
    for fence in re.finditer(r'^[ \t]{0,3}(`{3,}|~{3,})[^\n]*$', source, re.MULTILINE):
        marker = fence.group(1)
        if fence_start is None:
            fence_start = fence.start(), marker[0], len(marker)
        elif marker[0] == fence_start[1] and len(marker) >= fence_start[2]:
            literal_ranges.append((fence_start[0], fence.end()))
            fence_start = None
    if fence_start is not None:
        literal_ranges.append((fence_start[0], len(source)))
    answer_excluded_ranges = [
        *literal_ranges, *markdown_literal_ranges(source),
        *[(formula.start, formula.end) for formula in source_formulas],
    ]
    answer_table_ranges = _source_answer_table_ranges(source)
    answer_literal_mask = _mask_literals(source, tex_comments=False)
    events: list[tuple[int, int | None, str]] = [
        (match.start(), int(match.group(1) or match.group(2)), 'content')
        for match in _NUMBER.finditer(source) if match.start() not in ignored_instructions
    ]
    # TeX questions are only top-level items; choices and nested lists are not questions.
    environment_stack: list[str] = []
    list_depth = 0
    for match in re.finditer(r'\\(begin|end)\{([^{}]+)\}|\\(question|qitem|item)\b', source):
        action, environment, command = match.groups()
        if action == 'begin':
            if environment in ('question', 'problem'):
                events.append((match.start(), None, 'content'))
            environment_stack.append(environment)
        elif action == 'end':
            if environment_stack and environment_stack[-1] == environment:
                environment_stack.pop()
        elif command in ('question', 'qitem') and not any(env in ('choices', 'solution', 'answer') for env in environment_stack):
            events.append((match.start(), None, 'content'))
        elif command == 'item':
            list_depth = sum(env in ('enumerate', 'questions') for env in environment_stack)
            if list_depth == 1 and environment_stack[-1:] in (['enumerate'], ['questions']):
                events.append((match.start(), None, 'content'))
    for heading in _HEADING.finditer(source):
        heading_end = source.find('\n', heading.start())
        heading_end = len(source) if heading_end < 0 else heading_end
        heading_line = source[heading.start():heading_end]
        if re.match(r"^试题解析[：:]\s*\S", heading_line.strip()):
            # A labelled worked step is not a heading for the rest of the paper.
            continue
        events.append((heading.start(), None, 'answers' if re.search('参考答案|答案与解析|试题解析|参考解析', heading_line) else 'extra'))
    # Word can change runs inside the section ordinal itself, for example
    # \textbf{二}\textbf{、}\textbf{多选题}. Keep original offsets and admit
    # only a complete section declaration, never captions inside an option.
    if r'\textbf' in source:
        for line in re.finditer(r'(?m)^[ \t]*\\textbf\{[^\n]{1,600}$', source):
            if _HEADING.match(line.group()):
                continue
            label = _plain_metadata_line(line.group())
            if (re.fullmatch(r'(?:非?选择题部分|第(?:I{1,2}|[ⅠⅡ])卷)', label)
                    or _QUESTION_SECTION.match(label)):
                events.append((line.start(), None, 'extra'))
    events_by_start = {}
    for event in events:
        if (not any(f.start < event[0] < f.end for f in source_formulas)
                and not any(start <= event[0] < end for start, end in literal_ranges)):
            # Explicit numbered/heading events take precedence over generic TeX.
            previous = events_by_start.get(event[0])
            if previous is None or event[1] is not None or event[2] != 'content':
                events_by_start[event[0]] = event
    events = sorted(events_by_start.values(), key=lambda event: event[0])
    if not events:
        events = [(0, None, 'content')]
    elif events[0][0] != 0:
        events.insert(0, (0, None, 'extra'))
    parts: list[_SourcePart] = []
    answers_section = False

    def append(start: int, end: int, number: int | None, field: str, owner: int | None = None) -> int:
        formulas = tuple(_Formula(f.start - start, f.end - start, f.formula, f.lock_id)
                         for f in source_formulas if start <= f.start < end)
        parts.append(_SourcePart(source[start:end], number, field, formulas, owner, start, end))
        return len(parts) - 1

    for index, (start, number, kind) in enumerate(events):
        end = events[index + 1][0] if index + 1 < len(events) else len(source)
        if kind == 'answers':
            answers_section = True
            append(start, end, None, 'extra')
        elif kind == 'extra':
            append(start, end, None, 'extra')
        elif answers_section:
            append(start, end, number, 'answer_markdown')
        else:
            heading = _NUMBER.match(source[start:end])
            if heading and re.fullmatch(r'[ \t\r\n]*(?:待补充|[（(【]待补充[）)】])[。.]?[ \t\r\n]*',
                                       source[start + heading.end():end]):
                append(start, end, number, 'placeholder')
                continue
            answer_start = find_source_answer_start(
                source, start, end, excluded_ranges=answer_excluded_ranges,
                table_ranges=answer_table_ranges, literal_mask=answer_literal_mask,
            )
            # A separate solution section can repeat the entire heading on
            # the answer page, even when its section title was not selected.
            # Retain all source offsets. Do not manufacture an empty stem.
            if (heading and answer_start and re.search(_EXAM_SCORE, heading.group())
                    and not source[start + heading.end():answer_start.label_start].strip()
                    and sum(p.number == number and p.field == 'content' for p in parts) == 1):
                append(start, end, number, 'answer_markdown')
                continue
            if answer_start:
                owner = append(start, answer_start.start, number, 'content')
                append(answer_start.start, end, number, 'answer_markdown', owner)
            else:
                append(start, end, number, 'content')
    return parts


def reconcile_visible_math(
    questions: list[dict[str, Any]],
    locks: list[ContentLock],
    source: str,
    *,
    tex_comments: bool = True,
) -> dict[str, Any]:
    """Reconcile formulas locally and return reviewable, never silently lost results.

    IDs remain useful evidence, but ID-less output is accepted only at matching
    formula slots inside a uniquely identified source question. Uncertain source
    fragments are returned separately so dropping a whole question stays visible.
    The source is the exact original text passed to ``lock_visible_math``.
    """
    source = str(source or '')
    by_id = {lock.lock_id: lock for lock in locks}
    parts = _source_parts(source, locks, excluded_literal_ranges=(
        markdown_literal_ranges(source) if not tex_comments else ()
    ))
    table_layout = _answer_table_comparison_layout(source)
    format_sources = {index: table_layout[part.source_start:part.source_end]
                      for index, part in enumerate(parts)}
    format_contexts = {
        index: '\n'.join(other.text for other_index, other in enumerate(parts)
                          if other_index == index or other.owner == index or part.owner == other_index
                          or part.number is not None and other.number == part.number)
        for index, part in enumerate(parts)
    }
    ignored_source_notes = []
    instruction_count = len(_preamble_instruction_starts(source))
    footer_count = len(_page_footer_ranges(source))
    if instruction_count:
        ignored_source_notes.append(f'已忽略卷首 {instruction_count} 条考试说明。')
    if footer_count:
        ignored_source_notes.append(f'已按页脚格式排除 {footer_count} 处页面标记。')
    placeholders = [str(part.number) for part in parts if part.field == 'placeholder' and part.number is not None]
    if placeholders:
        ignored_source_notes.append('原题 ' + '、'.join(placeholders) + ' 仅为“待补充”占位，已单独标注，未作为遗漏题。')
    content_parts = [index for index, part in enumerate(parts) if part.field == 'content']
    staged = [dict(question) for question in questions]
    output_formulas = {
        (index, field): _formulas(str(question.get(field) or ''), by_id, literal_ranges=(
            markdown_literal_ranges(str(question.get(field) or '')) if not tex_comments else ()
        ))
        for index, question in enumerate(staged) for field in ('content', 'answer_markdown')
    }
    id_counts = Counter(formula.lock_id for formulas in output_formulas.values()
                        for formula in formulas if formula.lock_id)
    # Exactly-once counting is taken from the raw model references, before any
    # optional shell span is consumed. Unknown/duplicate IDs keep their old spans.
    shell_ids = {lock_id for lock_id, count in id_counts.items() if count == 1 and lock_id in by_id}
    if shell_ids:
        output_formulas = {
            (index, field): _formulas(str(question.get(field) or ''), by_id, shell_ids=shell_ids, tex_comments=tex_comments, literal_ranges=(
                markdown_literal_ranges(str(question.get(field) or '')) if not tex_comments else ()
            ))
            for index, question in enumerate(staged) for field in ('content', 'answer_markdown')
        }
    source_id_part = {formula.lock_id: index for index, part in enumerate(parts)
                      for formula in part.formulas if formula.lock_id}
    skeletons = {index: _skeleton(part.text, part.formulas) for index, part in enumerate(parts)}
    numeric_sources = {index: _numeric_comparison(part.text, part.formulas) for index, part in enumerate(parts)}
    assignments: dict[int, int] = {}
    answer_assignments: dict[int, int] = {}
    reasons: dict[int, list[str]] = defaultdict(list)
    source_excerpts: dict[int, str] = {}
    review_parts: dict[int, set[int]] = defaultdict(set)
    matched_parts: set[int] = set()
    verified_ids: set[str] = set()
    by_id_verified: set[str] = set()
    by_content_verified: set[str] = set()
    numeric_replacements: dict[tuple[int, str], list[tuple[int, int, str]]] = defaultdict(list)
    comparison_sources: dict[tuple[int, int], str] = {}

    def source_for_question(q_index: int, part_index: int) -> str:
        key = q_index, part_index
        if key not in comparison_sources:
            part = parts[part_index]
            comparison_sources[key] = (_question_metadata_layout(part.text, staged[q_index])
                                       if part.field == 'content' else part.text)
        return comparison_sources[key]

    def source_signature(q_index: int, part_index: int) -> str:
        value = source_for_question(q_index, part_index)
        part = parts[part_index]
        return skeletons[part_index] if value == part.text else _skeleton(value, part.formulas)

    def review(index: int, reason: str, part_index: int | None = None) -> None:
        if reason not in reasons[index]:
            reasons[index].append(reason)
        if part_index is not None:
            review_parts[index].add(part_index)
            source_excerpts[index] = '\n\n'.join(parts[part].text for part in sorted(review_parts[index]))

    for q_index, question in enumerate(staged):
        value = str(question.get('content') or '')
        formulas = output_formulas[q_index, 'content']
        signature = _skeleton(value, formulas)
        number_match = _NUMBER.match(value)
        number = int(number_match.group(1) or number_match.group(2)) if number_match else None
        candidates = [index for index in content_parts if number is not None and parts[index].number == number]
        if len(candidates) != 1:
            candidates = [index for index in content_parts if source_signature(q_index, index) == signature]
        if len(candidates) != 1:
            numeric_output = _numeric_comparison(value, formulas)
            if numeric_output is not None:
                candidates = [index for index in content_parts
                              if (candidate := _numeric_comparison(source_for_question(q_index, index), parts[index].formulas)) is not None
                              and candidate.signature == numeric_output.signature]
        if len(candidates) != 1:
            candidates = [index for index in content_parts
                          if _delimited_equivalence(_question_metadata_layout(format_sources[index], question), parts[index].formulas, value, formulas,
                                                    locate_only=True, context=format_contexts[index],
                                                    allow_layout_only=format_sources[index] != parts[index].text) is not None]
        if len(candidates) != 1:
            # Exact, unique prose anchors identify the fragment for human review;
            # unlike fuzzy similarity they cannot certify changed formulas.
            anchored: set[int] = set()
            for index in content_parts:
                source_segments = skeletons[index].split('⟦FORMULA⟧')
                for segment in source_segments:
                    for offset in range(max(0, len(segment) - 11)):
                        anchor = segment[offset:offset + 12]
                        if anchor in signature and sum(anchor in skeletons[other] for other in content_parts) == 1:
                            anchored.add(index)
                            break
            candidates = list(anchored)
        if len(candidates) != 1:
            referenced_parts = {source_id_part.get(f.lock_id) for f in formulas if f.lock_id}
            if len(referenced_parts) == 1 and next(iter(referenced_parts)) in content_parts:
                candidates = list(referenced_parts)
        if len(candidates) == 1:
            assignments[q_index] = candidates[0]
            matched_parts.add(candidates[0])
        else:
            review(q_index, '无法唯一确定这道题在原文中的位置，请核对是否漏题或串题。')

    duplicate_parts = {part for part, count in Counter(assignments.values()).items() if count > 1}
    # An ID alone cannot distinguish swapping two formulas from swapping two
    # otherwise identical question stems. Preserve source ordering as evidence.
    latest: tuple[int, int] | None = None
    for q_index, part_index in assignments.items():
        if latest is not None and part_index < latest[1]:
            review(q_index, '拆分题目顺序与原文不一致，请核对是否串题或调换。', part_index)
            review(latest[0], '拆分题目顺序与原文不一致，请核对是否串题或调换。', latest[1])
        if latest is None or part_index > latest[1]:
            latest = q_index, part_index

    def compare(q_index: int, field: str, part_index: int) -> None:
        part = parts[part_index]
        value = str(staged[q_index].get(field) or '')
        if field == 'answer_markdown':
            value = _comparable_answer(value, part.text)
        formulas = output_formulas[q_index, field]
        label = '题干' if field == 'content' else '原版答案'
        expected_text = source_for_question(q_index, part_index)
        exact_skeleton = _skeleton(value, formulas) == _skeleton(expected_text, part.formulas)
        numeric_source = (_numeric_comparison(expected_text, part.formulas)
                          if expected_text != part.text else numeric_sources[part_index])
        numeric_output = _numeric_comparison(value, formulas) if not exact_skeleton else None
        numeric_match = bool(numeric_source is not None and numeric_output is not None
                             and numeric_source.signature == numeric_output.signature
                             and len(numeric_source.formulas) == len(numeric_output.formulas)
                             and len(numeric_source.numbers) == len(numeric_output.numbers))
        delimited_source = (_question_metadata_layout(format_sources[part_index], staged[q_index])
                            if field == 'content' else format_sources[part_index])
        delimited_pairs = (_delimited_equivalence(delimited_source, part.formulas, value, formulas,
                                                 context=format_contexts[part_index],
                                                 allow_layout_only=format_sources[part_index] != part.text)
                           if not exact_skeleton and not numeric_match else None)
        if delimited_pairs is None and _image_positions(value, formulas, numeric=numeric_match) != _image_positions(expected_text, part.formulas, numeric=numeric_match):
            review(q_index, f'{label}插图的引用或所在位置与原文不同，请核对缺图、错图及选项位置。', part_index)
        if not exact_skeleton and not numeric_match and delimited_pairs is None:
            review(q_index, f'{label}文字或公式位置与原文未能完整对应，请对照原文核对。', part_index)
            return
        pairs = [(expected, actual, actual.start, actual.end, expected.formula, False)
                 for expected, actual in zip(part.formulas, formulas)]
        if delimited_pairs is not None:
            pairs = [(expected, actual, actual.start, actual.end, expected.formula, False)
                     for expected, actual in delimited_pairs]
        if numeric_match:
            pairs = [(expected, actual, actual.start, actual.end, expected.formula, False)
                     for expected, actual in zip(numeric_source.formulas, numeric_output.formulas)]
            for expected_number, actual_number in zip(numeric_source.numbers, numeric_output.numbers):
                if expected_number.formula is None:
                    if actual_number.formula is not None and actual_number.formula.lock_id:
                        review(q_index, f'{label}数字位置引用了其他来源的公式编号，请核对是否串题。', part_index)
                    continue
                pairs.append((expected_number.formula, actual_number.formula, actual_number.start, actual_number.end,
                              part.text[expected_number.start:expected_number.end], True))
            pairs.sort(key=lambda pair: pair[0].start)
        slots = {formula.start: index for index, formula in enumerate(part.formulas, 1)}
        for expected, actual, start, end, original, number_equivalent in pairs:
            slot = slots[expected.start]
            if not expected.lock_id:
                review(q_index, '原文公式定位信息不完整，请对照原文核对。', part_index)
            elif actual is not None and actual.lock_id:
                if actual.lock_id != expected.lock_id:
                    review(q_index, f'{label}第 {slot} 处公式编号属于其他位置，可能发生串题或调换。', part_index)
                elif id_counts[actual.lock_id] > 1:
                    review(q_index, f'{label}第 {slot} 处公式编号重复出现，请核对是否重复或遗漏内容。', part_index)
                else:
                    verified_ids.add(expected.lock_id)
                    by_id_verified.add(expected.lock_id)
            elif number_equivalent or actual is not None and _math_key(actual.formula) == _math_key(expected.formula):
                verified_ids.add(expected.lock_id)
                by_content_verified.add(expected.lock_id)
                if numeric_match or delimited_pairs is not None:
                    numeric_replacements[q_index, field].append((start, end, original))
            else:
                review(q_index, f'{label}第 {slot} 处公式与原文不同，请核对符号、数值和次序。', part_index)

    for q_index, part_index in assignments.items():
        if part_index in duplicate_parts:
            review(q_index, '多道拆分结果对应同一段原文，请核对重复题与遗漏题。', part_index)
        compare(q_index, 'content', part_index)
        source_part = parts[part_index]
        answer_parts = [index for index, part in enumerate(parts) if part.field == 'answer_markdown'
                        and (part.owner == part_index or source_part.number is not None and part.number == source_part.number)]
        if len(answer_parts) == 1:
            answer_assignments[q_index] = answer_parts[0]
            matched_parts.add(answer_parts[0])
            compare(q_index, 'answer_markdown', answer_parts[0])
        elif str(staged[q_index].get('answer_markdown') or '').replace('[EXTRACTED_ORIGINAL]', '').strip():
            review(q_index, '无法在原文中唯一定位对应答案，需核对答案是否来自原卷。', part_index)

    # Apply replacements only after every match has been analyzed. Known IDs can
    # still be displayed as formulas on review cards; they never certify a slot
    # belonging to another source position. Unknown IDs are readable review text.
    overwritten = 0
    for (q_index, field), formulas in output_formulas.items():
        value = str(staged[q_index].get(field) or '')
        replacements: list[tuple[int, int, str]] = []
        part_index = assignments.get(q_index)
        if field == 'answer_markdown' and part_index is not None:
            matches = [index for index, part in enumerate(parts) if part.field == field and
                       (part.owner == part_index or parts[part_index].number is not None and part.number == parts[part_index].number)]
            part_index = matches[0] if len(matches) == 1 else None
        comparison_value = _comparable_answer(value, parts[part_index].text) if field == 'answer_markdown' and part_index is not None else value
        expected_formulas = (parts[part_index].formulas if part_index is not None
                             and _skeleton(comparison_value, formulas) == _skeleton(source_for_question(q_index, part_index), parts[part_index].formulas) else ())
        for slot, actual in enumerate(formulas):
            if actual.lock_id:
                replacements.append((actual.start, actual.end, actual.formula))
                overwritten += int(actual.overwritten)
                if actual.lock_id not in by_id:
                    review(q_index, '模型返回了无法识别的公式编号，请对照原文补全公式。', part_index)
                elif id_counts[actual.lock_id] > 1:
                    review(q_index, '公式编号重复出现，请核对公式是否放错位置。', part_index)
            elif slot < len(expected_formulas):
                expected = expected_formulas[slot]
                if expected.lock_id in by_content_verified and _math_key(actual.formula) == _math_key(expected.formula):
                    replacements.append((actual.start, actual.end, expected.formula))
        replacements.extend(numeric_replacements.get((q_index, field), []))
        for start, end, replacement in sorted(replacements, reverse=True):
            value = value[:start] + replacement + value[end:]
        if field in staged[q_index] or value:
            staged[q_index][field] = value

    unmatched = [
        {'source_excerpt': part.text, 'reason': ('这段原文未匹配到拆分题目，可能整题遗漏。'
                                               if part.field == 'content' else '这段原版答案未匹配到拆分题目，请人工核对。'
                                               if part.field == 'answer_markdown' else '这段含公式的原文未匹配到题目或原版答案，请人工核对。')}
        for index, part in enumerate(parts) if index not in matched_parts
        and (part.field in {'content', 'answer_markdown'}
             and (_plain_key(part.text) or _image_positions(part.text, part.formulas)) or part.formulas)
    ]
    for q_index, messages in reasons.items():
        existing = staged[q_index].get('source_review') or {}
        staged[q_index]['source_review'] = {
            'required': True,
            'reasons': list(dict.fromkeys([*existing.get('reasons', []), *messages])),
            'source_excerpt': source_excerpts.get(q_index, existing.get('source_excerpt', '')),
        }
    warnings = []
    if by_content_verified:
        warnings.append(f'{len(by_content_verified)} 处公式未使用编号，已按原文题目及所在位置核对并恢复。')
    if reasons:
        warnings.append(f'{len(reasons)} 道题需要对照原文核对，已保留拆分结果。')
    if unmatched:
        warnings.append(f'{len(unmatched)} 段原文未匹配到拆分结果，请核对是否遗漏。')
    duplicate_answers = {part for part, count in Counter(answer_assignments.values()).items() if count > 1}
    evidence_owners = {}
    for mapping, duplicates, field in ((assignments, duplicate_parts, 'content'),
                                       (answer_assignments, duplicate_answers, 'answer_markdown')):
        for q_index, part_index in mapping.items():
            if part_index not in duplicates:
                evidence_owners[q_index, field] = {formula.lock_id for formula in parts[part_index].formulas
                                                  if formula.lock_id in verified_ids}
    _restore_knowledge_point_evidence(staged, locks, evidence_owners, tex_comments=tex_comments)
    report = {
        'math_locks_created': len(locks),
        'math_locks_restored': len(verified_ids),
        'math_locks_overwritten': overwritten,
        'math_locks_missing': len(set(by_id) - verified_ids),
        'math_locks_duplicated': sum(count > 1 for lock_id, count in id_counts.items() if lock_id in by_id),
        'math_locks_by_id': len(by_id_verified),
        'math_locks_by_content': len(by_content_verified),
        'source_review_count': sum(bool((q.get('source_review') or {}).get('required')) for q in staged),
        'source_matches': [
            {
                'question_index': q_index,
                'field': parts[part_index].field,
                'source_number': parts[part_index].number,
                'source_excerpt': parts[part_index].text,
                'source_start': parts[part_index].source_start,
                'source_end': parts[part_index].source_end,
            }
            for mapping, duplicates in ((assignments, duplicate_parts), (answer_assignments, duplicate_answers))
            for q_index, part_index in mapping.items() if part_index not in duplicates
        ],
        'unmatched_source': unmatched,
        'warnings': warnings,
        'ignored_source_notes': ignored_source_notes,
    }
    for question, restored_question in zip(questions, staged):
        question.update(restored_question)
    return report
