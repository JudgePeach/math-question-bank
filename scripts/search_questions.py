#!/usr/bin/env python3
"""Read-only Agent CLI with web question numbers in its output."""

import argparse
import json
import sqlite3
import sys

from mathbank.agent_reads import AgentReader, MAX_BATCH_SIZE
from mathbank.agent_selection import GROUP_FIELDS
from mathbank.paths import DATABASE_FILE


DB_PATH = str(DATABASE_FILE)
LEGACY_COLUMNS = (
    "id", "content", "question_type", "category_compulsory", "category_chapter",
    "category_knowledge", "difficulty", "source", "answer_markdown", "review",
    "association_group_id", "tags",
)


def _reader():
    # A local terminal can open local files. HTTP adapters omit local paths.
    return AgentReader(db_path=DB_PATH, include_local_paths=True)


def get_association_group(question_id):
    """Return the existing group without opening a writable connection."""
    with _reader() as reader:
        return reader.association_group(question_id)


def _search_page(reader, *, limit=20, page=1, **filters):
    """Keep old explicit large limits using bounded reads in one snapshot."""
    if page < 1:
        raise ValueError("页码必须为正整数")
    if limit != -1 and limit < 1:
        raise ValueError("返回数量必须为正整数；兼容旧调用时可显式使用 -1")
    if limit == -1 and page != 1:
        raise ValueError("不限量读取只支持第1页")
    if 0 < limit <= 100:
        return reader.search(page=page, page_size=limit, **filters)

    return reader.search(page=page, _cli_limit=limit, **filters)


def search_questions(query=None, qtype=None, difficulty=None, limit=50,
                     with_answers=False, associated_to_id=None):
    """Compatibility API: return the original twelve-column tuple layout.

    As before, ``with_answers`` controls presentation in the CLI, not which
    columns this Python helper returns. New clients should use AgentReader.
    """
    if limit == 0:
        return []
    with _reader() as reader:
        result = _search_page(
            reader, query=query or "", qtype=qtype or "",
            difficulty=difficulty or "", limit=-1 if limit is None else limit,
            related_to=associated_to_id, profile="evidence", include_answers=True,
            sort="id_desc", include_seq_num=False,
        )
    return [tuple(item.get(key, "") for key in LEGACY_COLUMNS)
            for item in result["items"]]


def format_type(value):
    return {"single_choice": "单选题", "multi_choice": "多选题",
            "fill_in_blank": "填空题", "detailed_answer": "解答题"}.get(value, value)


def format_difficulty(value):
    return {"easy": "简单", "medium": "中等", "hard": "困难",
            "normal": "常规题", "easy_error": "易错题",
            "challenge": "挑战题", "qiangji": "强基题"}.get(value, value)


class AgentArgumentParser(argparse.ArgumentParser):
    """Keep JSON stdout parseable even when argparse rejects an argument."""

    error_format = "markdown"

    def error(self, message):
        if self.error_format in ("json", "jsonl"):
            print(json.dumps({"status": "error", "error": {
                "type": "ArgumentError", "message": message,
            }}, ensure_ascii=False), file=sys.stderr if self.error_format == "jsonl" else sys.stdout)
            raise SystemExit(2)
        super().error(message)


