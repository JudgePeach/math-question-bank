"""Bounded, read-only candidate and exam-reference planning for paper selection.

Source labels are local evidence, not independent verification of an official
paper. These helpers never mutate questions or infer numeric difficulty from
MathBank's teaching-purpose labels.
"""

from collections import Counter
import hashlib
import json
import re

from sqlalchemy import and_, case, func, or_, select

from mathbank.database import KnowledgePoint, Question, QuestionKnowledgePoint
from mathbank.paper_topic_intent import FineTopic, topic_label
from mathbank.question_search import literal_text_match, searchable_question_text
from mathbank.source_comments import (SOURCE_ATTRIBUTION_PREFIX, SOURCE_ATTRIBUTION_SUFFIX,
                                      strip_source_attribution_comment)


MAX_CANDIDATES = 120
MAX_REFERENCE_ROWS = 6000
QUESTION_TYPES = ("single_choice", "multi_choice", "fill_in_blank", "detailed_answer")
_TOPIC_ALIASES = {
    "集合": ("集合",), "复数": ("复数",), "函数": ("函数",),
    "导数": ("导数", "导函数"), "数列": ("数列",),
    "三角函数": ("三角函数", "三角恒等"), "解三角形": ("解三角形", "正弦定理", "余弦定理"),
    "平面向量": ("平面向量", "向量"), "立体几何": ("立体几何", "空间几何", "空间向量"),
    "概率": ("概率",), "统计": ("统计",), "排列组合": ("排列", "组合", "计数原理"),
    "解析几何": ("解析几何", "圆锥曲线", "椭圆", "双曲线", "抛物线", "直线与圆"),
    "圆锥曲线": ("圆锥曲线", "椭圆", "双曲线", "抛物线"), "不等式": ("不等式",),
}
_TYPE_WORDS = {
    "single_choice": ("单选", "单项选择"), "multi_choice": ("多选", "多项选择"),
    "fill_in_blank": ("填空",), "detailed_answer": ("解答",),
}
_EXAM_NOISE = re.compile(r"模拟|一模|二模|三模|联考|适应|预测|改编|原创|讲义|专题|复习|选编|汇编|精选|链接|练习|月考|期中|期末|押题|备考|练考|训练")
_PROVINCES = "北京|天津|上海|浙江|江苏|山东|海南"
_EXAM_NAME = re.compile(
    rf"^(?:(?:高考真题|高考|数学)[:：·•,，、-]*)?"
    rf"(?P<name>(?:(?:全国|新课标|新高考)(?P<volume>[一二三123ⅠⅡⅢIVI]+)卷|(?:{_PROVINCES})(?:高考)?(?:数学)?卷?))"
    r"(?P<track>[（(]?[文理](?:科)?[）)]?)?(?:数学)?(?:高考真题|高考|真题)?$"
)


def _positive_integer(value, field, *, maximum=30):
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{field}须为1至{maximum}的整数。")
    return value


def _cn_number(value):
    if value.isdigit():
        return int(value)
    digits = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
              "六": 6, "七": 7, "八": 8, "九": 9}
    if value == "十":
        return 10
    if value.count("十") == 1:
        left, right = value.split("十")
        if (not left or left in digits) and (not right or right in digits):
            return digits.get(left, 1) * 10 + digits.get(right, 0)
    return digits.get(value)


def _negated_at(prompt, start):
    """Recognize only explicit local exclusion, with a small list scope.

    Arbitrary text between the exclusion verb and target is not interpreted;
    e.g. 不选题型为解答题 is deliberately left to the model/teacher.
    """
    prefix = prompt[max(0, start - 24):start]
    prior_targets = [word + "题?" for words in _TYPE_WORDS.values() for word in words]
    prior_targets += ["选择题", "旧题", "重做", "错题", "做过的?", "考过的?", "已抽过的?", "已用过的?"]
    prior_targets += list(_TOPIC_ALIASES)
    targets = "|".join(prior_targets)
    tail = rf"(?:\s|再|已经|曾经|曾|已|任何|所有|的|(?:{targets})|[、和与及或])*"
    negation = r"(?:不要(?:涉及|使用|用)?|不用|不使用|不选|排除|不含|不考查?|不涉及|(?:尚未|还未|还没|没有|未|没)(?:学|教|讲)(?:到|过)?)"
    return bool(re.search(rf"{negation}{tail}$", prefix))


def _question_type_intents(prompt):
    positive, negative = set(), set()
    spans = []
    for kind, words in _TYPE_WORDS.items():
        for word in words:
            for match in re.finditer(re.escape(word), prompt):
                spans.append((match.start(), match.end()))
                (negative if _negated_at(prompt, match.start()) else positive).add(kind)
    for match in re.finditer("选择题", prompt):
        # 单项选择题/多项选择题 already have a precise type.
        if any(left <= match.start() < right for left, right in spans):
            continue
        (negative if _negated_at(prompt, match.start()) else positive).update(("single_choice", "multi_choice"))
    return ([kind for kind in QUESTION_TYPES if kind in positive - negative],
            [kind for kind in QUESTION_TYPES if kind in negative])


