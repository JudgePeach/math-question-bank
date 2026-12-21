"""Local guards for source material that the PDF split model must not rewrite."""

from collections import Counter, defaultdict
import re
import unicodedata

from mathbank.content_locks import (
    _NUMBER, _PAGE_FOOTER, _formulas, _is_escaped, _math_key, _page_footer_ranges,
    _source_parts, markdown_literal_ranges, strip_source_answer_label,
)

_FRAC = re.compile(r"\\(?:dfrac|tfrac|frac)(?![A-Za-z])[ \t]*")
_HAN = re.compile(r"[\u3400-\u9fff]")
_ITEM = re.compile(r"\\item(?![A-Za-z])")
_CHOICE_ENV = re.compile(r"\\begin\{choices\}(?:\[[^\]\n]*\])?([\s\S]*?)\\end\{choices\}")
_LETTER = re.compile(r"(?m)^[ \t]*([A-D])[.．、][ \t]*")
_QUESTION = re.compile(r"^(\d{1,3})[.．、][ \t]*")
_FORBIDDEN = re.compile(r"\\(?:text|mbox|verb|operatorname)(?![A-Za-z])")
_ANSWER_LINE = re.compile(r"(?m)^[ \t]*【答案】[ \t]*([^\n]+)")
_EXPLANATION = re.compile(r"(?m)^[ \t]*【(?:解析|详解|解答)】")
_TEACHING_NOTES = re.compile(r"(?m)^[ \t]*【(?:标注|知识点|素养|方法)】")


def _footer_lines(text):
    """Only actual page counters, never accompanying notices or examples."""
    if "页" not in text or "共" not in text:
        return []
    from .source_metadata import _atomic_ranges

    atomic, issues = _atomic_ranges(text)
    if issues:
        return []
    protected = atomic + markdown_literal_ranges(text)
    result = []
    for start, end in _page_footer_ranges(text):
        line = text[start:end]
        if not _PAGE_FOOTER.fullmatch(line) or any(start < b and end > a for a, b in protected):
            continue
        number, total = re.findall(r'\d+', line)
        if max(len(number), len(total)) <= 5 and 0 < int(number) <= int(total):
            result.append((start, end, (int(number), int(total))))
    return result


def _remove_footers(text, ranges):
    for start, end in reversed(ranges):
        left, right = text[:start].rstrip("\r\n"), text[end:].lstrip("\r\n")
        text = left + ("\n\n" if left and right else "") + right
    return text


def _restore_axis_label(original, output, number):
    """Restore a lost noun after a coordinate formula, never infer an axis."""
    from .source_metadata import _atomic_ranges

    if "轴" not in original or original.count("轴") != output.count("轴") + 1:
        return output

    def body(value):
        value = value.strip()
        heading = _NUMBER.match(value)
        if heading:
            if int(heading[1] or heading[2]) != number:
                return None
            value = value[heading.end():]
        return strip_source_answer_label(value).strip()

    before, after = body(original), body(output)
    if not before or not after:
        return output
    expected = _formulas(original, literal_ranges=markdown_literal_ranges(original))
    actual = _formulas(output, literal_ranges=markdown_literal_ranges(output))
    if not expected or [_math_key(f.formula) for f in expected] != [_math_key(f.formula) for f in actual]:
        return output
    # An otherwise identical field fixes the occurrence even when the formula
    # occurs more than once. Keep the splitter's whitespace, images and TeX.
    a, b = "".join(before.split()), "".join(after.split())
    if len(a) != len(b) + 1:
        return output
    pos = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(b))
    if a[pos] != "轴" or a[pos+1:] != b[pos:]:
        return output
    for src, dst in zip(expected, actual):
        if not re.match(r"[ \t]*轴", original[src.end:]):
            continue
        tokens = _math_key(src.formula)
        if not tokens or tokens[-1] not in {"x", "y", "z"}:
            continue
        if "".join(original[src.end:].split()) != a[pos:]:
            continue
        for value, offset in ((original, src.end), (output, dst.end)):
            atomic, issues = _atomic_ranges(value)
            if issues or any(left <= offset < right for left, right in atomic + markdown_literal_ranges(value)):
                return output
        # Keep an existing space between a formula and its following noun.
        offset = dst.end
        while offset < len(output) and output[offset] in " \t":
            offset += 1
        candidate = output[:offset] + "轴" + output[offset:]
        if "".join((body(candidate) or "").split()) == a:
            return candidate
    return output


