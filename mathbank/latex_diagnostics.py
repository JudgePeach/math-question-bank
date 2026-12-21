"""Safe extraction and local explanation of XeLaTeX compile errors."""

from __future__ import annotations

import re
from typing import Any


_COMMAND_PACKAGES = {
    "cancel": "cancel",
    "bcancel": "cancel",
    "xcancel": "cancel",
    "cancelto": "cancel",
    "ce": "mhchem",
    "includegraphics": "graphicx",
    "qty": "siunitx",
    "SI": "siunitx",
    "si": "siunitx",
    "coloneqq": "mathtools",
    "xrightarrow": "amsmath",
    "xleftarrow": "amsmath",
    "xlongequal": "extarrows",
}

_FILE_ERROR = re.compile(
    r"(?m)^(?P<file>(?:[A-Za-z]:)?[^:\r\n]+\.(?:tex|sty|cls)):(?P<line>\d+):[ \t]*(?P<error>[^\r\n]+)"
)
_MISSING_GLYPH = re.compile(
    r"Missing character:\s*There is no\s+(?P<character>.*?)\s*"
    r"(?:\((?P<codepoint>U\+[0-9A-Fa-f]{4,8})\)\s*)?in font\s+",
    re.DOTALL,
)
_FIELD_LABELS = {"content": "题干", "answer_markdown": "参考答案与解析",
                 "figure": "插图", "solution_space": "作答留白"}


def extract_missing_glyphs(log_text: str) -> list[dict[str, Any]]:
    """Read actual XeTeX glyph-loss messages, without guessing from Unicode.

    XeTeX wraps font specifications at the log line width. A normal warning
    has no source location; only a file-line error or its own strict-error
    ``l.N`` context can supply one. Duplicated stdout/log evidence is deduped.
    """
    log = str(log_text or "")
    matches = list(_MISSING_GLYPH.finditer(log))
    results: list[dict[str, Any]] = []
    seen = set()
    for index, match in enumerate(matches):
        limit = min(len(log), match.end() + 1200)
        if index + 1 < len(matches):
            limit = min(limit, matches[index + 1].start())
        after = log[match.end():limit]
        terminal = re.search(r"[!.][ \t]*(?=\r?$)", after, re.MULTILINE)
        terminator = terminal.start() if terminal else -1
        # Normal warnings end in '!', strict errors end in '.'. Both may hard
        # wrap in the middle of the font name. Never consume TeX's next context.
        font = after[:terminator] if terminator >= 0 else after.splitlines()[0] if after else ""
        font = "".join(font.splitlines()).strip()[:500]
        line_start = log.rfind("\n", 0, match.start()) + 1
        prefix = log[line_start:match.start()]
        file_location = _FILE_ERROR.match(log, line_start)
        line_number = None
        if file_location and file_location.start() <= match.start() < file_location.end():
            filename = file_location.group("file").replace("\\", "/").rsplit("/", 1)[-1]
            if filename == "paper.tex":
                line_number = int(file_location.group("line"))
        elif prefix.strip() == "!":
            # A warning followed later by an unrelated error's l.N must not
            # inherit that location. Only strict Missing-character errors do.
            strict_context = after[terminal.end():] if terminal else after
            strict_context = re.split(r"(?m)^! |^.*\.(?:tex|sty|cls):\d+:", strict_context, maxsplit=1)[0]
            source_line = re.search(r"(?m)^l\.(\d+)(?:\s|$)", strict_context)
            if source_line:
                line_number = int(source_line.group(1))
        codepoint = (match.group("codepoint") or "").upper()
        character = match.group("character").strip()
        if not codepoint and len(character) == 1:
            codepoint = f"U+{ord(character):04X}"
        if len(character) > 8:
            try:
                character = chr(int(codepoint[2:], 16))
            except (ValueError, OverflowError):
                character = character[:8]
        key = (character, codepoint, font, line_number)
        if key in seen:
            continue
        seen.add(key)
        results.append({"character": character, "codepoint": codepoint,
                        "font": font, "line_number": line_number})
    return results


def _error_matches(log: str) -> list[re.Match]:
    return sorted([*_FILE_ERROR.finditer(log), *re.finditer(r"(?m)^!\s*([^\r\n]+)", log)],
                  key=lambda match: match.start())


