"""Identify visible formula gaps, bind page warnings, and render extra evidence."""
from __future__ import annotations

import base64
from collections import defaultdict
import hashlib
import math
import re

from .content_locks import _NUMBER, _formulas
from .question_assets import _mask_literals, markdown_literal_ranges
from .task_manager import TaskCancelled, task_scratch

FORMULA_REASON = "原题的公式或符号存在识别疑点，需要对照原页。"
EMPTY_DENOMINATOR = "公式存在无法从已有内容恢复的空分母，请对照原页核对。"
_INCOMPLETE_PAGE = "视觉检查未确认覆盖整页，请检查是否漏图。"
_GAP = re.compile(
    r"\[(?:公式(?:结构)?|特殊字符|字符|文字)待(?:核对|复核)(?:[：:][^\]\n]{0,200})?(?:\\right)?\]"
    r"|无法识别的公式|公式无法安全提取|[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
    r"|[\x00-\x08\x0b\x0c\x0e-\x1f]"
)
_BAD_MATH = re.compile(
    r"\\text\s*\{\s*\?\s*\}|(?<!\\)\\[()[\]]|[\t]riangle(?![A-Za-z])"
    r"|(?<!\\)\\\\(?:sqrt|triangle|dfrac|frac|overrightarrow|perp|parallel|vec)(?![a-zA-Z])"
)
_FORMULA_HINT = re.compile(r"公式|字形|分式|分母|分子|角符号|角度式|字母组合|根号|上下标|上标|下标|指数|等式|关系符|不等号")
_ALIGNED_MARK = re.compile(r"(?:(?:已|并)标(?:为|记为)?|记为)\s*\[公式待核对\]")
_OTHER_RISK = re.compile(r"插图|配图|图框|漏图|缺图|缺少图|图位|表格|裁剪|图形|缺页|漏题|漏字|缺行|漏行|题号不|无法定位")
_DECORATION = re.compile(
    r"待核对：(?:本页|页面)无独立(?:配图|插图)[；，。](?:斜向)?水印及页眉、页脚为装饰性文字[，,]未转录[。.]?")
_NUMBER_HINT = re.compile(r"第\s*([1-9]\d{0,2})\s*题")
_CONTINUED = re.compile(
    r"待核对[：:](?:第|题)[（(]?([1-9]\d{0,2})[）)]?题?(?:在)?本页末(?:句号处|尾)?(?:结束|截断)[，,]"
    r"后续(?:条件或设问|题干|内容|设问|小问)(?:不在本页(?:可见范围)?|在下页)[。.]?")
_ANSWER_CONTINUED = re.compile(
    r"待核对[：:](?:页面下方|页末|本页下方)?第([1-9]\d{0,2})题(?:的)?(?:法[一二三四五]|解法[一二三四五])?"
    r"(?:内容|解析|解答)?(?:在)?页末(?:中止|结束|截断)[，,]后续(?:内容|解答)?(?:不在本页|在下页)[。.]?")
_ESCAPES = re.compile(
    r"\x08(?:ot|ar|eta|ig|igg|igl|igr|inom|oldsymbol|oxed)(?![A-Za-z])"
    r"|\x0c(?:rac(?=\s*\{)|orall(?![A-Za-z]))"
    r"|\triangle(?=[ \t]*[A-Z])|\times(?![A-Za-z])|\theta(?![A-Za-z])"
    r"|\text(?=\{(?:[∠△⊥∥≤≥≠∈∉]|[0-9]{1,4})\})"
    r"|\right(?=[ \t]*[)\]|.])"
    r"|(?<=[A-Za-z0-9}])\neq(?=[ \t]*[+-]?\d)"
)
_ESCAPED_ROOT = re.compile(r"(?<!\\)\\\(\x08ackslash[ \t]+sqrt(\{\d{1,6}\})\\\)")
_NESTED_RADICAL = re.compile(r"(?<!\\)\\\(√(\{\d{1,6}\})([,，][+-]?\d{1,6})?\\\)")
_NESTED_OPENER = re.compile(r"(?<=[=+,\-])\\\((?=\\(?:sqrt|[dt]?frac|sin|cos|log|ln)(?![A-Za-z]))")
_RELATION_PAREN = re.compile(r"(?<=[0-9A-Za-z}])\\\((?=[A-Za-z0-9 ]{1,20}[<>=][A-Za-z0-9<>= ]{1,40}\))")
_SET_PAREN = re.compile(r"(?<=[A-Za-z0-9}])\\\((?=[A-Za-z]\s*\\in\s*\\(?:mathbf|mathbb)\{[A-Z]\}\))")
_EMPTY_ESCAPE = re.compile(r"(?<!\\)\\\([ \t]*\\\)(?=(?:infty|in|ln|log|sin|cos|tan|leqslant|geqslant|"
                           r"leq|geq|neq|cdot|times|alpha|beta|theta|pi|lambda|(?:mathrm|mathbf|sqrt|[dt]?frac)(?=\{))(?![A-Za-z]))")
