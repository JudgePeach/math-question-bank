"""Recover a numbered teacher's edition from consecutive, witnessed OCR pages.

Two independent rosters and printed section counts are required. No OCR
confidence flag or guessed question number can supply a missing boundary.
"""
from __future__ import annotations

import re

from .content_locks import (_administrative_numeric_view, _formulas, _plain_metadata_line,
                            _is_section_administration)
from .question_assets import markdown_literal_ranges
from .source_metadata import _atomic_ranges, _distribution_table, _protected_ranges

_SECTION = re.compile(r"([一二三四五六七八九十]+[、.．])(单项选择题|单选题|选择题|填空题|解答题)(.*)")
_HEAD = re.compile(r"[（(][ \t]*([1-9]\d{0,2})[ \t]*[）)]")
_SCORE = re.compile(r"[ \t]*[（(][ \t]*(?:本小?题(?:满分)?|共)[ \t]*(\$?)(\d{1,3})\1[ \t]*分[ \t]*[）)]")
_BLANK = re.compile(
    r"(?<!\\)\\underline\{[ \t]*(?:(?:\\q?quad|\\hspace\{(?:\d{1,3}(?:\.\d{1,3})?|\.\d{1,3})"
    r"(?:em|ex|cm|mm|pt|in)\})[ \t]*){1,6}\}")
_CHOICE = re.compile(r"(?:[（(]([A-D])[）)]|([A-D])[.．、])[ \t]*(\S.*)")
_RUBRIC = re.compile(
    r"[（(](?:第\d{1,3}题、)*第\d{1,3}题第一空\d+分，第二空\d+分；"
    r"第\d{1,3}题答对一个给\d+分，答对[二两]个给\d+分，错答得零分。[）)]")
_NOTICE = re.compile(
    r"(?:本试卷共\d+页，(?:共)?\d+分。考试时长\d+分钟。考生务必将答案答在答题卡上，在试卷上作答无效。"
    r"(?:考试结束后，将(?:本试卷和答题卡一并|答题卡)交回。)?|考试结束后，将(?:本试卷和答题卡一并|答题卡)交回。)")
_PART = re.compile(r"第[一二三四]部分[（(]非?选择题共\d+分[）)]")
_CONTINUATION = re.compile(
    r"\\end\{choices\}\s*(?:[（(]本页第[（(](\d{1,3})[）)]题选项未显示完整[）)])?\s*$")
_REPEATED_FILL = re.compile(
    r"(?m)^[（(](\d{1,3})[）)][ \t]*(\$[^$\n]{1,100}\$)[ \t]*\n[ \t\n]*"
    r"([（(]\1[）)])[ \t]*\$(\d{1,5})\$[ \t]*[（(]答案不唯一[）)][ \t]*$")


def repeated_answer_label(text, info):
    """Keep both values when a second label contradicts the physical key.

    Require a unique printed label, the two values on one baseline and an
    explicit non-unique answer note. Do not infer values from the text layer.
    """
    if not isinstance(text, str) or "答案不唯一" not in text or len(text) > 30000:
        return text
    matches = list(_REPEATED_FILL.finditer(text))
    if len(matches) != 1 or info.get("warnings"):
        return text
    match = matches[0]
    if not re.search(r"参考答案[\s\S]*填空题", text[:match.start()]):
        return text
    if any(a <= match.start(3) < b for a,b in _protected_ranges(text)):
        return text
    n = int(match[1])
    if not re.match(rf"\s*[（(]{n+1}[）)]", text[match.end():]):
        return text
    label = re.compile(rf"[（(]{n}[）)]")
    blocks = [(re.sub(r"\s+", "", b["text"]), b["bbox"]) for b in info.get("text_blocks", [])]
    if sum(len(label.findall(s)) for s,_ in blocks) != 1:
        return text
    positions = [i for i,(s,_) in enumerate(blocks) if label.search(s)]
    if not positions or positions[0]+1 >= len(blocks):
        return text
    i = positions[0]
    left, first_box = blocks[i]
    right, second_box = blocks[i+1]
    if not (first_box[0] < second_box[0] and abs(first_box[2] - second_box[0]) <= 30
            and max(first_box[1], second_box[1]) < min(first_box[3], second_box[3])):
        return text
    # Require the exact numerator, denominator and second value in reading
    # order. A different integer or an unrecognized symbol is a hard veto.
    fraction = re.fullmatch(r"\$\\[dt]?frac\{(\\pi|\d+)\}\{([1-9]\d*)\}\$", match[2])
    if (not fraction or label.split(left)[-1] != fraction[1].replace(r"\pi", "π")
            or right != fraction[2]+match[4]+"（答案不唯一）"):
        return text
    return text[:match.end(2)] + "　" + text[match.end(3):]


