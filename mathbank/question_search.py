"""Literal question searches over copies with image destinations masked.

Stored text and assets stay untouched. SQLite first checks the original text,
then calls the pure text projection only for fields that could match, so a
search never materializes the library's question/knowledge ORM graphs.
"""

import json
import re

from mathbank.question_assets import image_search_spans


SQLITE_SEARCH_FUNCTION = "mathbank_search_text"
_SEQUENCE = re.compile(r"(?P<exact>#)?(?P<number>[0-9]+)\Z")
_IMAGE_START = re.compile(r"!\[|\\includegraphics|<img", re.IGNORECASE)
MAX_SEARCH_RULES = 8
MAX_SEARCH_RULE_KEYWORD = 64
_TEXT_FIELDS = ("content", "answer_markdown", "review", "source", "tags")
IMAGE_SEARCH_FIELDS = frozenset(("content", "answer_markdown", "review"))
# Every field the projection can change contains at least one of these.
# Check both HTML initials so plain inequalities don't trigger image parsing.
IMAGE_MARKERS = ("![", "\\i", "\\I", "<i", "<I")


def searchable_question_text(value: str | None, keyword: str | None = None) -> str:
    """Mask image URI targets, or keep a proven visible match for one keyword."""
    source = str(value or "")
    marker = _IMAGE_START.search(source)
    if marker is None:
        return source
    if keyword:
        start = source.find(keyword)
        if start >= 0 and start + len(keyword) <= marker.start():
            # An exact match before any image syntax remains visible. SQLite
            # still applies the same LIKE and escaping rules to this string.
            return source
    chars = list(source)
    for start, end in image_search_spans(source):
        chars[start:end] = " " * (end - start)
    return "".join(chars)


def register_search_functions(connection) -> None:
    """Register a deterministic, read-only projection on a SQLite connection."""
    from mathbank.paper_prerequisites import SQLITE_PREREQUISITE_FUNCTION, excluded_prerequisite
    connection.create_function(SQLITE_PREREQUISITE_FUNCTION, 2, excluded_prerequisite, deterministic=True)
    register_question_search_function(connection)


def register_question_search_function(connection) -> None:
    for arity in (1, 2):
        connection.create_function(
            SQLITE_SEARCH_FUNCTION, arity, searchable_question_text, deterministic=True,
        )


def use_byte_prefilter(keyword):
    """A byte miss rules out SQLite LIKE only without ASCII case folding.

    Use this on long fields for multi-character non-ASCII searches. The
    original escaped LIKE is still authoritative on every possible hit.
    """
    return (len(keyword) > 1 and not keyword.isascii() and "\0" not in keyword
            and not re.search("[a-zA-Z]", keyword))


def literal_text_match(column, keyword: str, *, mask_image_targets=False):
    """Build a literal LIKE, projecting only raw matches when text has images."""
    from sqlalchemy import LargeBinary, and_, case, cast, func, literal, or_

    raw_match = column.contains(keyword, autoescape=True)
    if not mask_image_targets:
        return raw_match
    if use_byte_prefilter(keyword):
        possible = func.instr(cast(column, LargeBinary), cast(literal(keyword), LargeBinary)) > 0
        raw_match = and_(possible, raw_match)
    # Nested CASE short-circuits both the marker scan on misses and the
    # SQLite -> Python round trip for plain-text matches.
    possible_image = or_(*(func.instr(cast(column, LargeBinary),
                                       cast(literal(marker), LargeBinary)) > 0
                           for marker in IMAGE_MARKERS))
    visible = getattr(func, SQLITE_SEARCH_FUNCTION)(column, keyword).contains(keyword, autoescape=True)
    return case((raw_match, case((possible_image, visible), else_=True)), else_=False)


def _text_conditions(keyword, fields=_TEXT_FIELDS):
    from mathbank.database import Question

    return [
        literal_text_match(getattr(Question, field), keyword,
                           mask_image_targets=field in IMAGE_SEARCH_FIELDS)
        for field in fields
    ]


