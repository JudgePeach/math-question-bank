"""Ground teachers' topic phrases in the current, local knowledge-point catalog."""
from dataclasses import dataclass
import json
import re

from mathbank.database import KnowledgePoint


@dataclass(frozen=True)
class FineTopic:
    label: str
    # Every group is required. Alternatives inside one group are equivalent
    # textual cues; e.g. 指数函数 AND (单调性 OR 单调递增 OR 单调递减).
    groups: tuple[tuple[str, ...], ...]
    codes: tuple[str, ...]
    preferred_codes: tuple[str, ...]
    actions: tuple[str, ...] = ()

    def __str__(self):
        return self.label


def topic_label(topic):
    return topic.label if isinstance(topic, FineTopic) else topic


def _norm(text):
    return re.sub(r"[\s的]", "", text).replace("图象", "图像").casefold()


# These are mathematical objects/properties, never library IDs or question
# ranks. Arbitrary full catalog names and aliases are recognized independently.
_OBJECTS = (
    "抽象函数", "复合函数", "分段函数", "一次函数", "二次函数", "幂函数", "指数函数", "对数函数",
    "三角函数", "正弦函数", "余弦函数", "正切函数", "函数", "等差数列", "等比数列", "数列",
    "椭圆", "双曲线", "抛物线", "圆锥曲线", "平面向量", "空间向量", "向量", "复数", "集合",
)
_FACETS = {
    "奇偶性": ("奇偶性", "奇函数", "偶函数"), "单调性": ("单调性", "单调递增", "单调递减", "增函数", "减函数"),
    "单调区间": ("单调区间",), "比较大小": ("比较大小", "比大小", "大小比较"),
    "定义域": ("定义域",), "值域": ("值域",), "解析式": ("解析式",), "周期性": ("周期性", "最小正周期"),
    "对称性": ("对称性",), "零点": ("零点",), "最值": ("最值", "最大值", "最小值"), "极值": ("极值",),
    "交集": ("交集",), "并集": ("并集",), "补集": ("补集",), "子集": ("子集",),
    "诱导公式": ("诱导公式",), "正弦定理": ("正弦定理",), "余弦定理": ("余弦定理",),
    "标准方程": ("标准方程",), "离心率": ("离心率",), "渐近线": ("渐近线",),
    "通项公式": ("通项公式", "通项"), "前n项和": ("前n项和",), "数量积": ("数量积", "点积"),
    "基本不等式": ("基本不等式",), "条件概率": ("条件概率",), "独立性": ("独立性",),
}
_GENERIC = {"函数", "集合", "问题", "应用", "判断", "证明", "作图", "运算", "概念", "性质", "图像", "定义"}
_OBJECT_RE = re.compile("|".join(sorted(_OBJECTS, key=len, reverse=True)))
_NEGATION = re.compile(r"不要(?:用|练|考|涉及)?|不(?:考查|考察|考|练|选|用|使用|含|涉及)|排除|避开|(?:尚未|还未|还没|没有|未|没)(?:学|教|讲)(?:到|过)?")
_RESET = re.compile(r"[。；;，,！!？?\n]|但是|但要|只考|另考|重点考")


def _negative(text, start):
    clause = _RESET.split(text[:start])[-1]
    return bool(_NEGATION.search(clause))


def _catalog(db):
    rows = db.query(KnowledgePoint.code, KnowledgePoint.name, KnowledgePoint.original_name, KnowledgePoint._aliases)
    result = []
    for code, name, original, encoded in rows:
        try:
            aliases = json.loads(encoded or "[]")
        except (ValueError, TypeError):
            aliases = []
        labels = [name, original, *(aliases if isinstance(aliases, list) else [])]
        names = tuple(dict.fromkeys(_norm(label) for label in labels if isinstance(label, str) and label.strip()))
        result.append((code, names))
    return result