def parse_question_types(prompt):
    """Infer a single positive type; mixed requests remain mixed."""
    positive, _negative = _question_type_intents(prompt)
    return positive[0] if len(positive) == 1 else ""


def _topic_intents(prompt):
    positive, excluded = [], []
    for name in _TOPIC_ALIASES:
        for match in re.finditer(re.escape(name), prompt):
            # An occurrence inside 三角函数 does not request general functions.
            # An independent 函数 occurrence in the same prompt still counts.
            if name == "函数" and prompt[max(0, match.start()-2):match.start()] == "三角":
                continue
            bucket = excluded if _negated_at(prompt, match.start()) else positive
            if name not in bucket:
                bucket.append(name)
    return [name for name in positive if name not in excluded], excluded


def extract_selection_topics(prompt):
    return _topic_intents(prompt)[0]


def parse_selection_request(payload, *, infer_counts=True):
    prompt = payload.get("prompt", "")
    if not isinstance(prompt, str) or len(prompt) > 4000:
        raise ValueError("组卷要求须为不超过4000字的文字。")
    limit = _positive_integer(payload.get("limit", 5), "题数")
    # Only an overall count is inferred. Per-type numbers do not redefine it.
    matches = [match for match in re.finditer(r"(?<![第零一二两三四五六七八九十\d])([零一二两三四五六七八九十\d]+)\s*(?:道|题)(?![型目])", prompt)
               if not _negated_at(prompt, match.start())]
    overall = next((match for match in matches if re.search(
        r"(?:总计|总共|合计|一共|共|抽取|选取|挑选|组(?:一份|一套)?|出(?:一份|一套)?|选)\s*$",
        prompt[max(0, match.start()-8):match.start()])), None)
    count_match = overall or (matches[0] if len(matches) == 1 else None)
    if infer_counts and count_match is not None:
        inferred = _cn_number(count_match.group(1))
        if inferred is not None:
            limit = _positive_integer(inferred, "要求中的题数")
    counts = payload.get("type_counts") or {}
    if not isinstance(counts, dict) or len(counts) > 12:
        raise ValueError("题型配额须为题型和非负整数的映射。")
    if infer_counts and not counts:
        inferred_counts = {}
        for kind, words in _TYPE_WORDS.items():
            choices = "|".join(re.escape(word) for word in words)
            match = re.search(rf"([零一二两三四五六七八九十\d]+)\s*(?:道|题)?\s*(?:{choices})(?:题)?", prompt)
            if match and not _negated_at(prompt, match.start()):
                count = _cn_number(match[1])
                if count is not None:
                    inferred_counts[kind] = count
        # A single scoped count (5道函数单选题) remains the ordinary count.
        if len(inferred_counts) > 1:
            counts = inferred_counts
    normalized_counts = {}
    for kind, count in counts.items():
        if not isinstance(kind, str) or not kind or len(kind) > 50 or type(count) is not int or not 0 <= count <= 30:
            raise ValueError("题型配额须为题型和0至30的整数。")
        if count:
            normalized_counts[kind] = count
    if normalized_counts:
        total = sum(normalized_counts.values())
        _positive_integer(total, "配额总题数")
        limit = total
    excluded = payload.get("exclude_ids") or []
    if not isinstance(excluded, list) or len(excluded) > 2000 or any(type(qid) is not int or not 0 < qid < 2**63 for qid in excluded):
        raise ValueError("已选题目ID须为至多2000个正整数。")
    positive_types, excluded_types = _question_type_intents(prompt)
    single_type = payload.get("question_type") or (positive_types[0] if len(positive_types) == 1 else "")
    unused_phrase = r"(?:未曾?|尚未|从未|没(?:有)?)(?:使?用|抽|选|做|考|组卷引用)过?"
    strict = r"(?:只(?:要|选|用|抽|从|允许)|仅(?:选|用|限|从)|全部(?:选|用)?|必须(?:是|选)?)\s*"
    used_phrase = r"(?:(?:已经|曾经|已|曾)?(?:使用|用|抽|选|做|考|组卷引用)过|旧题)"
    unused = bool(re.search(strict + r"(?:新题|" + unused_phrase + ")", prompt)
                  or re.search(r"(?:不要|不选|排除|不含|不考)(?:再|用|使用)?\s*" + used_phrase, prompt))
    used = bool(re.search(strict + used_phrase, prompt))
    if unused and used:
        raise ValueError("用题记录要求冲突，请选择未用过或已用过。")
    review = not unused and any(not _negated_at(prompt, match.start()) and
        not re.search(r"(?:未|没|没有)$", prompt[:match.start()]) for match in re.finditer(
        r"做过|考过|已抽过|已用过|用过的|旧题|重做|错题|以往用题", prompt))
    topics, excluded_topics = _topic_intents(prompt)
    return {
        "limit": limit,
        "question_type": single_type,
        "question_types": positive_types if not single_type and not normalized_counts else [],
        "excluded_question_types": excluded_types,
        "review": review,
        "topics": topics,
        "excluded_topics": excluded_topics,
        "usage_scope": "unused" if unused else "used" if used else "",
        "type_counts": normalized_counts,
        "excluded_ids": list(dict.fromkeys(excluded)),
    }