_NULL_COMMAND = re.compile(
    r"(?<!\\)[\x00-\x07](?=(?:[dt]?frac(?=\{)|(?:sin|cos|tan|ln|log|angle|triangle|perp)(?![A-Za-z])|sqrt(?=\{)))")
_LABEL_WITH_NESTED_MATH = re.compile(
    r"(?<![\\$])\$([A-Za-z][A-Za-z0-9_]{0,5}[ \t]*[：:][ \t]*)\\\("
    r"([^\n$]{3,300}?)(?:\\|[\x00-\x07])\)(?=[\u3400-\u9fff，。；])")
_SLASH_PAIR = re.compile(
    r"(?<!\\)\\\\(?=(?:sqrt|triangle|dfrac|frac|overrightarrow|perp|parallel|vec|leq?|geq?|"
    r"cos|sin|tan|angle|left|right|times|cdot|pi|ln|log|in|lambda|alpha|beta|theta)(?![a-zA-Z]))"
)


# An OCR engine can emit a JSON newline instead of the backslash of
# *unrelated* TeX commands throughout a page. A line break before "in" or
# "geq" alone is ambiguous (including negation), so never infer its sign.
_BROKEN_COMMAND = re.compile(
    r"\n([dt]?frac(?=[ \t]*\{)|sqrt(?=[ \t]*[\[{])|infin(?:ity)?|infty|"
    r"cdots|ldots|ln|log|sin|cos|tan|geqslant|leqslant|triangle|overrightarrow)(?![a-zA-Z])"
)
_ESCAPED_ENV = re.compile(
    r"\x08egin\{(cases|aligned|matrix|pmatrix|bmatrix|array)\}"
    r"((?:(?!\\(?:begin|end|text\w*|verb|operatorname|detokenize)\b)[^$\x08%]){1,4000})"
    r"\\end\{\1\}"
)


def widespread_command_damage(text):
    """Require multiple independent math spans and command families."""
    if not isinstance(text, str) or not _BROKEN_COMMAND.search(text):
        return False
    visible = _visible(text)
    affected = hits = 0
    names = set()
    for span in _formulas(visible):
        value = span.formula
        if (not value.startswith("$") or value.startswith("$$")
                or re.search(r"\\(?:begin|end|text\w*|verb|operatorname|detokenize)\b|&", value)):
            continue
        commands = _BROKEN_COMMAND.findall(value)
        if commands:
            affected += 1
            hits += len(commands)
            names.update(commands)
        if affected >= 3 and hits >= 4 and len(names) >= 2:
            return True
    return False


def _restore_choices(text):
    """A JSON backspace is not a TeX opener. Require the matching close and list."""
    literal = markdown_literal_ranges(text)
    edits = []
    for m in re.finditer(r"(?m)^[ \t]*(\x08egin\{choices\})[ \t]*\n"
                         r"((?:[ \t]*\\item(?![a-zA-Z])[^\n]{1,1500}\n){3,4})"
                         r"[ \t]*\\end\{choices\}[ \t]*$", text):
        if (not any(a < m.end() and b > m.start() for a, b in literal)
                and not re.search(r"\\(?:begin|end)\b", m[2])
                and m[2].count(r"\item") == m[2].count("\n")):
            edits.append(m.start(1))
    for pos in reversed(edits):
        text = text[:pos] + r"\b" + text[pos+1:]
    return text


def _coordinate_case_rows(value):
    """Only restore two lost row separators in a complete coordinate system."""
    match = re.fullmatch(r"([$]{1,2})\\begin\{cases\}([^$&%\n]{1,1800})\\end\{cases\}\1", value)
    if not match or r"\\" in match[2]:
        return value
    rows = re.split(r"(?<=[,，])\\(?=[xyz](?:_\{\d{1,3}\}|_\d)?=)", match[2])
    if len(rows) != 3:
        return value
    subscript = None
    for variable, row in zip("xyz", rows):
        equation = re.fullmatch(variable + r"(_\{\d{1,3}\}|_\d)?=([^,，=]+)[,，]?", row)
        if not equation or not re.fullmatch(r"(?:[0-9a-zA-Z^_ +*/.(){}−-]|\\(?:[dt]?frac|sqrt|pi|pm|cdot)(?![A-Za-z]))+", equation[2]):
            return value
        if subscript is not None and subscript != (equation[1] or ""):
            return value
        subscript = equation[1] or ""
        depth = 0
        for c in equation[2]:
            depth += (c == "{") - (c == "}")
            if depth < 0:
                return value
        if depth or not equation[2].strip():
            return value
    return value[:match.start(2)] + r"\\".join(rows) + value[match.end(2):]


