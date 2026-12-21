"""Compare two local problems without inferring a solution or changing a label."""

from dataclasses import dataclass
import re

from .knowledge_solution_context import _mask_material
from .paper_topic_intent import _FACETS, _OBJECT_RE
from .question_duplicates import extract_choices, normalize_math_text
from .source_comments import strip_source_attribution_comment
from .word_math import iter_word_math_spans


# Each entry names one operation, not a syllabus chapter. Alternatives here are
# different ways of describing that operation in an actual worked solution.
_METHODS = {
    "辅助角公式": r"辅助角(?:公式|法)|合一变形|(?:构造|引入|利用)辅助角",
    "二倍角公式": r"(?:二倍角|倍角)公式",
    "降幂公式": r"降幂(?:公式|法)?",
    "和差化积": r"和差化积", "积化和差": r"积化和差",
    "诱导公式": r"诱导公式", "正弦定理": r"正弦定理", "余弦定理": r"余弦定理",
    "弦化切": r"弦化切|化弦为切",
    "同角三角函数关系": r"同角三角函数(?:的)?(?:基本)?关系|平方同一关系",
    "换元": r"换元(?:法)?|(?:令|设)\s*\$?[tuv]\s*=\s*(?:\\(?:sin|cos|log|ln|sqrt)|[0-9a-z]\^)",
    "配方法": r"配方(?:法|得|可得|后|可知|，|为|成|有)|配成完全平方",
    "分离参数": r"分离(?:出)?参数|参(?:数)?变分离|参数分离",
    "构造函数": r"构造(?:辅助)?函数", "构造等比数列": r"构造(?:一个)?(?:新的?)?等比数列",
    "裂项相消": r"裂项(?:相消|求和|法)?", "错位相减": r"错位相减|错项相减",
    "倒序相加": r"倒序相加|倒序求和", "累加法": r"累加法|逐项相加",
    "累乘法": r"累乘法|逐项相乘", "数学归纳法": r"数学归纳法",
    "换底公式": r"换底(?:公式|法)?", "两边取对数": r"两边(?:同时|同)?取(?:自然)?对数",
    "基本不等式": r"基本不等式|均值不等式|算术几何平均不等式",
    "柯西不等式": r"柯西(?:[–\-—]施瓦茨)?不等式", "放缩法": r"放缩法|放缩得",
    "切线放缩": r"切线放缩|切线不等式", "零点存在定理": r"零点(?:的)?存在(?:性)?定理",
    "利用导数判单调性": r"(?:用|由|据|根据|利用)导数(?:的)?(?:正负|符号)|求导(?:数)?[^。；\n]{0,30}单调",
    "韦达定理": r"韦达(?:定理)?|根与系数的关系", "判别式": r"(?:根的)?判别式",
    "点差法": r"点差法|两式相减[^。；\n]{0,24}中点", "弦长公式": r"弦长公式",
    "空间法向量": r"(?:求|取|设|作|用|面)[^。；\n]{0,24}法向量",
    "等体积法": r"等体积(?:法|变换)?|体积相等法",
    "数量积坐标运算": r"数量积的?坐标(?:运算|表示|公式)|坐标法求数量积",
    "对立事件": r"对立事件", "全概率公式": r"全概率公式",
    "条件概率公式": r"条件概率公式", "插空法": r"插空法", "捆绑法": r"捆绑法",
    "二项式通项": r"二项式(?:展开式)?的?通项|展开式的?通项公式",
}
# Broad techniques need independent evidence that they serve a related task.
_BROAD = {"换元", "配方法", "构造函数", "判别式", "放缩法", "分离参数", "两边取对数", "数学归纳法"}
_PITFALLS = {
    "真数须为正": r"真数(?:的)?(?:取值|条件|范围|正值|为正|必须|应|需|要|大于|恒正|[>＞])",
    "对数底数的限制": r"底数[^。；\n]{0,18}(?:大于|小于|正数|为正|不等于|范围|取值|[<>]|\\ne)",
    "定义域限制": r"定义域", "换元后的取值范围": r"(?:换元后|新变量|换元时)[^。；\n]{0,20}(?:范围|取值|限制)",
    "分母不能为零": r"分母[^。；\n]{0,12}(?:不为|不能|非零|不等于|\\ne|≠)",
    "根号内非负": r"被开方数|根号下[^。；\n]{0,12}(?:非负|大于等于|不能为负)",
    "空集情形": r"(?<!非)空集|\\(?:varnothing|emptyset)\b|∅",
    "区间端点取舍": r"端点|开闭区间|开闭性|开闭括号",
    "取等条件": r"取等(?:号)?(?:的)?条件|等号(?:能否|是否|成立|取到)|能否取等",
    "象限与符号": r"象限|角的范围[^。；\n]{0,15}(?:正负|符号)",
    "平方后验根": r"增根|验根|平方[^。；\n]{0,12}(?:不等价|非等价)",
    "不等号方向": r"不等号(?:方向|要|需|变|反)|不等式(?:两边)?[^。；\n]{0,12}变号",
    "斜率不存在": r"斜率(?:可能)?不存在|无斜率",
    "首项单独检验": r"首项[^。；\n]{0,15}(?:单独|另|检验)|n\s*=\s*1\s*\$?(?:时|的情况|的情形)",
    "公比为 1": r"公比[^。；\n]{0,10}(?:为|等于|=)\s*\$?1(?!\d)",
}
_METHOD = re.compile("|".join(f"(?P<m{i}>{v})" for i, v in enumerate(_METHODS.values())))
_PITFALL = re.compile("|".join(f"(?P<p{i}>{v})" for i, v in enumerate(_PITFALLS.values())))
_WARNING = re.compile(r"易错|易漏|易误|误区|错因|漏解|错解|忽略|忽视|遗漏|漏掉|漏考|忘记|误以为|注意|警惕|切勿|别忘|不可漏")
_NEGATED = re.compile(r"(?:不必|不宜|不应|不能|不可|不用|不适合|不需要|无需|无须|未用|没用|不是|并非|误用|错用|避免|假如|若用|不涉及)[^，,；。！？\n]{0,16}$")
_RISK_CONTEXT = re.compile(r"误以为|易错|错解|错误|误区|误把|误将|不要用")
_TOKEN = re.compile(r"\\[A-Za-z]+|\d+(?:\.\d+)?|[a-zA-Z]|[\u3400-\u9fff]|[+/<>=^_*−\-|!∈∩∪]")
_FAMILY = {"三角函数": r"\\(?:sin|cos|tan|cot)\b|正弦|余弦|正切|三角函数",
           "对数": r"\\(?:log|ln|lg)\b|对数", "根式": r"\\sqrt\b|根式",
           "集合": r"\\(?:cap|cup|subset|in|complement)\b|集合|[∈∩∪]",
           "数列": r"数列|[aSb]_?\{?n\b", "向量": r"向量|\\(?:vec|overrightarrow)\b"}