def protect_pdf_card_text(questions, source, diagnostics, source_pages, page_numbers):
    """Repair only the card, against an exact page/field receipt, never the transcript."""
    from .pdf_source_verify import _source_baseline

    if not source_pages or not diagnostics.get("source_matches"):
        return
    try:
        baseline = _source_baseline(source_pages, page_numbers)
    except ValueError:
        return
    if baseline["markdown"] != source:
        return
    footers = {}
    for page, start, _, text in baseline["ranges"]:
        for a, b, key in _footer_lines(text):
            if not text[b:].strip() and key[0] == page:
                footers[start + a, start + b] = key

    matches = diagnostics["source_matches"]
    owners = Counter((m["field"], m["source_number"]) for m in matches)
    fields = Counter((m["question_index"], m["field"]) for m in matches)
    for m in matches:
        i, field, number = m["question_index"], m["field"], m["source_number"]
        start, end = m["source_start"], m["source_end"]
        if (type(i) is not int or not 0 <= i < len(questions) or type(number) is not int or number < 1
                or field not in {"content", "answer_markdown"} or fields[i, field] != 1
                or owners[field, number] != 1 or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(source)
                or source[start:end] != m["source_excerpt"]):
            continue
        output = questions[i].get(field) or ""
        if not output or max(len(output), end - start) > 40000:
            continue
        heading = _NUMBER.match(output.lstrip())
        if heading and int(heading[1] or heading[2]) != number:
            continue
        original = m["source_excerpt"]
        candidates = _footer_lines(original) if footers else []
        originals = Counter(key for _, _, key in candidates)
        owned = {key: (a, b) for a, b, key in candidates
                 if footers.get((start + a, start + b)) == key and originals[key] == 1}
        lines = _footer_lines(output) if owned else []
        counts = Counter(key for _, _, key in lines)
        remove = [(a, b) for a, b, key in lines if key in owned and counts[key] == 1]
        clean = _remove_footers(output, remove)
        if not clean.strip():
            continue
        fixed = _restore_axis_label(_remove_footers(original, sorted(owned.values())), clean, number)
        if fixed != output:
            questions[i][field] = fixed
            diagnostics.setdefault("pdf_card_text_repairs", []).append({
                "question_index": i, "source_number": number, "field": field,
                "footer_count": len(remove), "axis_label_restored": fixed != clean,
            })


def _group(text, start):
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    for at in range(start, len(text)):
        if _is_escaped(text, at):
            continue
        if text[at] == "{":
            depth += 1
        elif text[at] == "}":
            depth -= 1
            if not depth:
                return at
    return None


def _fraction(text, start):
    command = _FRAC.match(text, start)
    if not command:
        return None
    first = _group(text, command.end())
    if first is None:
        return None
    second = first + 1
    while second < len(text) and text[second] in " \t":
        second += 1
    stop = _group(text, second)
    if stop is None:
        return None
    return command.end() + 1, first, second + 1, stop


def _complete_fraction(inner):
    """A bounded, fully braced fraction, including complete nested fractions."""
    fractions = list(_FRAC.finditer(inner))
    if not fractions or len(fractions) > 12 or fractions[0].start() != 0:
        return False
    for match in fractions:
        bounds = _fraction(inner, match.start())
        if not bounds or _is_escaped(inner, match.start()):
            return False
        a, b, c, d = bounds
        if (not inner[a:b].strip() or not inner[c:d].strip()
                or match.start() == 0 and d+1 != len(inner)):
            return False
    return True