def restore_math_escapes(text):
    """Undo JSON escapes only in complete, visible mathematical spans."""
    if not text or not ("\x08egin{" in text or r"\begin{cases}" in text or _ESCAPES.search(text) or _SLASH_PAIR.search(text)
                        or _ESCAPED_ROOT.search(text) or _NULL_COMMAND.search(text)
                        or _NESTED_RADICAL.search(text) or _NESTED_OPENER.search(text)
                        or _RELATION_PAREN.search(text) or _SET_PAREN.search(text) or _EMPTY_ESCAPE.search(text)):
        return text
    if "\x08egin{choices}" in text:
        text = _restore_choices(text)
    visible = _visible(text)
    if _NULL_COMMAND.search(visible):
        # A corrupt command prefix can also replace the closing slash of
        # a nested inline delimiter. Restore only a complete labelled
        # equation, before a stray dollar can consume subsequent formulas.
        for m in reversed(list(_LABEL_WITH_NESTED_MATH.finditer(visible))):
            expr = m[2]
            if (m[0]!=text[m.start():m.end()] or visible[:m.start()].count("$")%2
                    or not _NULL_COMMAND.search(expr) or expr.count("=")!=1
                    or not re.fullmatch(r"[A-Za-z0-9{}()[\]^_+./=> <\t\\\x00-\x07\x0c-]+",expr)):
                continue
            stack=[]
            for ch in expr:
                if ch in "{([":
                    stack.append(ch)
                elif ch in "})]" and (not stack or stack.pop()!={"}":"{",")":"(","]":"["}[ch]):
                    break
            else:
                if not stack:
                    text=text[:m.start()]+"$"+m[1]+expr+"$"+text[m.end():]
        visible = _visible(text)
    corroborated = "\x0crac{" in visible or "\x08egin{" in visible
    edits = []
    for span in _formulas(visible):
        value = text[span.start:span.end]
        if value != span.formula or not value.startswith("$"):
            continue
        if r"\begin{cases}" in value:
            fixed = _coordinate_case_rows(value)
            if fixed != value:
                edits.append((span.start, span.end, fixed))
            continue
        if "\x08egin{" in value:
            # Only a complete, matched environment inside one formula.
            # Preserve row breaks and never repair a nested/code example.
            body = value[2:-2] if value.startswith("$$") else value[1:-1]
            match = _ESCAPED_ENV.fullmatch(body.strip())
            if match and match[2].strip() and match[2].count("{") == match[2].count("}"):
                edits.append((span.start, span.end, _coordinate_case_rows(value.replace("\x08egin{", r"\begin{", 1))))
            continue
        if re.search(r"\\(?:begin|end|text\w*|verb|detokenize|operatorname)\b", value):
            continue
        def restore(match):
            return "\\" + {"\b": "b", "\f": "f", "\t": "t", "\r": "r", "\n": "n"}[match[0][0]] + match[0][1:]
        fixed = _ESCAPES.sub(restore, _ESCAPED_ROOT.sub(r"\\sqrt\1", value))
        # A real newline followed by e may denote a variable. Demand a
        # second, unambiguous JSON escape in this same transcription.
        if corroborated:
            fixed = re.sub(r"(?<=[A-Za-z0-9}])[ \t]*\ne(q?)(?=[ \t]*[+-]?\d)", r"\\ne\1", fixed)
        if "\text{∠}" in value:
            fixed = fixed.replace(r"\text{∠}", r"\angle ")
        fixed = _NESTED_RADICAL.sub(r"\\sqrt\1\2", fixed)
        if fixed.count("$")==2 and not fixed.startswith("$$"):
            fixed = _EMPTY_ESCAPE.sub(lambda _: "\\",fixed)
        if (fixed.count(r"\(")==1 and r"\)" not in fixed
                and (_NESTED_OPENER.search(fixed) or _RELATION_PAREN.search(fixed) or _SET_PAREN.search(fixed))
                and len(fixed)<400 and fixed.count("$")==2):
            candidate = _SET_PAREN.sub("(",_RELATION_PAREN.sub("(", _NESTED_OPENER.sub("", fixed)))
            stack = []
            for c in candidate:
                if c in "({[":
                    stack.append(c)
                elif c in ")}]" and (not stack or stack.pop()!={")":"(","}":"{","]":"["}[c]):
                    break
            else:
                if not stack:
                    fixed = candidate
        if _NULL_COMMAND.search(text):
            # Some JSON responses use a control byte for the command introducer
            # and a Unicode radical before an explicit TeX argument.
            fixed = _NULL_COMMAND.sub(r"\\", fixed)
            fixed = re.sub(r"√(?=\{)", r"\\sqrt", fixed)
            fixed = fixed.translate(str.maketrans({"△": r"\triangle ", "∠": r"\angle ",
                                                   "π": r"\pi ", "×": r"\times "}))
        # An actual row separator must not be interpreted as a control word.
        if not any(part in value for part in ("\n", "&", r"\cr")):
            fixed = _SLASH_PAIR.sub(lambda _: "\\", fixed)
        if fixed != value:
            edits.append((span.start, span.end, fixed))
    for start, end, fixed in reversed(edits):
        text = text[:start] + fixed + text[end:]
    return text