def build_parser():
    parser = AgentArgumentParser(
        description="只读检索数学题库，使用可在网页搜索的题号查询和显示题目。"
    )
    parser.add_argument("-q", "--query", help="字面关键词；保留原册/章/小节、正文、来源和标签检索")
    rule_help = "字段为 all、content、answer_markdown、review、source 或 tags；省略字段时搜索全部文本"
    parser.add_argument("--include", action="append", metavar="[FIELD=]TEXT",
                        help=f"添加包含条件，可重复；{rule_help}")
    parser.add_argument("--exclude", action="append", metavar="[FIELD=]TEXT",
                        help=f"添加排除条件，可重复；{rule_help}")
    parser.add_argument("-t", "--type", dest="qtype", help="题型值；通过 --capabilities 查看当前可用值")
    parser.add_argument("-d", "--difficulty", help="难度值；支持当前与历史自定义值")
    parser.add_argument("-n", "--limit", type=int, help="本页题数（Markdown默认50，JSON默认20）；-1保留显式全量兼容")
    parser.add_argument("-a", "--with-answers", action="store_true", help="包含答案、解析和评析")
    related = parser.add_mutually_exclusive_group()
    related.add_argument("-r", "--related-to", type=int, help="按内部 ID 查询同组的其他题")
    related.add_argument("--related-seq", help="按网页题号查询同一变式组的其他题")
    parser.add_argument("--format", choices=("markdown", "json", "jsonl"), default="markdown",
                        help="JSONL 逐行输出搜索或抽题结果，每行一题")
    parser.add_argument("--numbers-only", action="store_true", help="只取匹配的网页题号，跳过题文和配图")
    parser.add_argument("--since", metavar="YYYY-MM-DD", help="入库起始日期，含当天，按北京时间")
    parser.add_argument("--until", metavar="YYYY-MM-DD", help="入库截止日期，含当天，按北京时间")
    parser.add_argument("--has-answer", choices=("yes", "no"), help="是否有非空答案或解析文字")
    parser.add_argument("--has-review", choices=("yes", "no"), help="是否有非空教师评析")
    parser.add_argument("--seed", help="与 --sample 配合，固定随机种子，便于复现题单")
    parser.add_argument("--source", default="", help="来源包含的字面文字")
    parser.add_argument("--compulsory", default="", help="精确册名")
    parser.add_argument("--chapter", default="", help="精确章节名称")
    parser.add_argument("--knowledge", default="", help="精确教材小节名称")
    parser.add_argument("--knowledge-point", action="append", default=[], help="独立知识点编码，可重复传入")
    parser.add_argument("--knowledge-query", default="", help="按知识点名称、原名、别名或编码搜索")
    parser.add_argument("--knowledge-mode", choices=("any", "all"), default="any")
    parser.add_argument("--knowledge-role", choices=("main", "auxiliary", "all"), default="main",
                        help="指定知识点的角色，主要、辅助或全部")
    parser.add_argument("--knowledge-status", choices=("all", "confirmed", "suggested"), default="all",
                        help="指定知识点的标注状态，全部、已确认或建议")
    parser.add_argument("--unlabeled", action="store_true", help="仅查没有任何知识点关联的题目")
    parser.add_argument("--version-code", help="教材版本；省略时使用现有活跃版本")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--sort", choices=("asc", "desc"), default="desc")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--seq-nums", action="append",
                           help="按网页题号读取，如 --seq-nums 12-15,34 或 --seq-nums '#12'，最多 100 题")
    selection.add_argument("--ids", action="append",
                           help="按内部 ID 读取，供既有脚本兼容；可重复")
    parser.add_argument("--profile", choices=("candidate", "teaching", "evidence"), help="候选摘要、完整教学材料或全部标注依据")
    # Older scripts may still pass this flag. CLI question results always show web numbers.
    parser.add_argument("--no-seq-num", action="store_true", help=argparse.SUPPRESS)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--capabilities", action="store_true", help="读取能力、当前枚举与字段说明")
    actions.add_argument("--catalog", action="store_true", help="查询知识点目录，配合 --knowledge-query 或 -q")
    actions.add_argument("--assets", action="store_true",
                         help="读取 --seq-nums 或 --ids 所选题目的图片清单和本地可读路径")
    actions.add_argument("--count", action="store_true", help="只统计命中题数，不加载题文")
    actions.add_argument("--group-by", metavar="FIELD[,FIELD]",
                         help="按一个或两个字段分组计数，可选 " + ", ".join(GROUP_FIELDS))
    actions.add_argument("--sample", type=int, metavar="N", help="从全部命中题中不重复抽取 1 至 100 题")
    return parser


def _parse_numbers(values, *, display=False):
    if not values:
        return None
    label = "题库题号" if display else "内部 ID"

    def number(token):
        token = token.strip()
        if display:
            token = token.removeprefix("#")
        digits = token.lstrip("0")
        if not 1 <= len(digits) <= 19 or not digits.isascii() or not digits.isdecimal():
            raise ValueError(f"{label}必须为逗号分隔的正整数")
        value = int(digits)
        if value >= 1 << 63:
            raise ValueError(f"{label}超出有效范围")
        return value

    result = []
    for value in values:
        for token in value.split(","):
            first, separator, last = token.partition("-") if display else (token, "", "")
            begin = number(first)
            end = number(last) if separator else begin
            if end < begin:
                raise ValueError("题号区间必须按从小到大填写")
            if len(result) + end - begin + 1 > MAX_BATCH_SIZE:
                raise ValueError(f"{label}一次最多 {MAX_BATCH_SIZE} 项")
            result.extend(range(begin, end + 1))
    return result