def _section(line):
    head = _SECTION.fullmatch(line)
    if not head:
        return None
    tail = head[3].strip()
    if tail.startswith(("(", "（")) and tail.endswith((")", "）")):
        tail = tail[1:-1]
    count = re.match(r"共(\d{1,3})小题", tail)
    if not count or len(tail) > 500 or not _is_section_administration(tail):
        return None
    return head[1], head[2], int(count[1]), tail


def _distribution_columns(text):
    """An extra empty alignment column is not another outcome or probability."""
    match = re.search(r"\\begin\{tabular\}\{\|(?:c\|){4,16}\}", text)
    if (match and "分布列" in text and "期望" in text
            and not any(a <= match.start() < b for a,b in _protected_ranges(text))):
        corrected = text[:match.end()-3] + text[match.end()-1:]
        if _distribution_table(corrected):
            return corrected
    return text


def _choice_newlines(text):
    """Undo a double-escaped JSON line break only around a complete choice list."""
    if r"\n\item" not in text:
        return text
    literal = _protected_ranges(text)
    pieces, cursor = [], 0
    for match in re.finditer(r"(?<!\\)\\n\\begin\{choices\}[^\r\n]{1,6000}?\\n\\end\{choices\}", text):
        edits = list(re.finditer(r"(?<!\\)\\n(?=\\(?:item\b|(?:begin|end)\{choices\}))", match[0]))
        if (len(edits) != 6 or match[0].count(r"\item") != 4 or match[0].count(r"\begin{choices}") != 1
                or any(a <= match.start()+edit.start() < b for a, b in literal for edit in edits)):
            continue
        for edit in edits:
            pieces.extend((text[cursor:match.start()+edit.start()], "\n"))
            cursor = match.start()+edit.end()
    return "".join(pieces) + text[cursor:]


def _join_last_option(left, right, number):
    """Move only the environment delimiter, never the option or its page."""
    end = _CONTINUATION.search(left)
    first = right.lstrip().split("\n", 1)
    if not end or len(first) != 2 or end[1] and int(end[1]) != number:
        return None
    option = _CHOICE.fullmatch(first[0])
    if not option or (option[1] or option[2]) != "D":
        return None
    next_head = re.match(r"(\d{1,3})． ", first[1].lstrip())
    if not next_head or int(next_head[1]) != number + 1:
        return None
    start = left.rfind(r"\begin{choices}")
    if start < 0 or r"\end{choices}" in left[start:end.start()]:
        return None
    items = re.split(r"\\item(?![A-Za-z])", left[start+len(r"\begin{choices}"):end.start()])
    if len(items) != 4 or items[0].strip() or not all(item.strip() for item in items[1:]):
        return None
    return left[:end.start()].rstrip(), r"\item " + option[3] + "\n\\end{choices}\n" + first[1]


def _fill_blanks(line, offset, mask):
    patches = []
    for blank in _BLANK.finditer(line):
        if not any(mask[offset+blank.start():offset+blank.end()]):
            patches.append((*blank.span(), r"\fillin"))
    # If an inline equation ends with an empty underline, close its math
    # before the answer slot. Never replace a nonempty underlined operand.
    if r"\underline" in line or "___" in line:
        for formula in _formulas(line):
            if (not formula.formula.startswith("$") or formula.formula.startswith("$$")
                    or r"\begin" in formula.formula or r"\text" in formula.formula):
                continue
            if _BLANK.fullmatch(formula.formula[1:-1].strip()):
                patches.append((formula.start, formula.end, r"\fillin"))
                continue
            if re.search(r"=[ \t]*\$$", formula.formula):
                blank = re.match(r"[ \t]*(_{3,})(?=[ \t]*(?:[。．.，,；;、]|$))", line[formula.end:])
                if blank and not any(mask[offset+formula.end:offset+formula.end+blank.end()]):
                    patches.append((formula.end+blank.start(1), formula.end+blank.end(1), r"\fillin"))
            match = re.search(r"=[ \t]*(" + _BLANK.pattern + r")\$$", formula.formula)
            if match:
                patches.append((formula.start+match.start(1), formula.end, r"$\fillin"))
    for left, right, content in sorted(patches, reverse=True):
        line = line[:left] + content + line[right:]
    return line