def _visible(value):
    mask = list(_mask_literals(value, tex_comments=False))
    for a, b in markdown_literal_ranges(value):
        mask[a:b] = " " * (b-a)
    return "".join(mask)


def has_formula_gap(text):
    """Reject incomplete visual candidates, including after a proposed patch."""
    if not isinstance(text, str) or not text:
        return False
    if widespread_command_damage(text):
        return True
    if not (_GAP.search(text) or _BAD_MATH.search(text) or "frac" in text):
        return False
    text = _visible(text)
    if _GAP.search(text):
        return True
    if "frac" in text:
        from .pdf_fidelity import clean_empty_fraction_wrappers
        if clean_empty_fraction_wrappers(text)[2]:
            return True
    for span in _formulas(text):
        if span.formula.startswith("$") and _BAD_MATH.search(span.formula):
            if not re.search(r"\\(?:begin|end)\{|\\(?:text|verb|operatorname)\b", span.formula):
                return True
    return False


def aligned_formula_span(text, messages, digest):
    """One physically aligned expression with its original OCR warning."""
    notes = [w for w in messages if w != _INCOMPLETE_PAGE]
    if (not digest or len(notes) != 1 or _OTHER_RISK.search(notes[0])
            or _NUMBER_HINT.search(notes[0]) or notes[0].count("[公式待核对]") != 1
            or not _ALIGNED_MARK.search(notes[0])
            or not re.search("分式|分数|分子|分母|等式|符号", notes[0])
            or has_formula_gap(text) or "插图待补" in text):
        return None
    found = [span for span in _formulas(text,literal_ranges=markdown_literal_ranges(text))
             if hashlib.sha256(span.formula.encode()).hexdigest() == digest]
    return found[0] if len(found) == 1 else None


def _explicit_marker_owner(layout, index, matches, message, aligned_digest=None):
    """An answer can continue above the first printed heading on a page.

    A warning must explicitly cite the one placeholder in the transcript.
    Rebuild the same coordinate space as reconciliation; prove one covering
    field, not merely the presence of a similar formula elsewhere.
    """
    marker = "[公式待核对]"
    if (message.count(marker) != 1 or not _FORMULA_HINT.search(message)
            or not (_ALIGNED_MARK.search(message) if aligned_digest else
                    re.search(r"已标(?:为|记为)?\[公式待核对\]", message))
            or _OTHER_RISK.search(message) or _NUMBER_HINT.search(message)):
        return None
    texts = layout.get("page_texts", [])
    if len(texts) != len(layout["pages"]) or sum(len(s or "") for s in texts) > 500000:
        return None
    parts, position, cursor = [], None, 0
    for page, raw in zip(layout["pages"], texts):
        if not isinstance(raw, str) or not raw.strip():
            return None
        text = re.sub(r"<!-- MATHBANK_PDF_PAGE:\d+ -->", "", raw.strip())
        if page["page_index"] == index:
            if aligned_digest:
                span = aligned_formula_span(text, [message], aligned_digest)
                if not span:
                    return None
                position = cursor + span.start
            elif marker in text:
                position = cursor + text.index(marker)
        parts.append(text)
        cursor += len(text) + 2
    source = "\n\n".join(parts)
    expected = 0 if aligned_digest else 1
    if (position is None or source.count(marker) != expected or _visible(source).count(marker) != expected
            or not any(span.start <= position < span.end for span in _formulas(source))):
        return None
    owners = []
    for i, rows in matches.items():
        for row in rows:
            a,b = row.get("source_start"), row.get("source_end")
            if type(a) is int and type(b) is int and a <= position < b:
                if not (0 <= a < b <= len(source) and source[a:b] == row.get("source_excerpt")
                        and row.get("field") in {"content", "answer_markdown"}
                        and type(row.get("source_number")) is int):
                    return None
                owners.append(i)
    return owners[0] if len(owners) == 1 else None