def clean_empty_fraction_wrappers(source):
    """Unwrap a complete inner fraction; never infer a missing operand."""
    patches = []
    unresolved = 0
    for span in _formulas(source, literal_ranges=markdown_literal_ranges(source)):
        formula = source[span.start:span.end]
        if _FORBIDDEN.search(formula) or len(formula) > 3000:
            continue
        covered_until = 0
        for match in _FRAC.finditer(formula):
            if match.start() < covered_until or _is_escaped(formula, match.start()):
                continue
            bounds = _fraction(formula, match.start())
            if not bounds:
                continue
            left, right, denominator, end = bounds
            if formula[denominator:end].strip():
                continue
            inner = formula[left:right].strip()
            if _complete_fraction(inner):
                patches.append((span.start + match.start(), span.start + end + 1, inner))
                covered_until = end + 1
            else:
                unresolved += 1
    for start, end, value in reversed(patches):
        source = source[:start] + value + source[end:]
    return source, len(patches), unresolved


def _anchor(text):
    first_line = text.lstrip().partition("\n")[0]
    return "".join(_HAN.findall(first_line[:200]))


def _same_stem(first, second):
    a, b = _anchor(first), _anchor(second)
    # Require an actual common phrase, independent of the model's numbering.
    return min(len(a), len(b)) >= 10 and a[:min(len(a), len(b), 20)] == b[:min(len(a), len(b), 20)]


def _choices(value):
    candidates = list(_CHOICE_ENV.finditer(value))
    if len(candidates) == 1:
        env = candidates[0]
        choices = list(_ITEM.finditer(env[1]))
        if len(choices) == 4:
            return [(env.start(1) + choice.end(),
                     env.start(1) + choices[i+1].start() if i+1 < 4 else env.end(1))
                    for i, choice in enumerate(choices)]
        return None
    choices = list(_LETTER.finditer(value))
    if [m[1] for m in choices] != list("ABCD"):
        return None
    return [(choice.end(), choices[i+1].start() if i+1 < 4 else len(value))
            for i, choice in enumerate(choices)]


def _set_option(value, option, replacement):
    bounds = _choices(value)
    if bounds is None:
        return None
    left, right = bounds[ord(option) - ord("A")]
    if right <= left:
        return None
    return value[:left] + " " + replacement + "\n" + value[right:]


def _physical_question_lines(page):
    lines = []
    for block in page.get_text("dict", flags=0).get("blocks", []):
        for line in block.get("lines", []):
            lines.append((line["bbox"], "".join(span["text"] for span in line["spans"]).strip()))
    result = []
    for box, text in lines:
        head = _QUESTION.match(text)
        if not head:
            continue
        stem = text[head.end():]
        if not stem:
            next_lines = [(b, value) for b, value in lines
                          if 0 <= b[0] - box[2] <= 24 and abs(b[1] - box[1]) <= 2
                          and len(_anchor(value)) >= 10]
            if len(next_lines) == 1:
                stem = next_lines[0][1]
        if len(_anchor(stem)) >= 10:
            result.append((box, int(head[1]), stem))
    return result


def _stroked_cells(page):
    drawings = page.get_drawings()
    if len(drawings) > 4500:
        return []
    return [item[1] for drawing in drawings if drawing["type"] == "s"
            for item in drawing["items"] if item[0] == "re"
            and 12 <= item[1].width <= page.rect.width * .5
            and 8 <= item[1].height <= page.rect.height * .12]