def _paired_pages(texts):
    # Never use example code, table cells, option bodies or math as heads.
    # A per-page scan also excludes unbalanced cross-page environments.
    sections, answers, scores = [], [], {}
    output, numbers = [], []
    in_key = False
    kind = None
    remaining = 0
    for text in texts:
        atomic, errors = _atomic_ranges(text)
        if errors:
            return None
        protected = sorted(atomic + _protected_ranges(text))
        mask = bytearray(len(text))
        for a, b in protected:
            mask[a:b] = b"\1" * (b - a)
        lines = []
        pos = 0
        for raw in text.split("\n"):
            offset = pos
            indent = len(raw) - len(raw.lstrip())
            start = offset + indent
            pos += len(raw) + 1
            if not raw.strip() or mask[start]:
                lines.append(raw)
                continue
            line = _plain_metadata_line(raw)
            compact = re.sub(r"\s+", "", line)
            # OCR can wrap printed counts and marks in inline math. Only a
            # whole section declaration may consume delimited integer atoms.
            if len(compact) <= 500 and (_SECTION.match(compact) or re.match(r"第[一二三四]部分", compact)):
                compact = _administrative_numeric_view(compact) or compact
            if compact in {"参考答案", "答案与解析", "参考答案与解析"}:
                if in_key or remaining or not numbers:
                    return None
                in_key = True
                numbers = []
                kind = None
                lines.append("参考答案")
                continue
            section = _section(compact)
            if section:
                ordinal, kind, count, tail = section
                if remaining or not count:
                    return None
                (answers if in_key else sections).append((kind, count))
                remaining = count
                lines.append(f"{ordinal}{kind}（{tail}）")
                continue
            if not in_key and not numbers and (compact == "数学" or _NOTICE.fullmatch(compact)
                    or re.fullmatch(r"20\d{2}[.．](?:0?[1-9]|1[012])", compact)):
                continue
            if not remaining and (_PART.fullmatch(compact.replace("**", ""))
                    or compact == "（考生务必将答案答在答题卡上，在试卷上作答无效）"
                    or in_key and _RUBRIC.fullmatch(compact)):
                continue
            if not in_key and kind == "填空题" and (r"\underline" in raw or "___" in raw):
                raw = _fill_blanks(raw, offset, mask)
            if not kind or not _HEAD.match(raw.lstrip()):
                lines.append(raw)
                continue
            # Fill answers can themselves contain ordered pairs. Only accept
            # additional headings outside protected spans following whitespace.
            matches = [m for m in _HEAD.finditer(raw) if (m.start() == indent
                       or in_key and kind != "解答题" and (raw[m.start()-1].isspace()
                           or raw.endswith((r"\quad", r"\qquad"), 0, m.start())))
                       and not mask[offset+m.start()]]
            if len(matches) > 100:
                return None
            for i, match in enumerate(matches):
                n = int(match[1])
                end = matches[i+1].start() if i+1 < len(matches) else len(raw)
                value = raw[match.end():end].strip()
                if i+1 < len(matches):
                    value = re.sub(r"(?<!\\)\\q?quad$", "", value).strip()
                score = _SCORE.match(value)
                if kind == "解答题" and not score:
                    lines.append(raw)  # Ordinary numbered subpart.
                    break
                if not remaining or n != len(numbers) + 1:
                    return None
                if not in_key and kind.endswith("选择题"):
                    value = re.sub(rf"^\$\({n}\)\$[ \t]+(?=已知|设|若|下列)", "", value)
                    # A lone opening answer slot immediately before a
                    # choices block is not part of the mathematical stem.
                    if (value.endswith("（") and value[:-1].count("（") == value.count("）")
                            and value[:-1].strip() and not mask[offset+len(raw.rstrip())-1]
                            and re.match(r"\s*(?:!\[[^\]\n]*\]\([^\n)]+\)\s*)?\\begin\{choices\}",
                                         text[pos:pos+768])):
                        value = value[:-1].rstrip()
                if score:
                    if in_key and scores.get(n) != score[2]:
                        return None
                    scores[n] = score[2]
                    value = value[score.end():].lstrip()
                elif in_key:
                    if not value or kind.endswith("选择题") and not re.fullmatch(r"(?:[A-D]|\$[A-D]\$)", value):
                        return None
                numbers.append(n)
                remaining -= 1
                lines.append(f"{n}． {value}")
        body = "\n".join(lines).strip()
        if output and not in_key and _CHOICE.match(body):
            previous = list(re.finditer(r"(?m)^(\d{1,3})． ", output[-1]))
            if previous:
                joined = _join_last_option(output[-1], body, int(previous[-1][1]))
                if joined:
                    output[-1], body = joined
        if not body:
            return None
        output.append(body)
    if (remaining or len(sections) < 2 or sections != answers or len(numbers) < 3
            or not any(kind.endswith("选择题") for kind, _ in sections)):
        return None
    return output, len(numbers)


