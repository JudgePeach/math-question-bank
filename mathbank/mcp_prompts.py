"""Teacher-selected MCP prompts and matching copyable examples. No library access."""
from __future__ import annotations

from typing import NamedTuple
import unicodedata


class Example(NamedTuple):
    title: str
    description: str
    argument: str
    default: str
    text: str


EXAMPLES = {
    "plan_practice": Example(
        "分组选题，回网页编辑", "选两道单选和一道解答，够题后暂存供网页编辑。", "topic", "函数单调性",
        "请用 MathBank 围绕「{}」选 2 道单选题，每题 5 分，再选 1 道解答题，10 分。要求有答案，同组变式只取一道。"
        "核对题干和配图，列出题号和出处。够题就暂存到「助手选题」，我回网页继续编排，缺题请说明。"),
    "follow_up_quiz": Example(
        "参考上次周测", "参考最近保存的同名试卷，排除旧题和已关联变式，只给候选。", "title", "周测",
        "请在 MathBank 找到最近保存、标题含「{}」的试卷，告诉我卷名、题型和分值。"
        "沿用这个结构另选题，避开原卷及其同组变式。先给题号、出处和缺口，等我确认再暂存。"),
    "read_figures": Example(
        "只看题干和配图", "查看三道题的学生题干和原图，省略答案与评析。", "topic", "立体几何",
        "请从 MathBank 找 3 道带题干图的「{}」题，一起给出题号、出处、完整题干和原图。"
        "只读学生题干，不要答案、评析或解析图。缺图请标明。"),
    "check_originals": Example(
        "校订已有题目", "复核指定的题库原题，有据可查的改动交给教师确认。", "numbers", "#1、#2",
        "请核对 MathBank 网页题号 {} 的原题、解析、配图和评析。逐题独立验算，"
        "对确认有误的地方用 propose_corrections 提交待审校订，列出原题号、修改理由和建议编号。"
        "存疑处单独说明，不新增题目，不改本卷题文，不调用额外模型 API。"),
    "export_pair": Example(
        "导出学生卷和教师卷", "选三道有答案的练习，核对后生成两份 Word 试卷文件。", "topic", "函数单调性",
        "请从 MathBank 找 3 道考查「{}」且有答案的题，核对题干、配图、解析和评析，"
        "列出题号和出处，导出 Word 学生卷和教师卷。"),
}


def list_prompts():
    return [
        {"name": name, "title": item.title, "description": item.description, "arguments": [
            {"name": item.argument, "required": False,
             "description": {"title": "卷名关键词", "topic": "考点或主题", "numbers": "网页题号"}[item.argument] + f"，默认“{item.default}”"}
        ]}
        for name, item in EXAMPLES.items()
    ]


def examples():
    return [{"name": key, "title": e.title, "text": e.text.format(e.default)} for key, e in EXAMPLES.items()]


def get_prompt(name, arguments):
    item = EXAMPLES.get(name) if isinstance(name, str) else None
    if not item or not isinstance(arguments, dict) or arguments.keys() - {item.argument}:
        raise ValueError("请按模板名称及参数填写")
    value = arguments.get(item.argument, item.default)
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 80
            or any(c in "「」" or unicodedata.category(c) in {"Cc", "Cs", "Zp", "Zl"} for c in value)):
        raise ValueError("请输入 1 至 80 字的单行考点或卷名，省略时使用示例值")
    return {"description": item.description, "messages": [
        {"role": "user", "content": {"type": "text", "text": item.text.format(value.strip())}}
    ]}