def refine_catalog_topics(db, prompt, request):
    """Enrich the parsed request in place. Only catalog metadata, never questions, is read."""
    if not prompt:
        return
    from mathbank.paper_selection import _TOPIC_ALIASES

    text = _norm(prompt)
    if "集合" in text:
        text = re.sub(r"交并补(?!集)|交并补集", "交集、并集、补集", text)
    catalog = _catalog(db)
    found = []
    objects = list(_OBJECT_RE.finditer(text))

    # First recognize full identifiers as teachers actually use them, including
    # custom point aliases. Keep the longest overlapping phrase per occurrence.
    labels = {name for _, names in catalog for name in names if 2 <= len(name) <= 100
              and name not in _GENERIC and name not in _TOPIC_ALIASES and name not in _OBJECTS}
    for name in sorted(labels, key=lambda value: (-len(value), value)):
        if name not in text:
            continue
        for match in re.finditer(re.escape(name), text):
            if not any(start <= match.start() and end >= match.end() for start, end, *_ in found):
                found.append((match.start(), match.end(), name, ((name,),)))
    exact = list(found)

    # Bind properties to the nearest explicit object. A second task in the
    # same instruction can inherit it ("指数函数的单调性，判断增减或比较大小").
    for facet, aliases in _FACETS.items():
        for alias in aliases:
            for match in re.finditer(re.escape(alias), text):
                start, end = match.span()
                enclosing = next((row for row in exact if row[0] <= start and row[1] >= end), None)
                preceding = [m for m in objects if m.end() <= start]
                obj = preceding[-1] if preceding else None
                if obj:
                    gap = text[obj.end():start]
                    if (len(gap) > 24 or re.search(r"[。；;！？!?\n]|另外|另考|此外", gap)
                            or re.fullmatch(r"(?:[、，,和与及或]|以及|还有|另考|并考)+", gap)
                            or _negative(text, obj.start()) != _negative(text, start)):
                        obj = None
                    elif gap and catalog and not any(any(obj[0] in name and any(term in name for term in aliases)
                                             for name in names) for _, names in catalog):
                        obj = None
                # Set operations intrinsically name the relevant object; real
                # point names such as "交集运算" need not repeat "集合".
                implicit = facet in {"交集", "并集", "补集", "子集"} and obj and obj[0] == "集合"
                label = facet
                groups = (aliases,)
                if obj and not implicit:
                    groups = ((obj[0],), aliases)
                    label = obj[0] + "的" + facet
                if enclosing:
                    # A complete, more specific catalog label takes precedence.
                    # For an exact synonym like 函数的奇偶性 use all same-topic
                    # points as well as that synonym's preferred point.
                    nested_object = obj and obj.start() < enclosing[0] and _norm(enclosing[2]) in _norm(label)
                    if not nested_object and _norm(enclosing[2]) not in {_norm(label), _norm(facet), _norm(alias)}:
                        continue
                    if enclosing in found:
                        found.remove(enclosing)
                found.append((obj.start() if obj and obj.end() == start else start, end, label, groups))

    # Also recognize an explicitly named, specific object without a property.
    for obj in objects:
        if (obj[0] not in _TOPIC_ALIASES
                and not any(start <= obj.start() and end >= obj.end() for start, end, *_ in found)
                and not any(row[3][0] == (obj[0],) for row in found)):
            found.append((obj.start(), obj.end(), obj[0], ((obj[0],),)))

    if not found:
        return
    result = {False: [], True: []}
    focus = re.search(r"重点(?:是|在|考查|考察)|只(?:练|考)|侧重", text)
    for position, end, label, groups in sorted(found, key=lambda row: (row[0], -(row[1]-row[0]))):
        if len(result[False]) + len(result[True]) >= 10:
            break
        negative = _negative(text, position)
        if focus and end <= focus.start() and any(start >= focus.end() for start, *_ in found):
            # Keep explicitly enumerated peers; suppress only an introductory
            # umbrella for a focused list, e.g. 集合运算，重点是交集、并集或补集.
            if (any(text[position:end] in _norm(other) for start, _, other, _ in found if start >= focus.end())
                    or re.search(r"(?:运算|性质|概念|应用|基础)$", label)):
                continue
        normalized_groups = [tuple(_norm(term) for term in group) for group in groups]
        codes, exact_codes = [], []
        for code, names in catalog:
            if any(all(any(term in name for term in group) for group in normalized_groups) for name in names):
                codes.append(code)
                if any(name.startswith(_norm(label)) for name in names):
                    exact_codes.append(code)
        actions = []
        if any(word in label for word in ("单调", "比较大小")):
            if any(alias in text for alias in _FACETS["比较大小"]):
                actions.append("比较大小")
            if re.search(r"判断(?:函数)?(?:增减|单调)|判断(?:递增|递减)", text):
                actions.append("判断增减")
        if "奇偶性" in label and re.search(r"判断|判定|证明", text):
            actions.append("判断奇偶性")
        topic = FineTopic(label, groups, tuple(codes), tuple(exact_codes), tuple(actions))
        if topic not in result[negative]:
            result[negative].append(topic)
    for negative, field in ((False, "topics"), (True, "excluded_topics")):
        kept = []
        for name in _TOPIC_ALIASES:
            spans = [match.span() for match in re.finditer(re.escape(_norm(name)), text)
                     if _negative(text, match.start()) == negative and not (
                         name == "函数" and any(m.start() < match.start() and match.end() <= m.end() for m in objects))]
            if any(not any(start <= a and b <= end for start, end, *_ in found) for a, b in spans):
                kept.append(name)
        request[field] = [*kept, *result[negative]]