def first_latex_error_offset(log_text: str) -> int | None:
    """Shared with log truncation: preserve the first error in either format."""
    matches = _error_matches(str(log_text or ""))
    return matches[0].start() if matches else None


def _first_error_block(log_text: str) -> tuple[str, int | None, str, str]:
    log = str(log_text or "")
    matches = _error_matches(log)
    if not matches:
        return "LaTeX 编译器返回了错误", None, "", log[:1600]
    first = matches[0]
    end = min(first.start() + 3200, matches[1].start() if len(matches) > 1 else len(log))
    block = log[first.start():end].strip()
    block = re.split(r"(?m)^(?:No pages of output\.|Transcript written on |This is XeTeX|Here is how much)",
                     block, maxsplit=1)[0].rstrip()
    file_error = _FILE_ERROR.match(log, first.start())
    line_match = re.search(r"(?m)^l\.(\d+)[ \t]*(.*)$", block)
    if file_error:
        filename = file_error.group("file").replace("\\", "/").rsplit("/", 1)[-1]
        line_number = int(file_error.group("line")) if filename == "paper.tex" else None
        line_text = line_match.group(2).strip() if line_match else ""
        return file_error.group("error").strip(), line_number, line_text, block
    return (first.group(1).strip(), int(line_match.group(1)) if line_match else None,
            line_match.group(2).strip() if line_match else "", block)


def _source_details(tex_content: str, line_number: int | None, radius: int = 3) -> dict[str, str]:
    empty = {"source_context": "", "question_id": "", "question_number": "", "field": "", "error_excerpt": ""}
    if not line_number:
        return empty
    lines = str(tex_content or "").splitlines()
    if not lines or not 1 <= line_number <= len(lines):
        return empty
    line_index = line_number - 1
    start = max(0, line_index - radius)
    end = min(len(lines), line_index + radius + 1)
    details = dict(empty)
    explicit_ends = any(re.fullmatch(r"%\s*MathBank-Question-End\s*", line.strip()) for line in lines)
    for index, line in enumerate(lines[:line_index + 1]):
        stripped = line.strip()
        marker = re.fullmatch(r"%\s*MathBank-Question-ID:\s*(\d+)\s*", stripped)
        if marker:
            details.update(question_id=marker.group(1), question_number="", field="content")
            start = max(start, index)
        elif re.fullmatch(r"%\s*MathBank-Question-End\s*", stripped) or stripped == r"\end{document}":
            details.update(question_id="", question_number="", field="")
        elif details["question_id"]:
            number = re.fullmatch(r"%\s*MathBank-Question-Number:\s*(\d+)\s*", stripped)
            field = re.fullmatch(r"%\s*MathBank-Field:\s*([a-z_]+)\s*", stripped)
            if number:
                details["question_number"] = number.group(1)
            elif field and field.group(1) in _FIELD_LABELS:
                details["field"] = field.group(1)
            elif not explicit_ends and re.fullmatch(r"\\end\{(?:question|problem|solution)\}", stripped):
                # Legacy documents have no explicit scopes. An error after a
                # closed question cannot safely inherit that question's ID.
                details.update(question_id="", question_number="", field="")
    for index in range(line_index + 1, end):
        if re.match(r"%\s*MathBank-Question-(?:ID:|End)", lines[index].strip()):
            end = index
            break
    details["source_context"] = "\n".join(f"{index + 1}: {lines[index]}" for index in range(start, end))[:3000]
    details["error_excerpt"] = lines[line_index].strip()[:600]
    return details


def _source_context(tex_content: str, line_number: int | None, radius: int = 3) -> tuple[str, str]:
    details = _source_details(tex_content, line_number, radius)
    return details["source_context"], details["question_id"]