def _keyword_rules(args):
    rules = []
    for operator, values in (("include", args.include), ("exclude", args.exclude)):
        for value in values or ():
            field, equals, keyword = value.partition("=")
            if not equals:
                field, keyword = "all", field
            rules.append({"field": field.strip(), "operator": operator, "keyword": keyword})
    return rules or None


def _read(reader, args):
    ids = _parse_numbers(args.ids)
    seq_nums = _parse_numbers(args.seq_nums, display=True)
    selected = ids is not None or seq_nums is not None
    summary = args.count or args.group_by is not None
    if args.format == "jsonl" and (args.catalog or args.capabilities or args.assets or selected or summary):
        raise ValueError("jsonl 只支持搜索或随机抽题，每行输出一道题")
    if args.seed is not None and args.sample is None:
        raise ValueError("--seed 需配合 --sample 使用")
    if args.sample is not None and (args.page != 1 or args.limit is not None or args.sort != "desc"):
        raise ValueError("--sample 已指定抽题数量，不能同时指定每页题数、翻页或排序")
    if args.numbers_only and (args.profile or args.with_answers or summary):
        raise ValueError("--numbers-only 不能与分层、答案或统计选项组合")
    if ((args.knowledge_role == "auxiliary" or args.knowledge_status != "all")
            and not (args.knowledge_point or args.knowledge_query)):
        raise ValueError("筛选辅助考点或标注状态时需指定知识点")
    extra_filters = (
        args.related_seq is not None, args.has_answer is not None, args.has_review is not None,
        args.since is not None, args.until is not None, args.unlabeled, args.knowledge_status != "all",
        args.numbers_only, args.sample is not None, summary,
    )
    search_filters = (
        *extra_filters,
        args.query, args.source, args.compulsory, args.chapter, args.knowledge,
        args.knowledge_point, args.knowledge_query, args.qtype, args.difficulty,
        args.related_to is not None, args.include, args.exclude,
        args.knowledge_mode != "any", args.knowledge_role != "main",
        args.page != 1, args.limit is not None, args.sort != "desc",
    )
    limit = args.limit if args.limit is not None else (50 if args.format == "markdown" and not summary else 20)
    if args.page < 1:
        raise ValueError("页码必须为正整数")
    if args.capabilities:
        if any((*search_filters, selected, args.profile, args.with_answers,
                args.version_code, args.no_seq_num)):
            raise ValueError("--capabilities 读取全库能力，不能同时使用题目筛选、分层或分页参数")
        result = reader.capabilities()
        result["identity_note"] = "seq_num 与网页题号一致，可随题目增删或排序变化。"
        return result, "capabilities", False
    if args.catalog:
        if any((*extra_filters, selected, args.source, args.knowledge_point, args.qtype, args.difficulty,
                args.related_to is not None, args.profile, args.with_answers, args.no_seq_num,
                args.sort != "desc", args.knowledge_mode != "any", args.knowledge_role != "main",
                args.include, args.exclude)):
            raise ValueError("--catalog 查询知识点目录，不支持题目选取、题目筛选或详情参数")
        if not 1 <= limit <= 100:
            raise ValueError("知识点目录每页数量必须在1到100之间")
        return reader.knowledge_points(
            query=args.knowledge_query or args.query or "", version_code=args.version_code,
            compulsory=args.compulsory, chapter=args.chapter, knowledge=args.knowledge,
            limit=limit, offset=(args.page - 1) * limit,
        ), "catalog", False
    if args.assets:
        if not selected:
            raise ValueError("--assets 需要 --seq-nums 或 --ids 指定题目")
        if any((*search_filters, args.profile, args.with_answers, args.version_code)):
            raise ValueError("--assets 读取所选题目的图片清单，不能同时使用搜索、分层或分页参数")
        return reader.assets(ids, seq_nums=seq_nums, include_seq_num=True), "assets", False

    profile = args.profile or (
        "teaching" if selected or args.with_answers or args.format == "markdown" else "candidate"
    )
    include_answers = args.with_answers or selected or args.profile in {"teaching", "evidence"}
    if profile == "candidate" and args.with_answers:
        raise ValueError("candidate仅返回候选摘要；需要答案时请使用 teaching 或 evidence")
    if selected:
        if any(search_filters):
            raise ValueError("--seq-nums 和 --ids 读取指定题目，不能同时使用搜索筛选条件")
        result = reader.get_questions(
            ids, seq_nums=seq_nums, profile=profile, include_answers=include_answers,
            version_code=args.version_code,
        )
    else:
        related = args.related_to
        if args.related_seq is not None:
            numbers = _parse_numbers([args.related_seq], display=True)
            if len(numbers) != 1:
                raise ValueError("--related-seq 只能指定一个网页题号")
            related = reader.id_at_sequence(numbers[0])
            if related is None:
                raise ValueError(f"未找到网页题号 #{numbers[0]}")
        filters = dict(
            query=args.query or "", source=args.source, compulsory=args.compulsory, chapter=args.chapter,
            knowledge=args.knowledge, knowledge_point_codes=args.knowledge_point,
            knowledge_query=args.knowledge_query, knowledge_point_mode=args.knowledge_mode,
            knowledge_point_role=args.knowledge_role, knowledge_point_status=args.knowledge_status,
            qtype=args.qtype or "", difficulty=args.difficulty or "", related_to=related,
            version_code=args.version_code, search_rules=_keyword_rules(args),
            has_answer=None if args.has_answer is None else args.has_answer == "yes",
            has_review=None if args.has_review is None else args.has_review == "yes",
            since=args.since, until=args.until, unlabeled=args.unlabeled,
        )
        if summary:
            if args.profile or args.with_answers or args.sort != "desc":
                raise ValueError("统计不接受题文层次、答案或题目排序选项")
            if args.count and (args.page != 1 or args.limit is not None):
                raise ValueError("--count 统计全部命中题，不接受分页参数")
            groups = [field.strip() for field in args.group_by.split(",")] if not args.count else None
            data = reader.summarize(group_by=groups, page=args.page, limit=limit, **filters)
            return data, "count" if args.count else "groups", False
        result = _search_page(
            reader, limit=limit, page=args.page, profile=profile, include_answers=include_answers,
            sort=args.sort, sample_size=args.sample, seed=args.seed, numbers_only=args.numbers_only,
            _stream=args.format == "jsonl", **filters,
        )
    return result, "questions", include_answers