def parse_gaokao_source(source, current_year=None):
    """Recognize compact whole-paper labels; never mine a lecture's citations."""
    if not isinstance(source, str) or not source.strip() or len(source) > 100 or _EXAM_NOISE.search(source):
        return None
    text = re.sub(r"\s+", "", source).strip("（()）[]【】")
    year_match = re.match(r"^(20\d{2})(?:年)?[·•,，、:：-]*", text)
    if not year_match:
        return None
    year = int(year_match[1])
    if current_year is not None and year > current_year:
        return None
    rest = text[year_match.end():]
    number = None
    number_match = re.search(r"[·•,，、:：-]*(?:第)?([1-9]\d?)(?:题|[.．])?$", rest)
    if number_match:
        number = int(number_match[1])
        rest = rest[:number_match.start()]
    rest = rest.strip("·•,，、:：-()（）")
    name_match = _EXAM_NAME.fullmatch(rest)
    if not name_match:
        return None
    name = name_match["name"]
    volume = name_match["volume"]
    if volume:
        vol = {"一": "1", "二": "2", "三": "3", "Ⅰ": "1", "Ⅱ": "2", "Ⅲ": "3", "I": "1", "II": "2", "III": "3"}.get(volume, volume)
        if vol not in {"1", "2", "3"}:
            return None
        series = "national_" + vol
    else:
        series = re.sub(r"高考|数学|卷", "", name)
    track = name_match["track"] or ""
    if track:
        series += "_" + ("文" if "文" in track else "理")
    return {"key": f"{year}:{series}", "series": series, "title": f"{year}年{name}{track}",
            "year": year, "number": number}


def _reference_profiles(db):
    # Only compact scalar metadata is scanned, with a defensive upper bound.
    rows = (db.query(Question.id, Question.source, Question.question_type, Question.difficulty)
            .filter(Question.source.like("20%"), Question.source.contains("卷"), func.length(Question.source) <= 100)
            .order_by(Question.source.desc(), Question.id.desc()).limit(MAX_REFERENCE_ROWS).all())
    groups = {}
    for row in rows:
        source = parse_gaokao_source(row.source)
        if source is None:
            continue
        group = groups.setdefault(source["key"], {**source, "rows": [], "numbers": set(), "duplicates": False})
        if source["number"] is not None:
            if source["number"] in group["numbers"]:
                group["duplicates"] = True
                continue
            group["numbers"].add(source["number"])
        group["rows"].append((row.id, row.question_type, row.difficulty, source["number"]))
    years = sorted({item["year"] for item in groups.values()}, reverse=True)[:3]
    profiles = []
    for item in groups.values():
        if item["year"] not in years:
            continue
        numbers = item["numbers"]
        # Broad source labels on scattered exercises must not pollute a numbered
        # paper imported with precise per-question provenance.
        if numbers:
            item["rows"] = [row for row in item["rows"] if row[3] is not None]
        largest = max(numbers, default=0)
        complete = (largest in {19, 22, 23} and numbers == set(range(1, largest+1))
                    and len(item["rows"]) == largest and not item["duplicates"])
        item["_ids"] = [row[0] for row in sorted(item["rows"], key=lambda row: (row[3] or 100, row[0]))]
        item["question_count"] = len(item["rows"])
        item["type_counts"] = dict(Counter(row[1] for row in item["rows"]))
        item["difficulty_labels"] = dict(Counter(row[2] or "未标注" for row in item["rows"]))
        item["complete"] = complete
        item["completeness_note"] = ("库内题号连续且数量符合常见整卷；来源未经外部核验。" if complete
            else "库内仅有部分题目或题号不完整，题型比例仅供观察，不作为整卷配额。")
        item["main_knowledge_counts"] = []
        profiles.append(item)
    profiles.sort(key=lambda item: (-item["year"], not item["complete"], item["series"]))
    profiles = profiles[:24]
    ids = [qid for item in profiles for qid in item["_ids"]]
    knowledge_by_id = {}
    if ids:
        labels = (db.query(QuestionKnowledgePoint.question_id, KnowledgePoint.code, KnowledgePoint.name)
                  .join(KnowledgePoint, KnowledgePoint.code == QuestionKnowledgePoint.point_code)
                  .filter(QuestionKnowledgePoint.question_id.in_(ids), QuestionKnowledgePoint.role == "main").all())
        for qid, code, name in labels:
            knowledge_by_id.setdefault(qid, []).append((code, name))
    for item in profiles:
        by_id = {row[0]: row for row in item["rows"]}
        item["slots"] = [
            {"number": by_id[qid][3], "question_type": by_id[qid][1],
             "difficulty_label": by_id[qid][2] or "未标注",
             "main_knowledge_points": [{"code": code, "name": name}
                                        for code, name in knowledge_by_id.get(qid, [])[:12]]}
            for qid in item["_ids"]
        ]
        points = Counter(point for qid in item["_ids"] for point in knowledge_by_id.get(qid, []))
        item["main_knowledge_counts"] = [{"code": code, "name": name, "count": count}
                                         for (code, name), count in points.most_common(20)]
    return profiles