def _runaway_question_scope(log_text: str, tex_content: str, error: str) -> dict[str, Any] | None:
    """Locate only an unfinished captured exam environment, never a loose log marker.

    A missing closing group can make exam-zh consume the rest of the input
    without a source line. The last runtime scope is useful only for this exact
    scanning failure and only when its ID, number, field and environment agree
    with a complete generated scope in the source. It proves a question range,
    not a position inside the question or the meaning of a malformed formula.
    """
    environment_error = re.fullmatch(
        r"File ended while scanning use of\s+\\environment\s+(question|problem|solution)\s*\.?",
        error.strip(), re.IGNORECASE,
    )
    if not environment_error:
        return None
    log = str(log_text or "")
    runaway = re.search(r"(?m)^Runaway argument\?\s*\n(?P<context>[\s\S]*?)(?=^!|\Z)", log)
    fatal = re.search(r"(?m)^!\s*" + re.escape(error.strip()) + r"\s*$", log)
    if not runaway or not fatal or runaway.start() > fatal.start():
        return None
    active = None
    event_pattern = re.compile(
        r"(?m)^MathBank-Question-(?:Start: (?P<id>\d+) (?P<number>\d+) "
        r"(?P<field>content|answer_markdown)|Finish: (?P<finish>\d+))\s*$"
    )
    preserved_events = log.rsplit("\nMathBank compilation scope events:\n", 1)
    event_log = preserved_events[1] if len(preserved_events) == 2 else log[:fatal.start()]
    for event in event_pattern.finditer(event_log):
        if event.group("id"):
            active = (event.group("id"), event.group("number"), event.group("field"))
        elif active and event.group("finish") == active[0]:
            active = None
        else:
            # A mismatched finish is not evidence for any earlier question.
            active = None
    if not active:
        return None
    question_id, question_number, field = active
    environment = environment_error.group(1).lower()
    if (field == "answer_markdown") != (environment == "solution"):
        return None
    lines = str(tex_content or "").splitlines()
    id_line = f"% MathBank-Question-ID: {question_id}"
    starts = [index for index, line in enumerate(lines) if line.strip() == id_line]
    verified = []
    start_command = rf"\typeout{{MathBank-Question-Start: {question_id} {question_number} {field}}}"
    finish_command = rf"\typeout{{MathBank-Question-Finish: {question_id}}}"
    for start in starts:
        end = next((index for index in range(start + 1, len(lines))
                    if re.match(r"%\s*MathBank-Question-(?:ID:|End)", lines[index].strip())), len(lines))
        scope = [line.strip() for line in lines[start:end]]
        if (end == len(lines) or lines[end].strip() != "% MathBank-Question-End"
                or scope.count(f"% MathBank-Question-Number: {question_number}") != 1
                or scope.count(start_command) != 1 or scope.count(finish_command) != 1):
            continue
        runtime_start = start + scope.index(start_command)
        runtime_finish = start + scope.index(finish_command)
        if runtime_finish <= runtime_start:
            continue
        previous_field = next((line for line in reversed(scope[:scope.index(start_command)])
                               if line.startswith("% MathBank-Field:")), "")
        if previous_field != f"% MathBank-Field: {field}":
            continue
        following = next((line.strip() for line in lines[runtime_start + 1:runtime_finish]
                          if line.strip() and not line.strip().startswith("%")
                          and line.strip() != r"\mathbankbeginquestionbody"), "")
        if not re.match(r"\\begin\{" + environment + r"\}(?:\[|$)", following):
            continue
        field_end = next((index for index in range(runtime_start + 1, runtime_finish)
                          if re.fullmatch(r"\\typeout\{MathBank-Question-Start: \d+ \d+ (?:content|answer_markdown)\}",
                                          lines[index].strip())), runtime_finish)
        if rf"\end{{{environment}}}" not in [line.strip() for line in lines[runtime_start + 1:field_end]]:
            continue
        verified.append({
            "question_id": question_id, "question_number": question_number, "field": field,
            "source_context": "\n".join(f"{index + 1}: {lines[index]}"
                                          for index in range(runtime_start + 1, field_end))[:3000],
            "error_excerpt": ("Runaway argument?\n" + runaway.group("context").strip())[:600],
        })
    return verified[0] if len(verified) == 1 else None


def _find_command(error: str, line_text: str, context: str, line_number: int | None, log_text: str = "") -> str:
    if "undefined control sequence" in error.lower():
        error_start = log_text.lower().find("undefined control sequence")
        error_context = log_text[max(0, error_start):max(0, error_start) + 2400]
        error_context = re.split(r"(?m)^! |^.*\.(?:tex|sty|cls):\d+:", error_context, maxsplit=1)[0]
        recent = re.search(r"<recently read>\s*\\([A-Za-z@]+)", error_context)
        if recent:
            return recent.group(1)
        # TeX's l.N diagnostic stops immediately after the offending token.
        # Captured question bodies may report at \\end{question}. In that case
        # TeX's expansion context, not the input line, ends at the bad token.
        expansion = re.split(r"(?m)^l\.\d+", error_context, maxsplit=1)[0].strip()
        for stopped_text in (expansion, line_text):
            stopped = re.search(r"\\([A-Za-z@]+)\s*$", stopped_text)
            if stopped and stopped.group(1) not in {"begin", "end"}:
                return stopped.group(1)
    # A valid command next to a failure is not evidence that it caused it.
    return ""