def _numbered_hint(message):
    return re.sub(r"第\s*(?:（\s*([1-9]\d{0,2})\s*）|\(\s*([1-9]\d{0,2})\s*\))\s*题",
                  lambda m:"第"+(m[1] or m[2])+"题", message)


def _answer_page_targets(messages, page, matches, pages, numbers, index, diagnostics, source):
    """Account for every warning on an answer page of printed radicals.

    A page with many short numbered answers must not assign a single long
    solution's formula to every preceding card. Any unaccounted warning
    leaves the original page issue and all its evidence intact.
    """
    if (not diagnostics.get("pdf_radical_candidates",{}).get(str(index))
            or page.get("figures") or _INCOMPLETE_PAGE not in page.get("warnings",[])
            or not diagnostics.get("pdf_numbered_exam") or "插图待补" in source):
        return {}
    printed = [int(m[1]) for m in re.finditer(r"(?m)^(\d{1,3})． ",source)]
    if len(printed)<2 or len(set(printed))!=len(printed):
        return {}
    on_page={}
    for n in printed:
        rows=[(i,r["source_excerpt"].strip()) for i,entries in matches.items() for r in entries
              if r.get("field")=="answer_markdown" and r.get("source_number")==n
              and numbers.get(i)=={n} and index in pages.get(i,set())]
        if len(rows)!=1:
            return {}
        i,answer=rows[0]
        if not answer.startswith(f"{n}．") or not (answer in source or (
                n==printed[-1] and index+1 in pages.get(i,set())
                and answer.startswith(source[source.index(f"{n}． "):].strip()))):
            return {}
        on_page[n]=(i,answer)
    targets=set()
    did_continue=False
    nested=False
    for message in messages:
        if message in {"部分原生图形候选未被解释，请检查是否漏图。",
                       "待核对：PDF 页面联合识别的未采用候选字段缺失或包含未支持字段。 已保留正文，请对照原页补图；未重新调用模型。"}:
            continue
        if _OTHER_RISK.search(message) or re.search("漏|截断|遮挡|缺|错误题号",message):
            return {}
        ids={int(n) for n in _NUMBER_HINT.findall(_numbered_hint(message))}
        ids.update(int(n) for n in re.findall(r"(?:条件|题目|题号)\s*[（(]([1-9]\d{0,2})[）)]",message))
        if not ids or not ids<=on_page.keys():
            return {}
        if re.search("下页|后续|续页",message):
            if (ids!={printed[-1]} or index+1 not in pages.get(on_page[printed[-1]][0],set())
                    or not re.search("完整转录|转录完整|完整识别|识别完整",message)):
                return {}
            did_continue=True
        elif "字形" in message or "文字" in message:
            quotes=re.findall(r"[“「]([\u3400-\u9fff]{4,20})[”」]",message)
            removed={e.get("before_sha256") for e in diagnostics.get("pdf_transcript_alignment",[])
                     if e.get("kind")=="extra_cjk_glyph" and e.get("page_number")==index+1}
            if len(quotes)!=1 or len(ids)!=1:
                return {}
            q=quotes[0]
            variants=[q[:j]+q[j+1:] for j,ch in enumerate(q) if hashlib.sha256(ch.encode()).hexdigest() in removed]
            if len(variants)!=1 or variants[0] not in on_page[next(iter(ids))][1] or source.count(variants[0])!=1:
                return {}
        elif not _FORMULA_HINT.search(message) or not _NUMBER_HINT.search(_numbered_hint(message)):
            return {}
        if "分式" in message and not _NUMBER_HINT.search(_numbered_hint(message)):
            if "嵌套" not in message or len(ids)!=1:
                return {}
            nested=True
        targets.update(ids)
    if not did_continue:
        return {}
    if nested:
        expressions = [f.formula for f in _formulas(source) if len(re.findall(r"\\[dt]?frac\b",f.formula))>=2]
        if (not expressions or any(sum(expr in on_page[n][1] for n in targets)!=1 for expr in expressions)):
            return {}
    return {on_page[n][0]:[w for w in messages if w.startswith("待核对：") and "未采用候选" not in w]
            for n in sorted(targets)}