_FIELDS = ("answer_markdown", "review")
_SCAN = 6000


def _quote_window(text, match):
    """Keep the actual sentence, moving long excerpt boundaries off formulas."""
    start, end = 0, len(text)
    if end > 150:
        start, end = max(0, match.start() - 40), min(end, match.end() + 60)
    for span in iter_word_math_spans(text):
        if span.start < start < span.end:
            start = span.end if span.end <= match.start() else span.start
        if span.start < end < span.end:
            end = span.start if span.start >= match.end() else span.end
        if span.issue and span.start < end and span.end > start:
            return ""
    return text[start:end].strip() if end - start <= 200 else ""


def _clues(question):
    methods, pitfalls = {}, {}
    for field in _FIELDS:
        raw = (getattr(question, field) or "")[:_SCAN]
        if not raw:
            continue
        visible = _mask_material(raw)
        for line in re.finditer(r"[^。；！？\n]+", visible):
            text = line[0]
            for kind, pattern, labels, bucket in (
                ("method", _METHOD, tuple(_METHODS), methods),
                ("pitfall", _PITFALL, tuple(_PITFALLS), pitfalls),
            ):
                if kind == "pitfall" and not _WARNING.search(text):
                    continue
                for match in pattern.finditer(text):
                    before = text[max(0, match.start()-24):match.start()]
                    if kind == "method" and (_NEGATED.search(before) or _RISK_CONTEXT.search(before)
                                             or _WARNING.search(before)):
                        continue
                    if kind == "pitfall" and re.search(r"无需考虑|不涉及|不必考虑|不存在.*问题", before):
                        continue
                    label = labels[int(match.lastgroup[1:])]
                    if label in bucket:
                        continue
                    quote = _quote_window(text, match)
                    if not quote or quote not in raw or (kind == "pitfall" and not _WARNING.search(quote)):
                        continue
                    bucket[label] = {"field": field, "quote": quote, "term": match[0]}
    return methods, pitfalls


@dataclass
class Profile:
    methods: dict
    pitfalls: dict
    main: dict
    auxiliary: dict
    families: set
    tasks: set
    shape: tuple
    grams: set


def profile(question):
    methods, pitfalls = _clues(question)
    main, auxiliary = {}, {}
    for row in question.knowledge_points:
        dest = main if row.role == "main" else auxiliary
        dest[row.point_code] = row.point.name
    content = strip_source_attribution_comment(question.content or "")
    stem, _ = extract_choices(content[:_SCAN])
    stem = normalize_math_text(_mask_material(stem))
    families = {name for name, pattern in _FAMILY.items() if re.search(pattern, stem)}
    families.update(obj for obj in _OBJECT_RE.findall(stem) if obj != "函数")
    tasks = {task for task, terms in _FACETS.items() if any(word in stem for word in terms)}
    for operation, task in ((r"\cap", "交集"), (r"\cup", "并集"), (r"\subset", "子集")):
        if operation in stem:
            tasks.add(task)
    # Retain function names, operators and powers. A coefficient change is
    # useful for retrieval but is never a duplicate or an assertion of equivalence.
    tokens = _TOKEN.findall(stem)
    shape = tuple("#" if token[0].isdigit() and (not i or tokens[i-1] != "^") else token
                  for i, token in enumerate(tokens))
    grams = set(zip(shape, shape[1:], shape[2:]))
    return Profile(methods, pitfalls, main, auxiliary, families, tasks, shape, grams)