def _question_token_candidates(tex_content: str, line_number: int | None,
                               question_id: str, token: str) -> tuple[list[dict[str, Any]], int, set[str], int, int]:
    """Find a log-confirmed token only inside its reliably located question.

    exam-zh captures a question body and can report all its errors at the end
    environment. Matching inside that proven scope supplies candidates, not a
    replacement compiler location. No token can establish a question's ID.
    """
    if not question_id or not line_number or not token:
        return [], 0, set(), 0, 0
    lines = str(tex_content or "").splitlines()
    if not 1 <= line_number <= len(lines):
        return [], 0, set(), 0, 0
    reported = line_number - 1
    start = -1
    for index in range(reported, -1, -1):
        if re.fullmatch(r"%\s*MathBank-Question-ID:\s*" + re.escape(question_id), lines[index].strip()):
            start = index
            break
        if re.fullmatch(r"%\s*MathBank-Question-End\s*", lines[index].strip()):
            return [], 0, set(), 0, 0
    if start < 0:
        return [], 0, set(), 0, 0
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if re.match(r"%\s*MathBank-Question-(?:ID:|End)", lines[index].strip()) or lines[index].strip() == r"\end{document}":
            end = index
            break
    # Material after the compiler's reported input position has not yet been
    # read. A later answer containing the same token is not evidence for an
    # error reported while finishing the question body.
    end = min(end, reported + 1)
    field = "content"
    candidates = []
    count = 0
    fields = set()
    pattern = re.compile(re.escape(token) + (r"(?![A-Za-z@])" if token.startswith("\\") else ""))
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        field_marker = re.fullmatch(r"%\s*MathBank-Field:\s*([a-z_]+)\s*", stripped)
        if field_marker and field_marker.group(1) in _FIELD_LABELS:
            field = field_marker.group(1)
        elif stripped == r"\begin{solution}":
            field = "answer_markdown"
        elif not stripped.startswith("%"):
            for match in pattern.finditer(lines[index]):
                count += 1
                fields.add(field)
                if len(candidates) >= 3:
                    continue
                excerpt_start = max(0, match.start() - 160)
                excerpt_end = min(len(lines[index]), match.end() + 240)
                candidates.append({"source_line": index + 1, "field": field,
                                   "source_column": match.start() + 1,
                                   "excerpt": lines[index][excerpt_start:excerpt_end].strip(), "token": token})
    return candidates, count, fields, start, end