def _scope_page_hints(layout, matches, diagnostics, questions):
    """A numbered formula warning is not a missing illustration on every card.

    Only move an issue when every substantive warning identifies a single
    owning numbered question on the actual page. Keep unrelated failures.
    """
    from .pdf_figures import _pdf_review_origins
    pages, numbers = _pdf_review_origins(layout, diagnostics)
    retained, focused = [], defaultdict(list)
    by_page = {p["page_index"]: p for p in layout["pages"]}
    for issue in layout.get("issues", []):
        index = issue.get("page_index")
        page = by_page.get(index, {})
        messages = [m for m in page.get("warnings", []) if m != _INCOMPLETE_PAGE]
        if (messages and messages == page["warnings"] and all(_DECORATION.fullmatch(m) for m in messages)
                and not page.get("figures") and not page.get("candidates")
                and not issue.get("figure_ids") and page.get("status") == "checked"
                and "插图待补" not in layout["page_texts"][layout["pages"].index(page)]):
            meta = diagnostics.get("pdf_layout", {})
            notes = {f"第 {index + 1} 页：{m}" for m in messages}
            meta["warnings"] = [w for w in meta.get("warnings", []) if w not in notes]
            meta["review_pages"] = max(0, meta.get("review_pages", 0) - 1)
            meta.setdefault("notes", []).extend(sorted(notes))
            continue
        scope = {}
        if (messages and not issue.get("figure_ids") and page.get("status") == "checked"
                and issue.get("reason") == "；".join(page["warnings"])
                and not any(f.get("review_required") or not f.get("attached") for f in page.get("figures", []))):
            if diagnostics.get("pdf_radical_candidates", {}).get(str(index)):
                raw=layout["page_texts"][layout["pages"].index(page)]
                scoped=_answer_page_targets(messages,page,matches,pages,numbers,index,diagnostics,raw)
                if scoped and all(type(i) is int and 0<=i<len(questions) for i in scoped):
                    for i,notes in scoped.items():
                        focused[i].extend({"page":index+1,"warning":m[:300],
                                           "page_questions":sorted(numbers[i])} for m in notes)
                    diagnostics.setdefault("pdf_scoped_formula_warnings", []).append({
                        "page_number":index+1,"warnings":list(page["warnings"]),
                        "question_indices":sorted(scoped)})
                    continue
            # A continuation note is retained, not a statement that another
            # card in the same page is missing a figure. Require the complete
            # matched stem to span this very page break.
            if (len(page["warnings"]) == 1 and index+1 in by_page
                    and (continued := _CONTINUED.fullmatch(re.sub(r"\s+","",messages[0])))):
                n = int(continued[1])
                owners = [(i,m) for i,rows in matches.items() for m in rows
                          if m.get("field")=="content" and m.get("source_number")==n]
                if len(owners)==1:
                    owner, match = owners[0]
                    excerpt = match.get("source_excerpt","")
                    chunk = layout["page_texts"][layout["pages"].index(page)]
                    head = re.search(rf"(?m)^{n}． ",chunk)
                    if (head and excerpt.startswith(chunk[head.start():].rstrip())
                            and len(excerpt.strip()) > len(chunk[head.start():].rstrip())
                            and {index,index+1} <= pages.get(owner,set()) and numbers.get(owner)=={n}
                            and type(owner) is int and 0 <= owner < len(questions)):
                        review=questions[owner].setdefault("source_review",{})
                        review["required"]=True
                        review.setdefault("source_excerpt",excerpt)
                        review.setdefault("reasons",[]).append(
                            f"原卷第 {n} 题跨第 {index+1}、{index+2} 页，请对照续页核对条件和设问。")
                        diagnostics.setdefault("pdf_continuation_reviews",[]).append(
                            {"question_index":owner,"source_number":n,"page_number":index+1})
                        continue
            for message in messages:
                targets = {int(n) for n in _NUMBER_HINT.findall(_numbered_hint(message))}
                digest = diagnostics.get("pdf_aligned_formula_focus", {}).get(str(index))
                if not targets and (len(messages) == 1 or digest):
                    owner = _explicit_marker_owner(layout, index, matches, message,digest)
                    if (owner is not None and index in pages.get(owner, set())
                            and len(numbers.get(owner, set())) == 1
                            and sum(m["field"] == "content" for m in matches[owner]) == 1):
                        scope[message] = owner
                        continue
                    break
                continuation = _ANSWER_CONTINUED.fullmatch(re.sub(r"\s+","",_numbered_hint(message)))
                if continuation and index+1 in by_page:
                    n=int(continuation[1])
                    raw=layout["page_texts"][layout["pages"].index(page)]
                    heads=list(re.finditer(rf"(?m)^{n}． ",raw))
                    if len(heads)!=1:
                        break
                    tail=raw[heads[0].start():].strip()
                    owners=[i for i,rows in matches.items() for row in rows
                            if row.get("field")=="answer_markdown" and row.get("source_number")==n
                            and numbers.get(i)=={n} and {index,index+1}<=pages.get(i,set())
                            and row.get("source_excerpt","").startswith(tail)
                            and len(row["source_excerpt"].strip())>len(tail)]
                    if len(owners)!=1:
                        break
                    scope[message]=owners[0]
                    continue
                if (len(targets) != 1 or not _FORMULA_HINT.search(message) or _OTHER_RISK.search(message)
                        or re.search(r"第\s*\d+\s*[-、至和及]", message)):
                    break
                owners = [n for n, linked in pages.items() if index in linked and numbers.get(n) == targets
                          and len([m for m in matches[n] if m["field"] == "content"]) == 1]
                if len(owners) != 1:
                    break
                scope[message] = owners[0]
        if not scope or len(scope) != len(messages):
            retained.append(issue)
            continue
        visible = layout["page_texts"][layout["pages"].index(page)]
        numbered = [int(m[1] or m[2]) for m in _NUMBER.finditer(visible)]
        if any(numbered.count(int(m[1])) != 1 for w in scope if (m := _NUMBER_HINT.search(_numbered_hint(w)))):
            retained.append(issue)
            continue
        for message, owner in scope.items():
            focused[owner].append({"page": index + 1, "warning": message[:300], "page_questions": numbered})
        diagnostics.setdefault("pdf_scoped_formula_warnings", []).append({
            "page_number": index + 1, "warnings": list(page["warnings"]),
            "question_indices": sorted(set(scope.values())),
        })
    layout["issues"] = retained
    return focused