def _public_profile(item):
    keys = ("key", "series", "title", "year", "question_count", "type_counts", "difficulty_labels",
            "complete", "completeness_note", "main_knowledge_counts", "slots")
    return {key: item[key] for key in keys}


def list_reference_exams(db):
    return [_public_profile(item) for item in _reference_profiles(db)]


def build_reference_context(db, reference_key=None):
    if reference_key == "none":
        return {"enabled": False, "reference_key": "none", "references": [], "warnings": []}
    if reference_key is not None and (not isinstance(reference_key, str) or len(reference_key) > 100):
        raise ValueError("参考卷标识无效。")
    profiles = _reference_profiles(db)
    if reference_key not in {None, "", "auto"}:
        selected = next((item for item in profiles if item["key"] == reference_key), None)
        if selected is None:
            raise ValueError("参考卷已不存在或不在最近三年收录范围内，请刷新参考卷列表。")
    else:
        selected = next((item for item in profiles if item["complete"]), profiles[0] if profiles else None)
    if selected is None:
        return {"enabled": True, "reference_key": "auto", "references": [],
                "warnings": ["题库中未找到可识别的近年高考卷来源，本次仅按教师要求选题。"]}
    related = [selected]
    if selected["complete"]:
        related += [item for item in profiles if item["complete"] and item["series"] == selected["series"]
                    and item["type_counts"] == selected["type_counts"] and item["year"] < selected["year"]][:2]
    context = []
    for item in related:
        # Spread at most five examples across the paper, including its last task.
        ids = item["_ids"]
        sample_ids = list(dict.fromkeys(ids[round(index * (len(ids)-1)/4)] for index in range(5))) if ids else []
        rows = (db.query(Question.id, Question.content, Question.question_type, Question.source)
                .filter(Question.id.in_(sample_ids)).all())
        by_id = {row.id: row for row in rows}
        profile = _public_profile(item)
        profile["samples"] = [{"id": qid, "question_type": by_id[qid].question_type,
                               "source": by_id[qid].source,
                               "stem_excerpt": strip_source_attribution_comment(by_id[qid].content or "")[:1200],
                               "excerpt_truncated": len(strip_source_attribution_comment(by_id[qid].content or "")) > 1200}
                              for qid in sample_ids if qid in by_id]
        context.append(profile)
    warnings = []
    if any(not item["complete"] for item in related):
        warnings.append("部分参考卷收录不完整，只参考可见设问与考点，不套用其题型比例。")
    return {"enabled": True, "reference_key": selected["key"], "references": context, "warnings": warnings}


def _topic_terms(topics):
    return list(dict.fromkeys(term for topic in topics for term in _TOPIC_ALIASES.get(topic, (topic,))))


def _matches(column, terms):
    return or_(*(column.contains(term, autoescape=True) for term in terms))


def _main_point_match(terms):
    # The small knowledge catalog is searched once per statement. The existing
    # point/role index supplies matching IDs without loading those questions.
    main_ids = (select(QuestionKnowledgePoint.question_id)
                .join(KnowledgePoint, KnowledgePoint.code == QuestionKnowledgePoint.point_code)
                .where(QuestionKnowledgePoint.role == "main", _matches(KnowledgePoint.name, terms)))
    return Question.id.in_(main_ids)


def _main_code_match(codes):
    return Question.id.in_(select(QuestionKnowledgePoint.question_id).where(
        QuestionKnowledgePoint.role == "main", QuestionKnowledgePoint.point_code.in_(codes)))


def _visible_stem():
    end = func.instr(Question.content, SOURCE_ATTRIBUTION_SUFFIX)
    return case(((Question.content.startswith(SOURCE_ATTRIBUTION_PREFIX)) & (end > 0),
                 func.substr(Question.content, end + len(SOURCE_ATTRIBUTION_SUFFIX))),
                else_=Question.content)


def _topic_filter(topics, *, exclude=False):
    fine = [topic for topic in topics if isinstance(topic, FineTopic)]
    if fine:
        matches = []
        codes = {code for topic in fine for code in topic.codes}
        if codes:
            matches.append(_main_code_match(sorted(codes)))
        for topic in fine:
            # A generic mention of 函数 or 单调性 alone cannot establish the
            # compound target 指数函数的单调性, even in an unannotated problem.
            matches.append(and_(*(or_(_matches(Question.category_knowledge, group),
                                      _matches(Question.tags, group),
                                      *(literal_text_match(_visible_stem(), term, mask_image_targets=True)
                                        for term in group)) for group in topic.groups)))
        plain = _topic_filter([topic for topic in topics if not isinstance(topic, FineTopic)], exclude=exclude)
        if plain is not None:
            matches.append(plain)
        return or_(*matches)
    terms = _topic_terms(topics)
    if not terms:
        return None
    chapter = _matches(Question.category_chapter, terms)
    if exclude:
        # A broad chapter such as "函数与导数" also contains lessons which
        # do not examine derivatives. Use it only when finer evidence is absent.
        chapter = (chapter & (func.coalesce(Question.category_knowledge, "") == "")
                   & ~Question.knowledge_points.any(QuestionKnowledgePoint.role == "main"))
    return or_(_main_point_match(terms), chapter,
               _matches(Question.category_knowledge, terms), _matches(Question.tags, terms),
               *(literal_text_match(_visible_stem(), term, mask_image_targets=True) for term in terms))