def literal_question_match(keyword, fields=_TEXT_FIELDS):
    """One literal phrase, without quick-search numbering or term splitting."""
    from sqlalchemy import or_
    return or_(*_text_conditions(keyword, fields))


def decode_question_search_rule(raw: str):
    if len(raw) > 1024:
        raise ValueError("关键词条件格式过长")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError("关键词条件格式无效") from exc


def normalize_question_search_rules(rules):
    """Validate keyword conditions and expand the fields they search."""
    if not isinstance(rules, list):
        raise ValueError("关键词条件须为列表")
    if len(rules) > MAX_SEARCH_RULES:
        raise ValueError(f"最多可添加 {MAX_SEARCH_RULES} 条关键词条件")
    normalized = []
    for rule in rules:
        if not isinstance(rule, dict) or rule.keys() != {"field", "operator", "keyword"}:
            raise ValueError("关键词条件格式无效")
        field, operator, keyword = rule["field"], rule["operator"], rule["keyword"]
        if field not in ("all", *_TEXT_FIELDS) or operator not in ("include", "exclude"):
            raise ValueError("关键词条件的字段或匹配方式无效")
        if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= MAX_SEARCH_RULE_KEYWORD:
            raise ValueError(f"每条关键词条件需输入 1 至 {MAX_SEARCH_RULE_KEYWORD} 个字符")
        if "\0" in keyword or any("\ud800" <= char <= "\udfff" for char in keyword):
            raise ValueError("关键词包含无效字符")
        fields = _TEXT_FIELDS if field == "all" else (field,)
        normalized.append((fields, operator, keyword.strip()))
    # Test short metadata first. The rules are a conjunction, including exclusions.
    return sorted(normalized, key=lambda rule: any(f in IMAGE_SEARCH_FIELDS for f in rule[0]))


def apply_question_search_rules(query, rules):
    """Apply all field-specific literal rules before counting or paginating."""
    for fields, operator, keyword in normalize_question_search_rules(rules):
        match = literal_question_match(keyword, fields)
        # SQL NULL in an optional field counts as no match, even under exclusion.
        query = query.filter(match if operator == "include" else match.is_not(True))
    return query


def apply_question_search(query, keyword: str | None, *, order_plan=None):
    """Require every quick-search term, allowing hits in different fields.

    Only a whole numeric query has display-number semantics. A number in a
    longer query is literal text, just like a field-specific rule.
    """
    from sqlalchemy import false, func, or_, select

    from mathbank.database import Question
    from mathbank.question_ordering import question_id_at_sequence

    keyword = str(keyword or "").strip()
    if not keyword:
        return query
    sequence = _SEQUENCE.fullmatch(keyword)
    if sequence:
        # Avoid binding arbitrarily large user input as a SQLite OFFSET.
        digits = sequence["number"].lstrip("0") or "0"
        number = int(digits) if len(digits) <= 19 else 0
        target_id = question_id_at_sequence(query.session, number, order_plan=order_plan)
        if sequence["exact"]:
            return query.filter(Question.id == target_id if target_id is not None else false())
        conditions = _text_conditions(keyword)
        if target_id is not None:
            conditions.append(Question.id == target_id)
        return query.filter(or_(*conditions))

    terms = list(dict.fromkeys(keyword.split()))
    for term in terms[:MAX_SEARCH_RULES]:
        query = query.filter(literal_question_match(term))
    if len(terms) > MAX_SEARCH_RULES:
        # Pasted text may contain hundreds of terms. Keep the SQL expression
        # and bind count bounded, testing the tail only on surviving records.
        tail = func.json_each(json.dumps(terms[MAX_SEARCH_RULES:], ensure_ascii=False)).table_valued("value")
        missing = select(1).select_from(tail).correlate(Question)
        for field in _TEXT_FIELDS:
            column = getattr(Question, field)
            if field in IMAGE_SEARCH_FIELDS:
                column = getattr(func, SQLITE_SEARCH_FUNCTION)(column)
            missing = missing.where(func.instr(func.lower(func.coalesce(column, "")), func.lower(tail.c.value)) == 0)
        query = query.filter(~missing.exists())
    return query
