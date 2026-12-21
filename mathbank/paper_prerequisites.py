"""Explicit curriculum limits visible in a question's stem and choices."""

from decimal import Decimal
import re

from sqlalchemy import case, func, or_

from mathbank.word_math import mask_word_math_literals


SQLITE_PREREQUISITE_FUNCTION = "mathbank_excluded_prerequisite"
_FAMILIES = {"指数函数": 1, "对数函数": 2, "三角函数": 4}
# The abbreviated pair “指数、对数” occurs in lists. An individual trig
# function or a named theorem is a narrower teacher request than the family.
_ALIASES = {"指数函数": "指数函数", "指数": "指数函数", "对数函数": "对数函数", "对数": "对数函数",
            "三角函数": "三角函数"}
_FAMILY = "(?:" + "|".join(sorted(_ALIASES, key=len, reverse=True)) + ")"
_FAMILY_TOKEN = re.compile(_FAMILY)
_LIST = _FAMILY + r"(?:(?:[、，,和与及或/]|以及|还有)+" + _FAMILY + ")*"
_NOT_TAUGHT = r"(?:尚未|还未|尚没|还没(?:有)?|没有|未|没)(?:学(?:习)?|教|讲)(?:过|到)?"
_EXCLUDE = r"(?:" + _NOT_TAUGHT + r"|不要(?:使?用|涉及|出现|包含|考查|考|选)?|不(?:能用|允许使用|涉及|出现|包含|使用|考查|考|用|含|选)|排除|避开)"
_PREFIX_LIST = re.compile(_EXCLUDE + r"(?:到|过|的|到的|任何|涉及|包含|有关|使用|以下|这些|[：:])*?(?P<items>" + _LIST + ")")
_SUFFIX_LIST = re.compile(r"(?P<items>" + _LIST + r")(?:都|均|还)?"
                          + _NOT_TAUGHT + r"(?=$|[。；，,;！？!?）)\n])")
_DOUBLE_NEGATIVE = re.compile(r"(?:并非|并不是|不是|不必|不要|不能|无需|不用|不应|不)$")
_ALLOWED_AFTER = re.compile(r"(?:可以|可用|允许|照常|已经学|已学|学过)")
_FACET_AFTER = re.compile(r"的?(?:单调|奇偶|性质|图[像象]|最值|增长|应用|周期|导数|求导|积分|换底|复合|定义域|值域|平移)")

# SQL's cheap substring guard only invokes the deterministic scanner when the
# text might contain one of the requested families. Data stays in SQLite.
_CUES = {
    1: ("^", "指数", "exp"), 2: ("对数", "ln", "lg", "log"),
    4: ("三角函数", "正弦", "余弦", "正切", "余切", "正割", "余割",
        "sin", "cos", "tan", "cot", "sec", "csc"),
}
_NAMES_IN_TEXT = {1: re.compile("指数函数"), 2: re.compile("取对数|对数(?:函数|运算|式|方程|不等式|法则|的性质|换底|恒等式|尺度)"),
                  4: re.compile("三角函数|正弦|余弦|正切|余切|正割|余割")}
_FUNCTION_NAMES = {1: "exp", 2: "log|lg|ln",
                   4: "(?:arc)?(?:sin|cos|tan|cot|sec|csc)"}


def _function_pattern(names):
    # A TeX control word ends before the next letter. OCR/plain sin x, sin(x)
    # and sinx are also used in stems; English substrings like catalog are not.
    return re.compile(
        r"(?<!\\)\\(?:" + names + r")(?![A-Za-z])"
        r"|(?<!\\)\\(?:operatorname|mathrm|mathop|text)\s*\{\s*(?:" + names + r")\s*\}"
        r"|(?<![A-Za-z\\])(?:" + names + r")(?=\s*(?:[(_^{|0-9\\α-ω]|[A-Za-z](?![A-Za-z])))"
    )