def find_choice_grids(page):
    """Recognize a local ruled grid to the right of a unique physical option."""
    if page.rotation:
        return []
    cells = _stroked_cells(page)
    if not 4 <= len(cells) <= 240:
        return []
    words = page.get_text("words")
    labels = [w for w in words if re.fullmatch(r"[A-D][.．、]", w[4])]
    heads = _physical_question_lines(page)
    result = []
    for word in labels:
        x0, y0, x1, y1, label = word[:5]
        center = (y0 + y1) / 2
        starts = [c for c in cells if 0 <= c.x0-x1 <= 18 and c.y0 <= center <= c.y1]
        if len(starts) != 1:
            continue
        cell = starts[0]
        top = sorted((c for c in cells if abs(c.y0-cell.y0) < 1 and abs(c.y1-cell.y1) < 1
                      and c.x0 >= cell.x0-.5), key=lambda c: c.x0)
        if not 2 <= len(top) <= 12 or any(not -.5 <= b.x0-a.x1 <= 2 for a, b in zip(top, top[1:])):
            continue
        bottom = cell.y1
        row_count = 1
        while row_count < 8:
            below = [[c for c in cells if 0 <= c.y0-bottom <= 2
                      and abs(c.x0-a.x0)<1 and abs(c.x1-a.x1)<1] for a in top]
            if not all(len(row)==1 for row in below):
                break
            next_bottom = below[0][0].y1
            if any(abs(row[0].y1 - next_bottom) >= 1 for row in below):
                break
            bottom = next_bottom
            row_count += 1
        if row_count < 2:
            continue
        owners = sorted((h for h in heads if h[0][1] < y0 and abs(h[0][0]-x0)<42),
                        key=lambda h: h[0][1], reverse=True)
        if not owners or y0 - owners[0][0][1] > page.rect.height*.35:
            continue
        _, number, stem = owners[0]
        box = [cell.x0-.7, cell.y0-.7, top[-1].x1+.7, bottom+.7]
        dimensions = (page.rect.width, page.rect.height)*2
        result.append({"question_number": number, "stem": stem, "option": label[0],
                       "bbox": [round(x * 1000 / d,4) for x,d in zip(box, dimensions)]})
    counts=Counter((x["question_number"],x["option"]) for x in result)
    return [x for x in result if counts[(x["question_number"],x["option"])] == 1]


def protect_choice_grids(layout, document, *, crop, check_cancelled):
    """Bind option tables and composite picture choices before paper splitting."""
    from .pdf_picture_choices import split_picture_choices

    split_picture_choices(layout, document, crop=crop, check_cancelled=check_cancelled)
    for index, page_state in enumerate(layout["pages"]):
        check_cancelled()
        text = layout["page_texts"][index]
        if not page_state.get("candidates") or not text:
            continue
        page = document[page_state["page_index"]]
        try:
            grids = find_choice_grids(page)
        except (ValueError, TypeError, RuntimeError):
            continue
        if not grids:
            continue
        parts = [part for part in _source_parts(text, []) if part.field == "content"]
        patches = {}
        for grid in grids:
            matches = [part for part in parts if part.number == grid["question_number"]
                       and _same_stem(grid["stem"], part.text)]
            if len(matches) != 1 or _choices(matches[0].text) is None:
                continue
            part = matches[0]
            count = sum(f.get("kind") == "choice_table" for f in page_state["figures"])
            figure_id = f"p{page_state['page_index'] + 1}-grid{count + 1}"
            check_cancelled()
            asset = crop(page, grid["bbox"], figure_id)
            link = f"![选项表格]({asset})"
            part_key = (part.source_start, part.source_end)
            replacement = _set_option(patches.get(part_key, part.text), grid["option"], link)
            if replacement is None:
                continue
            patches[part_key] = replacement
            page_state["figures"].append({"id": figure_id, "page_index": page_state["page_index"],
                "bbox": grid["bbox"], "image_path": asset, "attached": True,
                "kind": "choice_table", "option": grid["option"], "stem": grid["stem"],
                "question_number": grid["question_number"], "review_reasons": []})
        for (left, right), value in sorted(patches.items(), reverse=True):
            text = text[:left] + value + text[right:]
        layout["page_texts"][index] = text


def _choice_stem_identity(value):
    stem = re.split(r"\\begin\{choices\}|(?m:^[ \t]*A[.．、])", value, maxsplit=1)[0].strip()
    start = _NUMBER.match(stem)
    if start:
        stem = stem[start.end():]
    stem = unicodedata.normalize("NFKC", stem)
    stem = re.sub(r"\\(?:left|right)(?![A-Za-z])", "", stem)
    stem = re.sub(r"\\(?:dfrac|tfrac)(?![A-Za-z])", lambda _m: r"\frac", stem)
    stem = re.sub(r"\\(?:[,;!:]|quad(?![A-Za-z])|qquad(?![A-Za-z]))", "", stem)
    stem = re.sub(r"\\([lg])eqslant(?![A-Za-z])", r"\\\1eq", stem)
    stem = re.sub(r"\\mid(?![A-Za-z])", "|", stem)
    return re.sub(r"\s+", "", stem).rstrip("。.")