def _remove_internal_identifiers(result):
    """Keep storage keys in the shared reader and out of CLI results."""
    result.pop("related_to", None)
    result.pop("requested_ids", None)
    missing_ids = result.pop("missing_ids", None)
    if missing_ids is not None:
        result["missing_count"] = len(missing_ids)
    for item in result["items"]:
        _strip_question_ids(item)


def _strip_question_ids(item):
    item.pop("id", None)
    item.pop("association_group_id", None)
    for mapping in item.get("curriculum_mappings", ()):
        mapping.pop("id", None)
        mapping.pop("question_id", None)
    for reference in item.get("question_references", ()):
        reference.pop("id", None)
        reference.pop("source_question_id", None)
        reference.pop("target_question_id", None)


def _print_assets(assets):
    for asset in assets or []:
        path = asset.get("local_path") or asset.get("path") or asset.get("url") or "未知路径"
        status = asset.get("status") or ("存在" if asset.get("exists") else "缺失或不可读")
        roles = asset.get("roles") or asset.get("role") or asset.get("usage") or "图片"
        print(f"- {path}；用途：{roles}；状态：{status}")


def _markdown(result, action, include_answers):
    if action == "count":
        print(result["total"])
        return
    if action == "groups":
        names = {"type": "题型", "difficulty": "难度", "source": "来源",
                 "compulsory": "册次", "chapter": "章节", "knowledge": "小节"}
        print(f"## 共 {result['total']} 题，{result['group_count']} 组（第 {result['page']} 页）\n")
        for row in result["groups"]:
            labels = []
            for key in result["group_by"]:
                value = row[key] or "未填写"
                if key == "type":
                    value = format_type(value)
                elif key == "difficulty":
                    value = format_difficulty(value)
                labels.append(f"{names[key]} {value}")
            print(f"- {' · '.join(labels)}　{row['count']} 题")
        if result["next_page"]:
            print(f"\n下一页可加 --page {result['next_page']}")
        return
    if action == "capabilities":
        print("## 题库读取能力\n")
        print("```json\n" + json.dumps(result, ensure_ascii=False, indent=2) + "\n```")
        return
    if action == "catalog":
        print(f"## 知识点目录（总命中 {result.get('total', 0)}，本次返回 {len(result.get('items', []))}）\n")
        for item in result.get("items", []):
            print(f"- `{item.get('code', '')}` {item.get('name', '')}")
            if item.get("aliases"):
                print(f"  别名：{'、'.join(item['aliases'])}")
        return
    items = result.get("items", [])
    print(f"## 题库检索结果（总命中 {result.get('total', len(items))}，本次返回 {len(items)}）\n")
    if "sample_size" in result:
        print(f"计划抽取 {result['sample_size']} 题，随机种子 `{result['seed']}`\n")
    if result.get("missing_seq_nums"):
        print("未找到题号 " + "、".join(f"#{number}" for number in result["missing_seq_nums"]) + "\n")
    if result.get("missing_count"):
        print(f"未找到 {result['missing_count']} 道指定题目\n")
    if result.get("next_page"):
        print(f"下一页：--page {result['next_page']}\n")
    if result.get("profile") == "numbers":
        print(", ".join(f"#{item['seq_num']}" for item in items))
        return
    for item in items:
        print(f"### 题目 #{item['seq_num']}")
        if action == "assets":
            _print_assets(item.get("assets", []))
            print()
            continue
        print(f"- **分类学段**: `{item.get('category_compulsory') or '未分类'}`")
        print(f"- **章节知识点**: `{item.get('category_chapter') or '无'}` -> `{item.get('category_knowledge') or '无'}`")
        print(f"- **题型/难度**: {format_type(item.get('question_type', ''))} | {format_difficulty(item.get('difficulty', ''))}")
        for key, label in (("source", "来源"), ("tags", "自定义标签")):
            if item.get(key):
                print(f"- **{label}**: {item[key]}")
        if item.get("knowledge_points"):
            print("- **考查知识点**: " + "；".join(
                f"{point.get('name', '')} [{point.get('code', '')}] ({point.get('role', '')})"
                for point in item["knowledge_points"]
            ))
        print("\n#### 【题干】\n" + (item.get("content") or item.get("content_preview") or "") + "\n")
        if include_answers:
            if item.get("answer_markdown"):
                print("#### 【答案与解析】\n" + item["answer_markdown"] + "\n")
            if item.get("review"):
                print("#### 【教师点评】\n" + item["review"] + "\n")
        elif "content" in item:
            print("> [!NOTE]\n> *答案与详细解析已隐藏。如需查看，请添加 -a 或 --profile teaching。*\n")
        assets = item.get("assets", [])
        if not include_answers:
            # Legacy no-answer output must not expose answer/commentary images.
            assets = [asset for asset in assets if "content" in asset.get("roles", [])]
        if assets:
            print("#### 【图片清单】")
            _print_assets(assets)
            print()
        print("---\n")


def main(argv=None):
    # Redirection on Windows may otherwise select CP936, which cannot encode
    # all mathematical symbols. Keep both human and machine output lossless.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict")
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    for index, value in enumerate(arguments):
        if value == "--format" and index + 1 < len(arguments):
            parser.error_format = arguments[index + 1]
        elif value.startswith("--format="):
            parser.error_format = value.split("=", 1)[1]
    args = parser.parse_args(arguments)
    try:
        with _reader() as reader:
            result, action, include_answers = _read(reader, args)
            if args.format == "jsonl":
                for item in result["items"]:
                    _strip_question_ids(item)
                    print(json.dumps(item, ensure_ascii=False, separators=(",", ":")))
                return 0
        if action in ("questions", "assets"):
            _remove_internal_identifiers(result)
        if args.format == "json":
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        else:
            _markdown(result, action, include_answers)
        return 0
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as exc:
        if args.format in ("json", "jsonl"):
            error = {"status": "error", "error": {"type": type(exc).__name__, "message": str(exc)}}
            print(json.dumps(error, ensure_ascii=False), file=sys.stderr if args.format == "jsonl" else sys.stdout)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
