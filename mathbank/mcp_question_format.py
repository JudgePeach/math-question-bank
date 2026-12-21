"""Question markup shared by assistant instructions, draft feedback and import checks."""
from __future__ import annotations

import re

from mathbank.fillin import _group_end
from mathbank.math_markdown import _is_escaped
from mathbank.question_assets import _mask_literals, markdown_literal_ranges
from mathbank.question_duplicates import _split_choice_items


FORMAT_GUIDE = (
    r"单选、多选按原顺序写一个 \begin{choices} ... \end{choices}，每项以 \item 开头，"
    r"不重复写 A、B 等标号。例如 \begin{choices}\item $0$\item $1$\item $2$\item $5$\end{choices}。"
    r"保留原卷选项数，至少两项，不猜补。填空题每处空格用 \fillin，例如 $x=$\fillin。"
    r"配图在原位置写 [[图1]] 等，图号从 1 开始，与本题 figures 逐一对应，图形选项也要写 \item。"
)
TEXT_FIELDS = ("content", "answer_markdown", "review")
MARKER = re.compile(r"\[\[图([1-9][0-9]?)\]\]")
_CHOICE_ENV = re.compile(r"\\(?:begin|end)\s*\{\s*choices\*?\s*\}")
_FILLIN = re.compile(r"\\fillin(?![A-Za-z@])\*?")


def _visible(text: str) -> str:
    """Ignore example code and links without treating a percentage as a TeX comment."""
    masked = list(_mask_literals(text, tex_comments=False))
    for start, end in markdown_literal_ranges(text):
        masked[start:end] = " " * (end - start)
    return "".join(masked)


def _choice_issue(text: str) -> str:
    env = [m for m in _CHOICE_ENV.finditer(text) if not _is_escaped(text, m.start())]
    if [m[0] for m in env] != [r"\begin{choices}", r"\end{choices}"]:
        return r"请把全部选项放入一对 \begin{choices} 和 \end{choices} 中，每项以 \item 开头。"
    body = text[env[0].end():env[1].start()]
    if not re.match(r"(?:\[[^\]\n]*\])?\s*\\item(?![A-Za-z@])", body):
        return r"请在 choices 中用 \item 开始每个选项，去掉手写选项标号。"
    # A literal [[图1]] after \item would otherwise look like an optional TeX label.
    options = _split_choice_items(MARKER.sub("配图", body), keep_empty=True)
    for index, option in enumerate(options, 1):
        if not option.strip(" \n\t\r{}$\u200b"):
            return rf"第 {index} 个选项为空，请核对原题并在 \item 后补全内容或配图。"
    if len(options) < 2:
        return r"至少需要两个独立的选项，请核对原题并为每项添加 \item。"
    return ""


def _fillin_issue(text: str) -> str:
    found = False
    for match in _FILLIN.finditer(text):
        if _is_escaped(text, match.start()):
            continue
        found = True
        pos = match.end()
        for _ in range(2):
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if text[pos:pos + 1] != "[":
                break
            end = _group_end(text, pos)
            if end is None:
                return r"请补全 \fillin 的方括号参数。"
            pos = end
    return "" if found else r"请在填空题题干的每个作答位置写 \fillin，例如 $x=$\fillin。"


def format_issue(row: dict) -> str:
    """Inspect the original card, before replacing its markers with temporary URLs."""
    markers = set()
    for field in TEXT_FIELDS:
        value = row[field]
        if "[[图" not in value:
            continue
        visible = _visible(value)
        if "[[图" in MARKER.sub("", value) or MARKER.findall(value) != MARKER.findall(visible):
            return "请在正文中用完整的 [[图1]] 等标记引用配图，避免放在代码或链接里。"
        markers.update(int(n) for n in MARKER.findall(visible))
    if markers != set(range(1, len(row["figures"]) + 1)):
        return "配图编号与 figures 不对应，请从 [[图1]] 起连续编号并逐一核对本题配图。"
    if row["question_type"] in ("single_choice", "multi_choice"):
        return _choice_issue(_visible(row["content"]))
    if row["question_type"] == "fill_in_blank":
        return _fillin_issue(_visible(row["content"]))
    return ""