def restore_dropped_choice_blocks(questions, parts):
    """Restore the complete four-option source block, for an exact unique stem."""
    candidates = defaultdict(list)
    all_stems = Counter()
    for part in parts:
        stem = _choice_stem_identity(part.text)
        if not stem:
            continue
        all_stems[stem] += 1
        match = _CHOICE_ENV.search(part.text)
        bounds = _choices(part.text) if match else None
        if (part.number is not None and bounds
                and all(part.text[a:b].strip() for a, b in bounds)):
            candidates[stem].append(match[0])
    output = [(q, _choice_stem_identity(q.get("content") or "")) for q in questions]
    output_counts = Counter(stem for _, stem in output)
    restored = 0
    for question, stem in output:
        if len(stem) < 12 or all_stems[stem] != 1 or output_counts[stem] != 1:
            continue
        blocks = candidates.get(stem, [])
        content = question.get("content") or ""
        if (len(blocks) != 1 or question.get("question_type") not in {"single_choice", "multi_choice", "multiple_choice"}
                or re.search(r"\\(?:begin\{choices\}|item\b)|(?m:^[ \t]*[A-D][.．、])", content)):
            continue
        question["content"] = content.rstrip() + "\n\n" + blocks[0]
        restored += 1
    return restored



def _restore_choice_tails(questions, parts):
    """Restore lost option prose only when every other slot agrees exactly."""
    from .source_metadata import _atomic_ranges

    sources = defaultdict(list)
    for part in parts:
        sources[_choice_stem_identity(part.text)].append(part)
    counts = Counter(_choice_stem_identity(q.get("content") or "") for q in questions)
    numbers = Counter(p.number for p in parts)
    recovered = []
    for index, question in enumerate(questions):
        actual = question.get("content") or ""
        key = _choice_stem_identity(actual)
        if (len(key) < 12 or counts[key] != 1 or len(sources[key]) != 1
                or question.get("question_type") not in {"single_choice", "multi_choice", "multiple_choice"}):
            continue
        part = sources[key][0]
        original = part.text.strip()
        header = _NUMBER.match(original)
        if not header or not part.number or numbers[part.number] != 1 or max(len(original), len(actual)) > 16000:
            continue
        original = original[header.end():].strip()
        if (any(token in original+actual for token in ("![", "插图待补", "<", "\\includegraphics",
                                                         "待核对", "\\verb", "\\begin{tabular", "\\correct"))
                or markdown_literal_ranges(original) or markdown_literal_ranges(actual)
                or _atomic_ranges(original)[1] or _atomic_ranges(actual)[1]):
            continue
        a, b = _CHOICE_ENV.search(original), _CHOICE_ENV.search(actual)
        if (not a or not b or original[:a.start()].strip() != actual[:b.start()].strip()
                or original[a.end():].strip() or actual[b.end():].strip()
                or original.count(r"\begin{choices}") != 1 or actual.count(r"\begin{choices}") != 1):
            continue
        expected, received = _choices(original), _choices(actual)
        if (not expected or not received or a[1].partition(r"\item")[0].strip()
                or b[1].partition(r"\item")[0].strip() or original[a.start():a.start(1)] != actual[b.start():b.start(1)]):
            continue
        edits = []
        for n, ((x, y), (left, right)) in enumerate(zip(expected, received)):
            full = original[x:y].strip()
            short = actual[left:right].strip()
            if not short:
                break
            if short == full:
                continue
            # A complete math token followed by omitted Chinese prose.
            # Never complete a number, sign, inequality or bare variable.
            formulas = _formulas(short)
            suffix = full[len(short):].strip()
            if (not full.startswith(short) or len(formulas) != 1 or formulas[0].formula != short
                    or not _HAN.match(suffix) or "\n" in suffix or len(suffix) > 400
                    or suffix.count("$") % 2 or re.search(r"\\(?:begin|end|item)\b", suffix)):
                break
            edits.append((left+actual[left:right].index(short)+len(short), full[len(short):], "ABCD"[n]))
        else:
            if 1 <= len(edits) <= 2:
                for pos, tail, _ in reversed(edits):
                    actual = actual[:pos]+tail+actual[pos:]
                question["content"] = actual
                recovered.append({"question_index": index, "source_number": part.number,
                                  "options": [letter for _, _, letter in edits]})
    return recovered