def _chinese_math_hint(character: str, font: str, candidates: list, count: int,
                       tex_content: str) -> dict[str, Any]:
    """Suggest a small prose-boundary edit only for a uniquely matched flat span.

    This is an example for review, never an automatic rewrite. Grouped text,
    comments, multiline math and ambiguous occurrences receive no replacement.
    """
    if not re.fullmatch(r"[\u3400-\u9fff，。；：、]", character) or "math" not in font.lower():
        return {}
    label = "中文标点" if character in "，。；：、" else "汉字"
    hint = {"cause": f"“{character}”被交给了数学字体，而这个字体不含该{label}。可能是中文被放进了公式，或前面的 $ 没有配对。",
            "fixes": [f"回到对应题目，找到“{character}”附近，先检查公式两端的 $ 是否放对位置。",
                      r"普通中文放在 $...$ 外；确实属于公式的文字可用 \text{中文}。先核对原题，再重新导出。"]}
    if count != 1 or not candidates:
        return hint
    lines = str(tex_content or "").splitlines()
    line = lines[candidates[0]["source_line"] - 1]
    # Deliberately narrow: avoid literal/comment/group contexts and incomplete
    # formulas. A source line is inspected whole, not a truncated excerpt.
    if any(token in line for token in ("%", "`", "{", "}", "$$", r"\(", r"\[", r"\$",
                                       r"\verb", r"\lstinline", r"\mintinline", r"\url", r"\path")):
        return hint
    dollars = [match.start() for match in re.finditer(r"\$", line)]
    if len(dollars) % 2:
        return hint
    for start, end in zip(dollars[::2], dollars[1::2]):
        body = line[start + 1:end]
        if character not in body:
            continue
        hint["cause"] = f"“{character}”位于 $...$ 里面，被当作公式排版；当前数学字体没有这个{label}。请先核对它是否应当放回正文。"
        match = re.fullmatch(r"([\u3400-\u9fff]{1,12})(\\(?:angle|triangle)\s+[A-Za-z0-9 ]+)", body)
        if match and len(body) <= 100:
            before = line[start:end + 1]
            after = match[1] + "$" + match[2] + "$"
            hint["repair_example"] = {"before": before, "after": after,
                                      "note": "若这几个汉字是正文，可按此调整公式边界；这只是修改建议，尚未改动原题。"}
            hint["fixes"] = [f"找到下面的原片段，把“{match[1]}”放到公式开头的 $ 前面，后面的数学内容仍保留在两个 $ 之间。",
                             "核对修改后的题意，再点击「PDF 预览」；若仍有报错，按新的提示继续检查。"]
        elif character == "、" and re.fullmatch(r"[A-Za-z0-9]+、[A-Za-z0-9]+", body):
            hint["repair_example"] = {"before": line[start:end + 1],
                                      "after": "$" + body.replace("、", "$、$") + "$",
                                      "note": "若顿号用于列举两个对象，可分别把它们放进公式，顿号留在正文；尚未改动原题。"}
            hint["fixes"] = ["找到下面的原片段，把两个对象分别放进 $...$，中间的顿号放在公式外。",
                             "核对修改后的题意，再点击「PDF 预览」；若仍有报错，按新的提示继续检查。"]
        break
    return hint