def compare(seed, other, *, linked=False):
    """Give only inspectable reasons. Ranking weights are not probabilities."""
    primary = sorted(seed.main.keys() & other.main.keys())
    auxiliary = sorted(seed.auxiliary.keys() & other.auxiliary.keys())
    tasks = seed.tasks & other.tasks
    different_task = bool(seed.tasks and other.tasks and not tasks)
    family = seed.families & other.families
    conflict = bool(seed.families and other.families and not family)
    shared = len(seed.grams & other.grams)
    similarity = 2 * shared / max(1, len(seed.grams) + len(other.grams))
    # A common instruction such as “如图，求阴影部分面积” says nothing
    # about the figures. Require a mathematical anchor, not just boilerplate.
    anchored = primary or family or tasks or any(
        token.startswith("\\") or token in {"+", "-", "=", "^", "<", ">", "/"}
        for token in set(seed.shape) & set(other.shape))
    shape_match = len(seed.shape) >= 5 and seed.shape == other.shape
    close = bool(anchored and not conflict and not different_task and (
        shape_match or (shared >= 6 and similarity >= .72)))
    context = not conflict and (primary or family or close or (tasks and similarity >= .32))
    reasons = []
    if linked:
        reasons.append({"kind": "linked", "label": "库内已关联"})
    for kind, a, b in (("pitfall", seed.pitfalls, other.pitfalls), ("method", seed.methods, other.methods)):
        matches = sorted(a.keys() & b.keys(), key=lambda label: (label in _BROAD, label))
        for label in matches:
            if kind == "method" and label in _BROAD and (not context or different_task):
                continue
            if kind == "pitfall" and label in {"定义域限制", "区间端点取舍"} and not context:
                continue
            reasons.append({"kind": kind, "label": label, "seed": a[label], "candidate": b[label]})
            break
    if close:
        reasons.append({"kind": "structure", "label": "题干结构相近"})
    if primary and auxiliary and not conflict and not different_task:
        reasons.append({"kind": "points", "label": "共同辅助考点 · " + seed.auxiliary[auxiliary[0]]})
    kinds = {item["kind"] for item in reasons}
    score = (100 * linked + 32 * ("pitfall" in kinds) + 36 * ("method" in kinds)
             + 20 * bool(close) + 12 * bool(auxiliary) + min(2, len(primary)) * 10
             + 5 * bool(tasks) + 3 * bool(family) + 12 * similarity)
    return score, {"reasons": reasons, "common_points": [seed.main[key] for key in primary[:3]]}


def _verified_quote(value, item, kind):
    if not isinstance(value, dict):
        return None
    field, quote = value.get("field"), value.get("quote")
    if (field not in (("stem",) if kind == "structure" else _FIELDS)
            or not isinstance(quote, str) or not 6 <= len(quote.strip()) <= 150):
        return None
    if (quote not in item[field] or quote not in _mask_material(item[field])
            or any(span.issue for span in iter_word_math_spans(quote))):
        return None
    if kind == "pitfall" and not _WARNING.search(quote):
        return None
    if kind == "method" and (_RISK_CONTEXT.search(quote) or _NEGATED.search(quote)):
        return None
    return {"field": field, "quote": quote}


def verified_matches(body, items):
    """Reject unverifiable claims independently. Never trust returned question bodies."""
    from .pdf_vision_request import completion_content
    from .source_review_results import parse_review_response

    parsed = parse_review_response(completion_content(body, "变式对照", max_chars=16000))
    rows = parsed.get("matches") if isinstance(parsed, dict) else None
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError("无效的对照结果")
    candidates = {item["id"]: item for item in items[1:]}
    matches = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        qid, kind = row.get("id"), row.get("kind")
        label, change = row.get("label"), row.get("change")
        if (type(qid) is not int or qid not in candidates or qid in matches
                or kind not in ("method", "pitfall", "structure")
                or not isinstance(label, str) or not 4 <= len(label.strip()) <= 80
                or not isinstance(change, str) or not 4 <= len(change.strip()) <= 150):
            continue
        left = _verified_quote(row.get("seed"), items[0], kind)
        right = _verified_quote(row.get("candidate"), candidates[qid], kind)
        if left and right:
            matches[qid] = {"kind": kind, "label": label, "change": change, "seed": left, "candidate": right}
    if rows and not matches:
        raise ValueError("没有可核对的成对引文")
    return matches