def _inline_body(text):
    """Keep every math token, option, image URL and condition in the key."""
    if not text or len(text) > 16000 or markdown_literal_ranges(text, include_links=False):
        return ""
    text = _NUMBER.sub("", text.strip(), count=1) if _NUMBER.match(text.strip()) else text.strip()
    if len(text) < 10 or not _HAN.search(text):
        return ""
    text = text.replace(r"$\fillin$", r"\fillin").replace("![插图](/static/", "![](/static/")
    # Ignore whitespace next to a math delimiter in prose only. Preserve
    # command boundaries, math spacing, image names and adjacent digits.
    formulas = _formulas(text)
    cursor, key = 0, []
    for formula in formulas:
        prose = text[cursor:formula.start].strip()
        key.append((re.sub(r"\n{2,}", "\n", prose), formula.formula))
        cursor = formula.end
    key.append((re.sub(r"\n{2,}", "\n", text[cursor:].strip()), ""))
    return tuple(key)


def enforce_source_fields(questions, source, layout):
    """Use uniquely associated explicit source answer blocks and table crops."""
    from .import_formula_review import has_formula_gap

    report = {"answer_blocks_restored": 0, "choice_tables_restored": 0}
    annotated = {}
    for index, part in enumerate(_source_parts(source, [])):
        if part.field == "content":
            annotated[index] = (part, None)
        elif part.field == "answer_markdown" and part.owner in annotated:
            declared = _ANSWER_LINE.match(part.text.lstrip())
            if not declared or not _EXPLANATION.search(part.text, declared.end()):
                continue
            # The whole labelled original block is read-only. Teaching tags
            # and page markers aren't part of the solution.
            note = _TEACHING_NOTES.search(part.text, declared.end())
            value = part.text[:note.start() if note else len(part.text)].strip()
            if len(value) <= 12000 and len(list(_ANSWER_LINE.finditer(value))) == 1:
                annotated[part.owner] = (annotated[part.owner][0], value)
    table_figures = [f for page in layout["pages"] for f in page["figures"] if f.get("kind") == "choice_table"]
    # A common Chinese prefix says nothing about the variables, signs or
    # option order. Match the entire stem, and count unlabelled peers too.
    by_body = defaultdict(list)
    for q in questions:
        by_body[_inline_body(q.get("content") or "")].append(q)
    owners = Counter(_inline_body(part.text) for part, _ in annotated.values())
    for part, value in annotated.values():
        if value is None:
            continue
        key = _inline_body(part.text)
        if not key or owners[key] != 1 or len(by_body[key]) != 1:
            continue
        question = by_body[key][0]
        output = (question.get("content") or "").strip()
        heading = _NUMBER.match(output)
        if (heading and int(heading[1] or heading[2]) != part.number
                or question.get("source_number") not in (None, part.number)):
            continue
        # OCR placeholders are not printed evidence. Reapplying them here
        # can destroy a clean answer after a successful visual recheck.
        answer = (question.get("answer_markdown") or "").strip()
        if has_formula_gap(value) and answer:
            # If the text is already identical except for explicit headings,
            # restore those headings without introducing any new defect.
            plain = re.sub(r"(?m)^【(?:答案|解析|解答|详解)】[ \t]*", "", value)
            if plain != answer or not has_formula_gap(answer):
                continue
        if question.get("answer_markdown") != value:
            question["answer_markdown"] = value
            report["answer_blocks_restored"] += 1
    for item in table_figures:
        matches = [q for q in questions if _same_stem(item["stem"],q.get("content") or "")]
        if len(matches)!=1 or sum(_same_stem(part.text,matches[0].get("content") or "")
                                  for part, _ in annotated.values())!=1:
            continue
        question=matches[0]
        value=question.get("content") or ""
        url=item["image_path"]
        expected=f"![选项表格]({url})"
        updated=_set_option(value,item["option"],expected)
        if updated is not None and updated != value:
            question["content"]=updated
            report["choice_tables_restored"] += 1
    stems = [part for part, _ in annotated.values()]
    tails = _restore_choice_tails(questions, stems)
    if tails:
        report["choice_tails_restored"] = tails
    blocks_added = restore_dropped_choice_blocks(questions, stems)
    if blocks_added:
        report["choice_blocks_restored"] = blocks_added
    return report