_FUNCTIONS = {bit: _function_pattern(names) for bit, names in _FUNCTION_NAMES.items()}
_NUMBER = r"(?:[0-9]{1,32}(?:\.[0-9]{1,32})?|\.[0-9]{1,32})"
_NUMBER_RE = re.compile(_NUMBER)
_TEX_CONSTANT = r"(?:\\(?:eu|upe|pi)|\\(?:mathrm|operatorname)\s*\{e\})"
_E = "(?:e|π|" + _TEX_CONSTANT + ")"
_ARG = r"(?:\{\s*" + _NUMBER + r"\s*\}|[0-9])"
_FRAC_START = r"\\(?:dfrac|tfrac|frac)\s*"
_FRACTION = _FRAC_START + _ARG + r"\s*" + _ARG
_FRACTION_VALUES = re.compile(_FRAC_START + "(" + _ARG + r")\s*(" + _ARG + ")")
_RADICAL = r"\\sqrt\s*\{\s*" + _NUMBER + r"\s*\}"
_CONSTANT = "(?:" + "|".join((_E, _FRACTION, _RADICAL, _NUMBER + r"\s*/\s*" + _NUMBER, _NUMBER)) + ")"
# Raw digits after / may be a base in 1/2^x, but a subscript in x_{2}^x
# or the denominator in \frac{x}{2}^x is not a separate constant base.
_BASE_POWER = re.compile(
    r"(?P<base>(?<![A-Za-z_\\])\(\s*" + _CONSTANT + r"\s*\)"
    r"|(?<![A-Za-z0-9_.\\}])(?:\{\s*" + _CONSTANT + r"\s*\}|e|π|" + _NUMBER + ")"
    r"|(?<!\\)(?:" + _FRACTION + "|" + _RADICAL + "|" + _TEX_CONSTANT + r"))\s*\^\s*"
)
_GREEK_VARIABLE = re.compile(r"\\(?:alpha|beta|gamma|delta|theta|varphi|phi|lambda|mu|omega|tau|xi)(?![A-Za-z])")
_VARIABLE = re.compile(r"[a-df-hj-zA-Zα-ορ-ω]")
_LITERAL_HINT = re.compile(r"`|~~~|https?://|ftp://|\]\(|<[/!A-Za-z]|\\(?:includegraphics|begin\s*\{(?:tikzpicture|verbatim|Verbatim|lstlisting|minted)|verb|Verb|path|url|lstinline|detokenize|mintinline|texttt)|(?:^|\n)(?: {4}|\t)")
_PATH = re.compile(r"""\\href\s*\{[^{}]*\}|(?<![A-Za-z0-9_])/?static/(?:test_)?uploads/[^\s<>"'\\，。；）]+""")
_LAYOUT = re.compile(r"\\(?:left|right|bigg?[lr]?|Bigg?[lr]?)(?![A-Za-z])")


def recognized_prerequisites(prompt):
    """Return recognized, explicitly excluded family names in a stable order."""
    text = re.sub(r"[^\S\n]", "", prompt or "")
    banned = set()
    for pattern in (_PREFIX_LIST, _SUFFIX_LIST):
        for match in pattern.finditer(text):
            if _DOUBLE_NEGATIVE.search(text[:match.start()]):
                continue
            for item in _FAMILY_TOKEN.finditer(match["items"]):
                end = match.start("items") + item.end()
                if _ALLOWED_AFTER.match(text, end) or _FACET_AFTER.match(text, end):
                    continue
                banned.add(_ALIASES[item.group()])
    return [name for name in _FAMILIES if name in banned]


def _positive_nonunit_base(text):
    fraction = _FRACTION_VALUES.search(text)
    numbers = ([arg.strip("{} ") for arg in fraction.groups()] if fraction else _NUMBER_RE.findall(text))
    if not numbers:  # e or π
        return True
    values = [Decimal(number) for number in numbers]
    if len(values) == 2:
        return min(values) > 0 and values[0] != values[1]
    return values[0] > 0 and values[0] != 1


def _variable_exponent(text, start):
    if start >= len(text):
        return False
    first = text[start]
    if first in "{(":
        closing = "}" if first == "{" else ")"
        depth = 1
        for end in range(start + 1, min(len(text), start + 512)):
            depth += (text[end] == first) - (text[end] == closing)
            if not depth:
                value = text[start + 1:end]
                value = re.sub(r"\\(?:text|mathrm|operatorname)\s*\{[^{}]*\}", "", value)
                return bool(_GREEK_VARIABLE.search(value) or _VARIABLE.search(re.sub(r"\\[a-zA-Z]+", "", value)))
        return False
    return bool(_VARIABLE.match(text, start) or _GREEK_VARIABLE.match(text, start))


def excluded_prerequisite(value, requested_mask):
    """Pure SQLite function. Inspect visible text, including all authored choices."""
    text = value or ""
    if _LITERAL_HINT.search(text):
        text = mask_word_math_literals(text)
    if "uploads/" in text or r"\href" in text:
        text = _PATH.sub(" ", text)
    for bit, names in _NAMES_IN_TEXT.items():
        if requested_mask & bit and (names.search(text) or _FUNCTIONS[bit].search(text)):
            return 1
    if requested_mask & 1 and "^" in text:
        text = _LAYOUT.sub("", text)
        for match in _BASE_POWER.finditer(text):
            if _positive_nonunit_base(match["base"]) and _variable_exponent(text, match.end()):
                return 1
    return 0


def apply_prerequisite_exclusions(query, prompt):
    """Apply explicit progress restrictions before candidate caps and ranking."""
    from mathbank.database import Question

    families = recognized_prerequisites(prompt)
    if not families:
        return query
    mask = sum(_FAMILIES[name] for name in families)
    cues = [cue for name in families for cue in _CUES[_FAMILIES[name]]]
    raw_hit = or_(*(Question.content.contains(cue) for cue in cues))
    scan = getattr(func, SQLITE_PREREQUISITE_FUNCTION)(Question.content, mask)
    return query.filter(case((raw_hit, scan), else_=0) == 0)