def mark_formula_risks(questions, diagnostics, *, layout=None):
    matches = defaultdict(list)
    for match in diagnostics.get("source_matches", []):
        matches[match["question_index"]].append(match)
    hints = _scope_page_hints(layout, matches, diagnostics, questions) if layout is not None else {}
    for i, q in enumerate(questions):
        fields = [field for field in ("content", "answer_markdown") if has_formula_gap(q.get(field))]
        source_fields = [m["field"] for m in matches[i] if has_formula_gap(m.get("source_excerpt"))]
        if not (fields or source_fields or hints.get(i)):
            continue
        review = q.setdefault("source_review", {})
        review["required"] = True
        review["formula_focus"] = {"fields": fields, "source_fields": source_fields, "hints": hints.get(i, [])}
        reasons = review.setdefault("reasons", [])
        if FORMULA_REASON not in reasons:
            reasons.append(FORMULA_REASON)
        if not review.get("source_excerpt"):
            review["source_excerpt"] = "\n\n".join(m["source_excerpt"] for m in sorted(
                matches[i], key=lambda item: item["source_start"]))
    diagnostics["source_review_count"] = sum(bool((q.get("source_review") or {}).get("required")) for q in questions)


def finalize_formula_warnings(questions, diagnostics):
    """A successful scoped recheck retires only its own OCR warning."""
    from .source_review_repair import output_hash
    verification = diagnostics.get("pdf_source_verification", {})
    for q in questions:
        review = q.get("source_review") or {}
        verified = review.get("verification") or {}
        expected = verified.get("verified_output_sha256")
        if (expected and review.get("verified_by") == "vision"
                and expected != output_hash({k: q.get(k, "") for k in ("content", "answer_markdown")})):
            # Reapplying a protected answer or a physical table after the
            # model's check changes the exact reviewed body. Keep its audit,
            # never the stale approval or the corresponding success count.
            review.pop("verified_by")
            review["required"] = True
            review.setdefault("reasons", []).append("已恢复原卷的答案或选项表格，先前核验仅适用于修正稿。")
            review["previous_verification"] = review.pop("verification")
            if review.get("repair", {}).get("status") == "confirmed":
                review["repair"].update(status="stopped", reason="保留原卷字段后题文发生变化。")
                verification["repaired"] = max(0, verification.get("repaired", 0) - 1)
            verification["confirmed"] = max(0, verification.get("confirmed", 0) - 1)
            verification["pending"] = verification.get("pending", 0) + 1
    layout = diagnostics.get("pdf_layout", {})
    for group in diagnostics.get("pdf_scoped_formula_warnings", []):
        number = group["page_number"]
        group["resolved"] = all(
            (r := questions[i].get("source_review") or {}).get("required") is False
            and r.get("verified_by") == "vision"
            and number in r.get("verification", {}).get("source_pages", [])
            for i in group["question_indices"])
        if group["resolved"]:
            retired = {f"第 {number} 页：{m}" for m in group["warnings"]}
            layout["warnings"] = [m for m in layout.get("warnings", []) if m not in retired]
            layout["review_pages"] = max(0, layout.get("review_pages", 0) - 1)