def apply_selection_exclusions(query, request):
    excluded = _topic_filter(request.get("excluded_topics", ()), exclude=True)
    if excluded is not None:
        query = query.filter(excluded.is_not(True))
    scope = request.get("usage_scope")
    if scope == "unused":
        query = query.filter(func.coalesce(Question.usage_count, 0) == 0)
    elif scope == "used":
        query = query.filter(Question.usage_count > 0)
    return query


def _topic_rank_sql(topics):
    fine = [topic for topic in topics if isinstance(topic, FineTopic)]
    if fine:
        preferred = {code for topic in fine for code in topic.preferred_codes}
        codes = {code for topic in fine for code in topic.codes}
        ranks = []
        if preferred:
            ranks.append((_main_code_match(sorted(preferred)), 6))
        if codes:
            ranks.append((_main_code_match(sorted(codes)), 5))
        fine_section = or_(*(and_(*(_matches(Question.category_knowledge, group) for group in topic.groups))
                              for topic in fine))
        ranks.append((fine_section, 3))
        plain = _topic_rank_sql([topic for topic in topics if not isinstance(topic, FineTopic)])
        return case(*ranks, else_=plain if plain is not None else 0)
    terms = _topic_terms(topics)
    if terms:
        return case((_main_point_match(terms), 4), (_matches(Question.category_knowledge, terms), 3),
                    (_matches(Question.tags, terms), 2), (_matches(Question.category_chapter, terms), 1),
                    else_=0)
    return None


_EMPTY_EVIDENCE = ("", "待补充", "暂无", "暂无答案", "暂无解析")
_EMPTY_SOURCE_OR_REVIEW = (*_EMPTY_EVIDENCE, "未知", "无")


def _present(column, empty_values):
    return func.coalesce(func.trim(column, " \t\n\r\u3000"), "").notin_(empty_values)


def candidate_ordering(topics=(), review=False):
    tier = _topic_rank_sql(topics)
    usage = func.coalesce(Question.usage_count, 0)
    order = [tier.desc()] if tier is not None else []
    codes = {code for topic in topics if isinstance(topic, FineTopic) for code in topic.codes}
    if codes:
        unrelated = Question.knowledge_points.any(and_(QuestionKnowledgePoint.role == "main",
                                                       ~QuestionKnowledgePoint.point_code.in_(sorted(codes))))
        order.append(unrelated.asc())
    return (*order, (usage > 0).desc() if review else (usage > 0).asc(),
            _present(Question.answer_markdown, _EMPTY_EVIDENCE).desc(),
            _present(Question.review, _EMPTY_SOURCE_OR_REVIEW).desc(),
            _present(Question.source, _EMPTY_SOURCE_OR_REVIEW).desc(),
            usage.desc() if review else usage.asc(), Question.id.desc())


def usable_candidate_filter():
    # trim's default in SQLite is only an ASCII space.
    return or_(func.trim(Question.content, " \t\n\r\u3000") != "",
               Question._image_paths.notin_(("", "[]", "null")),
               func.trim(Question.tikz_code, " \t\n\r") != "")


def _images(question):
    paths = getattr(question, "image_paths", None)
    if isinstance(paths, str):
        try:
            paths = json.loads(paths)
        except (TypeError, ValueError):
            return []
    return [item for item in paths if isinstance(item, str) and item.strip()] if isinstance(paths, list) else []


def has_question_material(question):
    return bool(strip_source_attribution_comment(question.content or "").strip()
                or _images(question) or (getattr(question, "tikz_code", "") or "").strip())


_LITERAL_MATERIAL = re.compile(
    r"`|~~~|!\[|\]\(|https?://|[<>][A-Za-z!/][^>\n]*>|"
    r"\\(?:verb\*?|url|path|href|includegraphics|texttt|detokenize|lstinline)\b|"
    r"\\begin\{(?:tikzpicture|verbatim\*?|lstlisting|minted)\}|(?:^|\n) {4}\S", re.I)
_SIMPLE_TEX_COMMANDS = {"frac", "dfrac", "tfrac", "sqrt", "left", "right", "sin", "cos", "tan", "ln", "log"}