def audit_pdf_cards(questions, diagnostics, source_pages):
    """Check the final cards independently of model success or review eligibility."""
    from .question_assets import embedded_question_assets
    from .pdf_transcript_quality import assess_pdf_transcript_quality
    from .import_formula_review import widespread_command_damage

    if diagnostics.get("pdf_partial_checkpoint"):
        return  # The recovery merge may retain previously edited cards.
    positions = defaultdict(list)
    for item in diagnostics.get("source_matches", []):
        positions[item["question_index"], item["field"]].append(item.get("source_number"))
    pairs = diagnostics.get("pdf_answer_pairs", {}).get("pairs", [])
    separate = {p["question_index"]: p["source_number"] for p in pairs}
    figures = {f["image_path"] for page in source_pages for f in page.get("figures", [])
               if f.get("attached") and f.get("image_path")}
    referenced = set()
    stems = Counter(n for (_, field), nums in positions.items() if field == "content"
                    for n in nums if type(n) is int and n > 0)
    report = {"cards": len(questions), "located_stems": 0, "answers": 0, "located_answers": 0,
              "attached_figures": len(figures), "issues": []}
    expected = diagnostics.get("pdf_numbered_exam", {}).get("paired_questions")
    if type(expected) is int and 0 < expected <= 999:
        report["paired_questions"] = expected

    for i, question in enumerate(questions):
        def flag(code, message):
            report["issues"].append({"question_index": i, "code": code})
            review = question.setdefault("source_review", {})
            review["required"] = True
            if message not in review.setdefault("reasons", []):
                review["reasons"].append(message)

        numbers = positions[i, "content"]
        number = numbers[0] if len(numbers) == 1 and stems[numbers[0]] == 1 else None
        report["located_stems"] += int(number is not None)
        content = question.get("content") or ""
        answer = question.get("answer_markdown") or ""
        if answer.strip():
            report["answers"] += 1
            answers = positions[i, "answer_markdown"]
            if number is not None and (answers == [number] or separate.get(i) == number):
                report["located_answers"] += 1
            if number is not None and answers and answers != [number]:
                flag("answer_number", "题干与原解的题号不一致，请核对是否串题。")
        elif number is not None and "paired_questions" in report:
            flag("missing_answer", "原卷有对应答案，题卡答案为空，请对照原页。")
        if "choices" in content and assess_pdf_transcript_quality(content)["retryable_failure"]:
            flag("choice_structure", "选择题选项为空或边界异常，请核对选项。")
        if widespread_command_damage(content) or widespread_command_damage(answer):
            flag("math_commands", "多个公式命令疑似被换行截断，请对照原页。")
        paths = set(embedded_question_assets(content, answer))
        referenced.update(paths)
        if any(f.get("image_path") and f["image_path"] not in paths
               for f in question.get("pdf_source_figures", [])):
            flag("figure_reference", "已归位的配图未在本题题干或原解中引用，请核对。")
    report["unreferenced_figures"] = len(figures - referenced)
    diagnostics["pdf_card_audit"] = report