def pdf_detail_evidence(file_bytes, candidates, check_cancelled):
    """Render a bounded set of overlapping views from original PDF bytes.

    Available only to the current verifier. Keep full page images and their
    normal snapshot checks. Do not upscale an already rendered navigation PNG.
    """
    wanted = set()
    for item in candidates:
        focus = item.get("formula_focus") or {}
        if focus:
            allowed = set(item["source_pages"])
            wanted.update(({h["page"] for h in focus.get("hints", [])} & allowed) or allowed)
    if not wanted or not file_bytes:
        return {}
    import pymupdf as fitz

    evidence, total = {}, 0
    scratch = task_scratch()
    # Only within this task attempt, after the current page and crop have
    # been determined. The original page and verification checks stay live.
    cache = scratch.setdefault("pdf_clips", {}) if scratch is not None else None
    digest = hashlib.sha256(file_bytes).digest() if cache is not None else None
    try:
        with fitz.open(stream=file_bytes, filetype="pdf") as document:
            for number in sorted(wanted)[:2]:
                check_cancelled()
                page = document[number-1]
                rect = page.rect
                if not (0 < rect.width <= 2000 and 0 < rect.height <= 2000):
                    continue
                messages, hashes = [], []
                from .pdf_review_plan import option_detail
                try:
                    detail = option_detail(page, candidates)
                except (ValueError, RuntimeError, IndexError, TypeError, KeyError):
                    detail = None
                clips = []
                if detail is not None:
                    clips.append(detail)
                else:
                    for start, end in ((0, .39), (.30, .70), (.61, 1)):
                        clip = fitz.Rect(rect)
                        if rect.height >= rect.width:
                            clip.y0, clip.y1 = rect.y0 + rect.height * start, rect.y0 + rect.height * end
                        else:
                            clip.x0, clip.x1 = rect.x0 + rect.width * start, rect.x0 + rect.width * end
                        clips.append(clip)
                for clip in clips:
                    check_cancelled()
                    scale = min((450 if detail is not None else 300)/72,
                                2558/max(clip.width, clip.height), math.sqrt(3_800_000/clip.get_area()))
                    if scale <= 150/72:
                        break
                    key = (digest, number, tuple(clip), scale)
                    view = cache.get(key) if cache is not None else None
                    if view is None:
                        pix = page.get_pixmap(clip=clip, matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csRGB)
                        if pix.width * pix.height > 4_000_000:
                            break
                        data = pix.tobytes("png")
                        if total + len(data) > 16 * 1024 * 1024:
                            break
                        view = (len(data), hashlib.sha256(data).hexdigest(), base64.b64encode(data).decode("ascii"))
                        if cache is not None and len(cache) < 12 and (
                                sum(len(v[2]) for v in cache.values()) + len(view[2]) <= 12 * 1024 * 1024):
                            cache[key] = view
                    size, sha, encoded = view
                    total += size
                    if total > 16 * 1024 * 1024:
                        break
                    hashes.append(sha)
                    label = (f"第{number}页选项行放大图，约{round(scale*72)} DPI。逐字符辨认分隔符与括号，仍以整页核对题号和边界。"
                             if detail is not None else
                             f"第{number}页局部精读 {len(hashes)}/3，约{round(scale*72)} DPI，与同页其他视图有重叠。")
                    messages.extend([{"type": "text", "text": label},
                                     {"type": "image_url", "image_url": {"url":
                                         "data:image/png;base64," + encoded}}])
                if len(hashes) == len(clips):
                    evidence[number] = {"messages": messages, "hashes": hashes}
                    if detail is not None:
                        evidence[number]["option_row"] = True
    except TaskCancelled:
        raise
    except (ValueError, RuntimeError, OSError, IndexError, ZeroDivisionError):
        pass
    return evidence