def _material_text(content):
    # Keep literal examples, author-supplied assets and unrecognized TeX
    # untouched. Never rewrite the source or substitute an image placeholder.
    if _LITERAL_MATERIAL.search(content):
        return (("literal", content),)
    from mathbank.word_math import iter_word_math_spans

    def prose(value):
        value = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", value)
        return re.sub(r"\s+", " ", value).strip()

    parts, previous = [], 0
    for span in iter_word_math_spans(content):
        if span.issue or span.block or content.startswith(r"\begin", span.start):
            continue
        start, end = span.start, span.end
        if start > previous and content[start-1:start] == "“" and content[end:end+1] == "”":
            start, end = start - 1, end + 1
        parts.append(("prose", prose(content[previous:start])))
        math = span.latex
        if (set(re.findall(r"\\([a-zA-Z@]+)", math)) <= _SIMPLE_TEX_COMMANDS
                and not re.search(r"[%#&~`]|\\[^a-zA-Z]", math)):
            # Only braces around one script token are optional. In particular
            # a^{12}, a^12, intervals, primes and the order of operands differ.
            math = re.sub(r"([_^])\{([a-zA-Z0-9])\}", r"\1\2", math)
            math = re.sub(r"[ \t]*([+\-=^_])\s*", r"\1", math).strip()
        parts.append(("display" if span.display else "inline", math))
        previous = end
    parts.append(("prose", prose(content[previous:])))
    return tuple(parts)