def build_local_latex_diagnostic(log_text: str, tex_content: str) -> dict[str, Any]:
    """Return an immediately useful diagnosis without requiring an AI service."""
    error, line_number, line_text, error_block = _first_error_block(log_text)
    glyphs = extract_missing_glyphs(log_text)
    missing_glyph = bool(glyphs and ("missing character" in error.lower() or error == "LaTeX 编译器返回了错误"))
    if missing_glyph:
        line_number = glyphs[0]["line_number"]
    details = _source_details(tex_content, line_number)
    runtime_scope = _runaway_question_scope(str(log_text or ""), tex_content, error) if line_number is None and not glyphs else None
    if runtime_scope:
        details.update(runtime_scope)
    context, question_id = details["source_context"], details["question_id"]
    command = _find_command(error, line_text, context, line_number, error_block)
    package = _COMMAND_PACKAGES.get(command, "")
    declared_packages = {item.strip() for match in re.finditer(
        r"\\(?:usepackage|RequirePackage)(?:\[[^\]]*\])?\{([^}]*)\}",
        re.sub(r"(?m)(?<!\\)%[^\n]*", "", str(tex_content or ""))) for item in match[1].split(",")}
    attempted = re.search(r"\[MathBank 自动修复\] 已尝试加载宏包：([^。\n]+)", str(log_text or ""))
    attempted_packages = [item.strip() for item in attempted[1].split(",")] if attempted else []
    # Classify only the first error header and its message continuation, never
    # a later error or words copied from the source's l.N context.
    message = re.split(r"(?m)^(?:l\.\d+|<)", error_block, maxsplit=1)[0]
    lower_log = message.lower()
    kind = "latex_error"
    if missing_glyph:
        kind = "missing_glyph"
        glyph = glyphs[0]
        summary = f"PDF 导出缺字：字符“{glyph['character']}”无法显示"
        display_font = (glyph["font"] or "未知字体").split("/OT:", 1)[0]
        cause = f"编译器确认当前字体“{display_font}”没有这个字形；生成的 PDF 会丢失该字符。"
        examples = {"△": r"$\triangle ABC$", "∠": r"$\angle ACB$"}
        fixes = ([f"若“{glyph['character']}”表示该几何符号，可用完整公式 {examples[glyph['character']]}，字母按原题保留。"]
                 if glyph["character"] in examples else []) + [
            f"找到题目中“{glyph['character']}”附近，先对照原题确认含义，再检查它的写法和所用字体；不要直接删除或猜换成相似符号。",
            "修改后点击「PDF 预览」，确认字符实际显示完整。",
        ]
        command = ""
        package = ""
    elif "fontspec error" in lower_log and "cannot be found" in lower_log:
        kind = "missing_font"
        font_match = re.search(r'The font "([^"]+)" cannot be found', message, re.IGNORECASE)
        font_name = font_match.group(1) if font_match else "指定字体"
        summary = f"PDF 编译器找不到字体“{font_name}”"
        cause = "当前电脑没有安装模板指定的字体，或 XeLaTeX 无法识别该字体名称。"
        fixes = ["先检查本机 LaTeX 环境和模板要求的字体；只改题目中的文字不能补齐字体。",
                 "若使用的是系统默认模板，请复制下方编译信息反馈；使用自定义模板时，请让模板维护者核对字体配置。"]
    elif "undefined control sequence" in lower_log:
        kind = "undefined_command"
        shown_command = f"\\{command}" if command else "某个 LaTeX 命令"
        summary = f"公式中存在当前模板不认识的命令 {shown_command}"
        if package:
            state = ("导出源码已声明它，不能据此认定是没有加载。" if package in declared_packages
                     else "系统已尝试加载它，但编译仍未通过。" if package in attempted_packages
                     else "还需核对模板和安装环境，不能只凭这个报错确定缺少了它。")
            cause = f"编译器不认识 {shown_command}。它通常由 {package} 宏包（排版扩展）提供；{state}"
            fixes = [f"先核对原题中的 {shown_command} 是否拼写正确。",
                     "若写法正确，请保留下方编译信息反馈模板兼容问题；不要把加载宏包的命令粘到题干中。"]
        else:
            cause = "编译器遇到了不认识的排版命令。可能是拼写有误，也可能是模板不支持；日志不足以确定是哪一种。"
            fixes = [f"先在对应题目中核对 {shown_command} 的拼写；看不出问题时，保留原题并复制编译信息反馈。",
                     "不要直接删掉该命令，以免改变公式含义。"]
    elif "file" in lower_log and "not found" in lower_log:
        kind = "missing_resource"
        summary = "PDF 编译时缺少所需的文件或宏包"
        cause = "公式、图片或模板引用了当前编译环境中不存在的资源。"
        fixes = ["展开下方编译信息查看缺少的文件名：若是图片，回题目检查配图；若以 .sty 或 .cls 结尾，需检查本机 LaTeX 环境或模板。",
                 "补齐对应文件后再导出；不需要改写题目的数学内容。"]
    elif any(text in lower_log for text in ("missing $ inserted", "extra }, or forgotten $",
                                             "bad math environment delimiter", "invalid in math mode",
                                             "allowed only in math mode")):
        kind = "math_delimiter"
        summary = "请检查公式两端的标记是否配对"
        cause = "编译器在这里分不清正文和公式。可能少了一个 $，或括号没有闭合；错误也可能从前文开始，并非一定在提示行。"
        fixes = [
            r"回到对应题目，检查提示片段及前一句；普通行内公式两端各有一个 $，例如 $x^2+1$。",
            r"若使用 \(...\) 或 \[...\]，也要成对。不要只在报错行盲目添加 $；核对后重新预览 PDF。",
        ]
    elif "missing {" in lower_log or "missing }" in lower_log or "runaway argument" in lower_log or "file ended while scanning" in lower_log:
        kind = "unbalanced_group"
        summary = "公式中的花括号或命令参数不完整"
        cause = "编译器没有读到某段公式或排版内容的结束位置。可能缺少 } 或结束标记，还不能确定应补在哪里。"
        fixes = [r"检查附近的 { 和 } 是否成对。例如分式 \frac{分子}{分母} 有两组花括号，根式 \sqrt{内容} 也要闭合。",
                 "若报错在题目末尾，请从前面的公式开始查；不要直接在题末随意补括号。"]
        if runtime_scope:
            # Runtime boundaries prove only the unfinished question range.
            # Internal capture/typeout commands are not offending math tokens.
            command = ""
            package = ""
            cause = "这道题还没读取完整就到了文件末尾，可能是前面的花括号或结束标记没有配对。已找到题目，但还不能确定具体错在哪一行。"
            fixes = ["检查下方题目范围及编译器读到的片段，核对 `{` 与 `}` 是否成对。",
                     "重点检查分式、根式、上下标和大型运算符；对照原题确认后再修改。"]
    elif "alignment tab" in lower_log:
        kind = "alignment"
        summary = "请检查表格或公式中的 &"
        cause = "& 通常用来分隔表格列或对齐公式；它可能出现在不允许的位置，或这一行的列数不一致。"
        fixes = [r"若只是正文中的 & 字符，可写成 \&；若在表格或分行公式里，请核对这一行的列数和前后结构。",
                 "不要直接删除表格里的 &，以免内容错列；核对后重新预览 PDF。"]
    elif "double subscript" in lower_log or "double superscript" in lower_log:
        kind = "double_script"
        summary = "同一个对象连续写了两次上标或下标"
        cause = "编译器不能判断这两层上下标分别属于谁；需要用花括号说明分组。"
        fixes = [r"对照原题核对分组：例如 x_i_j 可能需要写成 x_{i_j} 或 {x_i}_j；二者含义不同，不要直接套用。",
                 "在题目编辑框中确认上下标的层次，再预览 PDF。"]
    elif ("environment" in lower_log and "undefined" in lower_log) or (r"\begin{" in lower_log and "ended by" in lower_log):
        kind = "environment"
        summary = "请检查这段表格、公式或排版结构"
        cause = "这段排版结构可能不被当前模板支持，或开始和结束的名称不一致。"
        fixes = [r"核对相关片段的 \begin{名称} 与 \end{名称} 是否成对且名称相同。",
                 "若名称正确但仍提示 undefined，请复制编译信息反馈模板支持问题，不要往题干中添加加载宏包的命令。"]
    elif "系统未检测到 xelatex" in lower_log:
        kind = "missing_compiler"
        summary = "本机还不能启动 PDF 编译器"
        cause = "系统没有找到 XeLaTeX，这是本机导出环境的问题，目前不能据此判断题目有错。"
        fixes = ["安装或检查 TeX Live / MacTeX / MiKTeX 后重启题库，再试一次 PDF 预览。",
                 "暂时也可用「LaTeX 打包」保存源码，交给已配置编译环境的电脑处理。"]
    elif "编译超时" in lower_log:
        kind = "compile_timeout"
        summary = "这次 PDF 排版超过了等待时间"
        cause = "编译没有在规定时间内结束；可能与复杂绘图或排版有关，目前没有足够证据认定某个公式写错。"
        fixes = ["先只选少量题目再预览，确认是否集中在某道题或绘图。",
                 "如果少量题目仍超时，请保留编译信息反馈，不要反复改动公式试错。"]
    else:
        summary = "PDF 编译器发现了 LaTeX 排版错误"
        cause = "编译在此处停止，但现有信息还不足以确定具体原因。下方保留了原始错误，供进一步核对。"
        fixes = ["若提示了题目位置，先单独导出该题，核对附近的公式、表格或绘图。",
                 "仍无法判断时，请复制下方编译信息及相关片段反馈，不要凭猜测删除公式。"]

    compiler_field = details["field"]
    token = glyphs[0]["character"] if missing_glyph else f"\\{command}" if kind == "undefined_command" and command else ""
    candidates, candidate_count, candidate_fields, scope_start, scope_end = _question_token_candidates(
        tex_content, line_number, question_id, token)
    source_match_line = None
    excerpt_confidence = "source_line" if line_number and details["error_excerpt"] else "unlocated"
    if runtime_scope:
        excerpt_confidence = "compiler_context"
    candidate_note = ""
    if candidates:
        source_match_line = candidates[0]["source_line"] if candidate_count == 1 else None
        details["error_excerpt"] = candidates[0]["excerpt"]
        if candidate_count == 1:
            details["field"] = candidates[0]["field"]
            if source_match_line == line_number:
                excerpt_confidence = "source_line"
            else:
                excerpt_confidence = "question_candidate"
                candidate_note = "这道题中找到了同一字符或命令，但编译器是在后面才报错；请结合前后文核对。"
        else:
            details["field"] = next(iter(candidate_fields)) if len(candidate_fields) == 1 else ""
            excerpt_confidence = "multiple_candidates"
            candidate_note = f"这道题中有 {candidate_count} 处相同字符或命令，尚不能确定是哪一处；请逐处核对。"
        # Show the candidate's bounded original neighborhood, rather than an
        # unhelpful end-environment line. This remains within the proven scope.
        lines = str(tex_content or "").splitlines()
        center = candidates[0]["source_line"] - 1
        details["source_context"] = "\n".join(
            f"{index + 1}: {lines[index]}" for index in range(max(scope_start, center - 2), min(scope_end, center + 3))
        )[:3000]
        context = details["source_context"]
    elif question_id and re.fullmatch(r"\\end\{(?:question|problem|solution|minipage)\}", details["error_excerpt"]):
        details["field"] = ""
        details["error_excerpt"] = ""
        excerpt_confidence = "question_context"
        candidate_note = "编译器在题末才报错，请从前面的公式开始检查；题末本身不一定有错。"

    repair_example = None
    if missing_glyph:
        hint = _chinese_math_hint(glyphs[0]["character"], glyphs[0]["font"], candidates, candidate_count, tex_content)
        if hint:
            cause, fixes = hint["cause"], hint["fixes"]
            repair_example = hint.get("repair_example")

    location = "还未定位到具体题目，请先查看下方检查步骤。"
    if question_id:
        number = f"卷面第 {details['question_number']} 题，" if details["question_number"] else ""
        field_label = _FIELD_LABELS.get(details["field"], "题文")
        location = f"{number}{field_label}附近（题库 ID {question_id}）"
        if runtime_scope:
            candidate_note = "已定位到这道题的范围，编译器未提供准确行号；请检查题内的公式。"
    elif line_number:
        location = "错误出现在生成的排版文件中，尚不能确定属于哪道题。"
    elif glyphs:
        location = "缺字位置待核对（编译日志未提供可靠的题目行号）"

    technical = error_block
    return {
        "summary": summary,
        "cause": cause,
        "location": location,
        "location_note": candidate_note,
        "fixes": fixes,
        "package": package,
        "command": f"\\{command}" if command else "",
        "line_number": line_number,
        "question_id": question_id,
        "source_context": context,
        "technical_error": technical[:1600],
        "kind": kind,
        "question_number": details["question_number"],
        "field": details["field"],
        "error_excerpt": details["error_excerpt"],
        "compiler_field": compiler_field,
        "source_match_line": source_match_line,
        "source_candidates": candidates[:3],
        "source_candidate_count": candidate_count,
        "excerpt_location_confidence": excerpt_confidence,
        "location_confidence": "runtime_scope" if runtime_scope else "source_line" if question_id else "line_only" if line_number else "unlocated",
        "missing_glyphs": glyphs[:20],
        "character": glyphs[0]["character"] if missing_glyph else "",
        "codepoint": glyphs[0]["codepoint"] if missing_glyph else "",
        "font": glyphs[0]["font"] if missing_glyph else "",
        "repair_example": repair_example,
        "declared_package": package if package in declared_packages else "",
        "attempted_packages": attempted_packages,
        "ai_used": False,
    }