_OPTION_NOTICE = re.compile(
    r"待核对[：:]第[（(]?(\d{1,3})[）)]?题(?:在)?本页(?:末|末尾)?"
    r"(?:仅|只)(?:见|有|显示)(?:前?三(?:个)?选项|(?:选项)?[（(]?A[）)]?[、，,]?[（(]?B[）)]?[、，,]?[（(]?C[）)]?(?:三(?:项|个选项))?)"
    r"[，,。；;](?:第四个选项|选项[（(]?D[）)]?|[（(]?D[）)]?项)"
    r"(?:(?:未出现|未显示|不)在本页|未在本页(?:出现|显示)|本页未(?:出现|显示))"
    r"(?:[；;，,](?:(?:按跨页规则)?未补写|按跨页(?:例外|规则)处理))?[。.]?")


def record_joined_options(pages, layout, joint_results):
    """Retire only a factual notice about a now proven fourth option.

    Never reinterpret an incomplete response as complete. A second
    warning, an unbound figure, or a missing adjacent page vetoes this.
    """
    from .pdf_import_figures import _refresh_issues
    changed = {}
    states = {p["page_index"]:p for p in layout["pages"]}
    for left, right in zip(pages,pages[1:]):
        index = left["page_number"]-1
        state = states.get(index,{})
        warnings = state.get("warnings",[])
        if (right["page_number"]!=index+2 or len(warnings)!=1 or state.get("status")!="checked"
                or states.get(index+1,{}).get("warnings") or any(
                    joint_results.get(i,{}).get("layout",{}).get("page_complete") is not True
                    for i in (index,index+1))):
            continue
        warning = _OPTION_NOTICE.fullmatch(re.sub(r"\s+","",warnings[0]))
        if not warning:
            continue
        issues = [i for i in layout.get("issues",[]) if i["page_index"]==index]
        if (len(issues)!=1 or issues[0].get("figure_ids") or issues[0].get("reason")!=warnings[0]
                or any(f.get("review_required") or not f.get("attached") for f in state.get("figures",[]))):
            continue
        n = int(warning[1])
        previous = left["markdown"]
        following = right["markdown"].partition("\n")[2].lstrip()
        heads = list(re.finditer(r"(?m)^(\d{1,3})． ",previous))
        if (not heads or int(heads[-1][1])!=n or previous.count(r"\begin{choices}")!=previous.count(r"\end{choices}")+1
                or not re.match(r"\\item [^\n]+\n\\end\{choices\}\s*"+str(n+1)+r"． ",following)
                or not _CHOICE.match(right["transcribed_markdown"].partition("\n")[2].lstrip())):
            continue
        slot = previous[heads[-1].start():]
        if (slot.count(r"\begin{choices}")!=1 or slot.count(r"\item")!=3
                or "待核对" in slot or "插图待补" in slot):
            continue
        report = layout["diagnostics"]
        report.setdefault("joined_option_notices",[]).append(
            {"page_number":index+1,"source_number":n,"warning":warnings[0]})
        state["warnings"]=[]
        changed[index]=state
    if changed:
        _refresh_issues(layout, changed)
    return bool(changed)


def numbered_transcript(pages):
    """Return a reproducible formatting projection or None. Keep raw pages."""
    if (not pages or len(pages) > 80 or sum(len(p["markdown"]) for p in pages) > 100_000
            or any(p["origin"] not in {"joint_vision", "regional_vision"} for p in pages)
            or not any("参考答案" in p["markdown"] or "答案与解析" in p["markdown"] for p in pages)):
        return None
    texts = []
    for i, page in enumerate(pages, 1):
        header, _, text = page["markdown"].partition("\n")
        if page["page_number"] != i or header != f"<!-- MATHBANK_PDF_PAGE:{i} -->":
            return None
        footer = rf"(?m)^[ \t]*第\s*{i}\s*页\s*/\s*共\s*{len(pages)}\s*页\s*\Z"
        if markdown_literal_ranges(text, include_links=False):
            return None
        texts.append(_choice_newlines(re.sub(footer, "", text).rstrip()))
    result = _paired_pages(texts)
    if not result:
        return None
    bodies, count = result
    return [f"<!-- MATHBANK_PDF_PAGE:{i} -->\n{_distribution_columns(body)}"
            for i, body in enumerate(bodies, 1)], count