def _content_key(question):
    content = strip_source_attribution_comment(question.content or "")
    assets = {"images": _images(question), "tikz": getattr(question, "tikz_code", "") or ""}
    material = json.dumps((_material_text(content), assets), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def excluded_content_keys(db, excluded_ids):
    """Read just the material identity of existing cart IDs, including legacy figures."""
    if not excluded_ids:
        return set()
    rows = db.query(Question.content, Question._image_paths.label("image_paths"), Question.tikz_code)
    return {_content_key(row) for row in rows.filter(Question.id.in_(excluded_ids)).yield_per(100)}


_CHOICE_START = re.compile(
    r"\\begin\{choices\}|\\begin\{enumerate\}\s*\[[^\]\n]*(?:\\Alph\b|A\.)[^\]\n]*\]|"
    r"(?m:^[ \t]*[（(]?[AＡ][)）.．、][ \t]*)")
_CHOICE_ITEM = re.compile(r"\\item\b|(?m:^[ \t]*[（(]?[A-DＡ-Ｄ][)）.．、][ \t]*)")


def _comparison_choices(content):
    # Four orderings of the same quantities express a comparison even when
    # the leading question merely says "则（ ）". Solution intervals differ.
    options = _CHOICE_ITEM.split(content)
    orders = set()
    for value in options[1:5]:
        value = value.split(r"\end{", 1)[0]
        value = re.sub(r"[\s$(){}\\.。]", "", value)
        operands = re.split(r"[<>＜＞]", value)
        if len(operands) < 3 or any(not re.fullmatch(r"[a-zA-Z][a-zA-Z_0-9]*", part) for part in operands):
            continue
        orders.add(tuple(operands))
    return len(orders) >= 3 and len({tuple(sorted(order)) for order in orders}) == 1


def _task_evidence(question, topics):
    content = strip_source_attribution_comment(question.content or "")
    choices = list(_CHOICE_START.finditer(content))
    bundled = question.question_type == "single_choice" and len(choices) > 1
    actions = {action for topic in topics if isinstance(topic, FineTopic) for action in topic.actions}
    if not actions:
        return bundled, []
    stem = content[:choices[0].start()] if choices else content
    # Examine the question clause; an assumption such as "已知 f 是增函数"
    # is not a request to decide monotonicity.
    ask = re.split(r"[。；]|则|那么", stem.rstrip("。.\n"))[-1][-190:]
    evidence = []
    if "比较大小" in actions and (re.search(r"(?:比较|判断).{0,75}大小|大小(?:关系|顺序|次序)(?:是|为|正确|如何)", ask, re.S)
                           or (choices and _comparison_choices(content[choices[0].start():]))):
        evidence.append("设问要求比较大小")
    if ("判断增减" in actions and re.search(r"(?:下列|以下|判断|判定|满足).{0,100}(?:单调|增函数|减函数)|"
            r"(?:递增|递减|增函数|减函数)(?:函数)?(?:的)?(?:是|有|为)", ask, re.S)):
        evidence.append("设问要求判断增减")
    if ("判断奇偶性" in actions and re.search(r"(?:下列|以下|判断|判定|证明|具有).{0,90}(?:奇偶性|奇函数|偶函数)|"
            r"(?:奇函数|偶函数)(?:的)?(?:是|有|为)", ask, re.S)):
        evidence.append("设问要求判断奇偶性")
    return bundled, evidence


def _family(question):
    # A known association or figures/wording differing only by numbers is a
    # diversity hint. Such variants are eligible once other families are used.
    group = getattr(question, "association_group_id", "")
    if group:
        return ("association", group)
    material = strip_source_attribution_comment(question.content or "")
    options = _CHOICE_START.search(material)
    lead = material[:options.start()] if options else material
    stem = re.sub(r"[0-9]+", "#", re.sub(r"\s+", "", lead))
    if options:
        stem = re.sub(r"(?:\\q?quad|[()（）.。?？：:])+$", "", stem)
        if len(stem) < 6:
            stem = material

    return ("wording", stem, tuple(_images(question)), getattr(question, "tikz_code", "") or "")


def collect_candidates(query, limit=5, excluded_ids=(), topics=(), review=False, type_counts=None, excluded_keys=()):
    """Rank bounded scalar windows, then hydrate at most 120 complete ORM graphs."""
    if excluded_ids:
        query = query.filter(~Question.id.in_(excluded_ids))
    query = query.filter(usable_candidate_filter())
    topic_filter = _topic_filter(topics)
    if topic_filter is not None:
        query = query.filter(topic_filter)
    projected = query.enable_eagerloads(False).with_entities(
        Question.id, Question.question_type, Question.content, Question._image_paths.label("image_paths"),
        Question.tikz_code, Question.association_group_id)
    kinds = list(type_counts or {})
    if not kinds:
        kinds = [row[0] for row in projected.with_entities(Question.question_type)
                 .distinct().order_by(Question.question_type).limit(12).all()]
    if not kinds:
        return []
    weights = {kind: max(1, (type_counts or {}).get(kind, 1)) for kind in kinds}
    weight_total = sum(weights.values())
    budgets = {kind: MAX_CANDIDATES * weights[kind] // weight_total for kind in kinds}
    remainder = MAX_CANDIDATES - sum(budgets.values())
    ranked_remainders = sorted(kinds, key=lambda kind: -(MAX_CANDIDATES * weights[kind] % weight_total))
    for kind in ranked_remainders[:remainder]:
        budgets[kind] += 1

    ids, seen_keys, seen_ids, used = [], set(), set(), Counter()

    def admit(rows, count, *, respect_type_budget=False):
        limit_ids = len(ids) + count
        for row in rows:
            if len(ids) >= limit_ids:
                break
            if row.id in seen_ids or (respect_type_budget and used[row.question_type] >= budgets.get(row.question_type, 0)):
                continue
            if not has_question_material(row):
                continue
            key = _content_key(row)
            # Different imports may classify the same stem differently; retain
            # those distinct edges until final type-quota assignment.
            identity = (row.question_type, key)
            if key in excluded_keys or identity in seen_keys:
                continue
            seen_keys.add(identity)
            seen_ids.add(row.id)
            ids.append(row.id)
            used[row.question_type] += 1

    ordering = candidate_ordering(topics, review)
    if len(topics) > 1:
        # Reserve part of the pool per explicit theme so that a large recent
        # import under one theme cannot crowd out an older, smaller theme.
        per_topic = max(1, MAX_CANDIDATES // (2 * len(topics)))
        for topic in topics:
            focused = projected.filter(_topic_filter([topic]), Question.question_type.in_(kinds))
            rows = focused.order_by(*candidate_ordering([topic], review)).limit(2 * per_topic).all()
            admit(rows, per_topic, respect_type_budget=True)

    for kind in kinds:
        slots = budgets[kind] - used[kind]
        if slots <= 0:
            continue
        category = projected.filter(Question.question_type == kind)
        recent = category.order_by(*ordering).limit(slots * 2).all()
        # For a bulk import of almost identical variants, peek at the other end
        # of the same ordering ties. Avoid this second read for mixed windows.
        if len(recent) == slots * 2 and len({_family(row) for row in recent}) < slots // 2 + 1:
            older = category.order_by(*ordering[:-1], Question.id.asc()).limit(slots).all()
            # Reserve a quarter for distinct families. Remaining slots may be
            # filled with legitimate numerical variants.
            admit(recent, slots - max(1, slots // 4))
            families = {_family(row) for row in recent if row.id in seen_ids}
            alternatives = []
            for row in [*recent, *older]:
                family = _family(row)
                if family not in families:
                    alternatives.append(row)
                    families.add(family)
            admit(alternatives, budgets[kind] - used[kind])
            admit([*recent, *older], budgets[kind] - used[kind])
        else:
            admit(recent, slots)
    remaining = MAX_CANDIDATES - len(ids)
    if remaining:
        supplement = projected.filter(~Question.id.in_(ids)) if ids else projected
        if type_counts:
            supplement = supplement.filter(Question.question_type.in_(kinds))
        admit(supplement.order_by(*ordering).limit(remaining * 2).all(), remaining)
    if not ids:
        return []
    by_id = {q.id: q for q in query.filter(Question.id.in_(ids)).all()}
    return [by_id[qid] for qid in ids if qid in by_id]


def _question_topic_matches(question, topics):
    main_points = [row for row in getattr(question, "knowledge_points", ()) if row.role == "main" and row.point]
    points = [row.point.name for row in main_points]
    codes = {row.point_code for row in main_points}
    fields = [("主考点", points), ("教材小节", [question.category_knowledge]),
              ("题目标签", [question.tags]), ("教材章节", [question.category_chapter]),
              ("题干", [searchable_question_text(strip_source_attribution_comment(question.content or ""))])]
    matched = {}
    for topic in topics:
        if isinstance(topic, FineTopic):
            name = topic_label(topic)
            if codes.intersection(topic.preferred_codes):
                matched[name] = 7, "主考点"
            elif codes.intersection(topic.codes):
                matched[name] = 6, "主考点"
            else:
                for field, values in [fields[1], fields[2], fields[-1]]:
                    if any(all(any(term.casefold() in (value or "").casefold() for term in group)
                               for group in topic.groups) for value in values):
                        matched[name] = {"教材小节": 4, "题目标签": 3, "题干": 1}[field], field
                        break
            continue
        terms = _topic_terms([topic])
        for index, (label, values) in enumerate(fields):
            if any(term in (value or "") for term in terms for value in values):
                matched[topic] = len(fields) - index, label
                break
    return matched


def candidate_quality_signals(question, topics=()):
    """Display stored evidence only; a filled field is not a verified answer."""
    def present(name):
        value = (getattr(question, name, "") or "").strip()
        empty_values = _EMPTY_EVIDENCE if name == "answer_markdown" else _EMPTY_SOURCE_OR_REVIEW
        return value not in empty_values
    answer, source, review = present("answer_markdown"), present("source"), present("review")
    matches = _question_topic_matches(question, topics) if topics else {}
    signals = [label for flag, label in [(answer, "有答案或解析"), (review, "有教师评析"), (source, "有来源标注")] if flag]
    _, task_evidence = _task_evidence(question, topics) if topics else (False, [])
    signals.extend(task_evidence)
    return {"signals": signals, "topic_evidence": [f"{label}命中“{topic}”" for topic, (_, label) in matches.items()],
            "has_answer": answer, "has_source": source, "has_review": review}


def fit_type_counts(candidates, preferred_ids, type_counts):
    """Recover feasible type slots when a duplicate stem qualifies for two types."""
    from mathbank.paper_blueprint import allocate_blueprint

    by_kind = {kind: set() for kind in type_counts}
    for q in candidates:
        if q.question_type in by_kind and has_question_material(q):
            by_kind[q.question_type].add(q.id)
    rows = [{"count": count} for count in type_counts.values()]
    preferred = [qid for qid in preferred_ids if type(qid) is int]
    order = list(dict.fromkeys([*preferred, *(q.id for q in candidates)]))
    selected, _ = allocate_blueprint(rows, list(by_kind.values()), candidates, order)
    rank = {qid: index for index, qid in enumerate(order)}
    return sorted(selected, key=lambda q: rank[q.id])


def select_local_candidates(candidates, limit, topics=(), review=False, type_counts=None):
    """Prefer direct relevance, then choose useful, varied material within ties."""
    facts = {}
    topic_codes = {code for topic in topics if isinstance(topic, FineTopic) for code in topic.codes}
    for q in candidates:
        if not has_question_material(q):
            continue
        matches = _question_topic_matches(q, topics) if topics else {}
        quality = candidate_quality_signals(q)
        points = {row.point_code for row in getattr(q, "knowledge_points", ()) if row.role == "main"}
        if not points and getattr(q, "category_knowledge", None):
            points = {("section", q.category_knowledge)}
        focused = len(points & topic_codes) / len(points) if points and topic_codes else 0
        bundled, asked = _task_evidence(q, topics)
        facts[q.id] = (matches, quality, points, _family(q), _content_key(q), focused, bundled, bool(asked))
    selected, used_types, seen_keys = [], Counter(), set()
    covered_topics, covered_points, used_families = set(), set(), Counter()
    remaining = [q for q in candidates if q.id in facts]

    def rank(q):
        matches, material, points, family, _, focused, bundled, asked = facts[q.id]
        usage = q.usage_count or 0
        tier = max((tier for tier, _ in matches.values()), default=0)
        uncovered = matches.keys() - covered_topics
        useful_points = points & topic_codes if topic_codes else points
        return (tier >= 4, bool(uncovered), not bundled, focused, asked, tier, bool(usage) if review else not usage,
                len(uncovered), material["has_answer"], -used_families[family], len(useful_points - covered_points),
                material["has_review"], material["has_source"], usage if review else -usage, q.id)

    while remaining and len(selected) < limit:
        eligible = [q for q in remaining if facts[q.id][4] not in seen_keys
                    and (not type_counts or used_types[q.question_type] < type_counts.get(q.question_type, 0))]
        if not eligible:
            break
        q = max(eligible, key=rank)
        matches, _, points, family, key, *_ = facts[q.id]
        selected.append(q)
        remaining.remove(q)
        seen_keys.add(key)
        covered_topics.update(matches)
        covered_points.update(points)
        used_families[family] += 1
        used_types[q.question_type] += 1
    if type_counts and len(selected) < min(sum(type_counts.values()), limit):
        order = [q.id for q in selected] + [q.id for q in sorted(remaining, key=rank, reverse=True)]
        return fit_type_counts(candidates, order, type_counts)[:limit]
    return selected