def merge_ai_latex_diagnostic(local: dict[str, Any], ai_value: Any) -> dict[str, Any]:
    """Keep local conclusions; accept short advice only with verbatim evidence.

    Quote validation establishes provenance, not the correctness of the model's
    reasoning. The UI therefore always labels it as an unverified suggestion.
    """
    merged = dict(local)
    merged["ai_note"] = "AI 未提供可核对的简短建议，当前显示本地检查步骤。"
    if not isinstance(ai_value, dict):
        return merged
    explanation = ai_value.get("explanation")
    checks = ai_value.get("checks")
    evidence = ai_value.get("evidence")
    if (not isinstance(explanation, str) or not 1 <= len(explanation.strip()) <= 220
            or not isinstance(checks, list) or not 1 <= len(checks) <= 3
            or any(not isinstance(item, str) or not 1 <= len(item.strip()) <= 160 for item in checks)
            or not isinstance(evidence, list) or not 1 <= len(evidence) <= 3):
        return merged
    accepted_evidence = []
    for item in evidence:
        if not isinstance(item, dict):
            return merged
        field, quote = item.get("field"), item.get("quote")
        if (not isinstance(field, str) or field not in {"technical_error", "source_context", "error_excerpt"}
                or not isinstance(quote, str) or not 4 <= len(quote.strip()) <= 240
                or quote.strip() not in str(local.get(field) or "")):
            return merged
        accepted_evidence.append({"field": field, "quote": quote.strip()})
    merged["ai_suggestion"] = {"explanation": explanation.strip(),
                               "checks": [item.strip() for item in checks],
                               "evidence": accepted_evidence}
    merged["ai_used"] = True
    merged["ai_note"] = "AI 建议尚未通过编译验证；先对照原题核对，再决定是否修改。"
    return merged
