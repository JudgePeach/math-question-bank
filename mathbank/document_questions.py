"""Question text, page attribution and crop references shared by document imports."""

from mathbank.ai_knowledge_points import annotate_ai_knowledge_points, load_ai_knowledge_catalog
from mathbank.fillin import normalize_fillin_macro
from mathbank.import_formula_review import restore_math_escapes
from mathbank.math_markdown import normalize_table_math_wrappers
from mathbank.question_assets import embedded_question_assets
from mathbank.source_metadata import normalize_source_fillin


def extract_title_from_latex(latex: str) -> str:
    """从 LaTeX 源码中尝试自动提取试卷标题"""
    if not latex:
        return ""
    import re

    def clean_latex(txt: str) -> str:
        # 移除字体大小命令等
        txt = re.sub(r'\\(large|Large|LARGE|huge|Huge|small|bf|bfseries|it|itshape|sf|tt|heiti|kaishu|fangsong|songti)', '', txt)
        # 解包 textbf 等
        txt = re.sub(r'\\text(bf|it|sf|tt)?\s*\{([^}]+)\}', r'\2', txt)
        txt = txt.replace('{', '').replace('}', '').replace('\\\\', '\n').strip()
        lines = [line.strip() for line in txt.split('\n') if line.strip()]
        if lines:
            return lines[0][:60]
        return ""

    # 1. 尝试匹配 \title{...}
    match = re.search(r'\\title\s*\{([^}]+)\}', latex)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned:
            return cleaned

    # 2. 尝试匹配 \chead{...}
    match = re.search(r'\\chead\s*\{([^}]+)\}', latex)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned and "页" not in cleaned and "绝密" not in cleaned:
            return cleaned

    # 3. 尝试匹配 \begin{center} ... \end{center} 头部区域
    top_part = latex[:1500]
    match = re.search(r'\\begin\s*\{center\}([\s\S]*?)\\end\s*\{center\}', top_part)
    if match:
        cleaned = clean_latex(match.group(1))
        if cleaned:
            return cleaned

    # A metadata-only response intentionally has no model-written source.
    # Prefer an explicit printed exam heading over an upload filename.
    from .content_locks import _NUMBER, _plain_metadata_line
    from .source_metadata import _is_exam_title, _declared_title_pair
    lines = []
    for raw in top_part.splitlines()[:16]:
        if _NUMBER.match(raw):
            break
        line = _plain_metadata_line(raw)
        if line and not line.startswith(("<!--", "![")):
            lines.append(line)
    for i, line in enumerate(lines):
        if i + 1 < len(lines) and _declared_title_pair(line, lines[i + 1]):
            return line + " " + lines[i + 1]
        if len(line) >= 8 and "数学" in line and _is_exam_title(line):
            return line
    return ""


def process_ocr_illustrations(text: str) -> str:
    """(已关闭 AI 自动插图裁剪) 仅进行安全标签清洗，擦除任何潜在的视觉定位标签或 box 坐标标记，返回纯净 OCR 结果"""
    import re
    if not text:
        return text

    # 1. 擦除 Qwen 视觉定位标签: <|box_start|>(ymin,xmin,ymax,xmax)<|box_end|>
    cleaned = re.sub(r"(?i)<\|box_start\|>.*?<\|box_end\|>", "", text)

    # 2. 擦除 ILLUSTRATION_BOX 标签: [ILLUSTRATION_BOX: ymin, xmin, ymax, xmax]
    cleaned = re.sub(r"(?i)\[ILLUSTRATION_BOX:.*?\]", "", cleaned)
    cleaned = re.sub(r"(?i)ILLUSTRATION_BOX\s*[:：\(（\[\s]*[^\]\)\n\r]+[\s\]\)]*", "", cleaned)

    return normalize_table_math_wrappers(restore_math_escapes(cleaned)).strip()


def find_source_page_by_overlap(q_text: str, ocr_results: list) -> int:
    """利用 3-shingle（三字符切片）特征重合度，计算题目最可能所属的 PDF 原始物理页码"""
    if not q_text or not ocr_results:
        return 0

    import re
    def clean_for_compare(t: str) -> str:
        # 仅保留中文字符、英文字母和数字，过滤掉干扰公式渲染的标点符号
        return "".join(re.findall(r'[\u4e00-\u9fa5a-zA-Z0-9]', t))

    cleaned_q = clean_for_compare(q_text)
    if not cleaned_q:
        return 0

    best_page = 0
    max_overlap = -1

    for idx, page_text in enumerate(ocr_results):
        if not page_text:
            continue
        cleaned_page = clean_for_compare(page_text)

        # 构建 3-shingle 切片集合
        if len(cleaned_q) >= 3:
            shingles_q = set(cleaned_q[i:i+3] for i in range(len(cleaned_q)-2))
        else:
            shingles_q = {cleaned_q}

        if len(cleaned_page) >= 3:
            shingles_page = set(cleaned_page[i:i+3] for i in range(len(cleaned_page)-2))
        else:
            shingles_page = {cleaned_page}

        overlap = len(shingles_q.intersection(shingles_page))
        if overlap > max_overlap:
            max_overlap = overlap
            best_page = idx

    return best_page


def recover_interior_questions(questions, source, diagnostics, get_curriculum):
    """Recover complete, numbered, omitted bodies from a fully checked source.

    A number gap alone is never a question. All returned rows must already
    map one-to-one to ordered original stems. Recheck the entire proposed
    roster on a copy and call the same bounded classification pass for gaps.
    """
    from copy import deepcopy
    import re

    from .content_locks import lock_visible_math, reconcile_visible_math
    from .import_classification import normalize_import_classifications
    from .source_metadata import inspect_source_structure

    if (not diagnostics.get("unmatched_source") or diagnostics.get("source_review_count")
            or diagnostics.get("review_required") or len(questions) < 2
            or diagnostics.get("pdf_question_validation", {}).get("rejected_count")):
        return frozenset()
    current = [m for m in diagnostics["source_matches"] if m["field"] == "content"]
    if [item["question_index"] for item in current] != list(range(len(questions))):
        return frozenset()
    numbers = [m["source_number"] for m in current]
    if (any(type(n) is not int or n < 1 for n in numbers) or numbers != sorted(set(numbers))
            or not 1 <= numbers[-1] - numbers[0] + 1 - len(numbers) <= 6):
        return frozenset()
    plan = inspect_source_structure(source)
    if (not plan["eligible"] or [q["source_number"] for q in plan["questions"]]
            != list(range(numbers[0], numbers[-1] + 1))):
        return frozenset()
    existing = dict(zip(numbers, questions))
    staged, missing, indices = [], [], set()
    for index, original in enumerate(plan["questions"]):
        number = original["source_number"]
        if number in existing:
            staged.append(existing[number])
            continue
        body, answer = original["content"], original["answer_markdown"]
        kind = original["explicit_question_type"]
        if (not kind or not body.strip() or original["original_correct_marker"]
                or original["has_choices"] != (kind in {"single_choice", "multi_choice"})
                or re.search(r"如图|见图|下图|上图|待补充|待补图|待核对|待复核|插图待补|!\[|\\includegraphics|<img", body + answer)
                or kind == "fill_in_blank" and not re.search(r"\\fillin\b|_{3,}", body)
                or len(body) + len(answer) > 12000):
            return frozenset()
        card = {"content": body, "answer_markdown": answer, "question_type": kind,
                "difficulty": None, "referenced_images": [], "source": ""}
        missing.append(card)
        staged.append(card)
        indices.add(index)
    probe = deepcopy(staged)
    proof = reconcile_visible_math(probe, lock_visible_math(source, "recovered")[1], source)
    if proof["unmatched_source"] or proof["source_review_count"]:
        return frozenset()
    new_stems = [m for m in proof["source_matches"] if m["field"] == "content"]
    if [m["source_number"] for m in new_stems] != [q["source_number"] for q in plan["questions"]]:
        return frozenset()
    if any(any(q.get(field, "") != candidate.get(field, "") for field in ("content", "answer_markdown"))
           for q, candidate in zip(staged, probe)):
        return frozenset()
    normalize_import_classifications(missing, get_curriculum())
    diagnostics["recovered_source_questions"] = [new_stems[i]["source_number"] for i in sorted(indices)]
    diagnostics["source_matches"] = proof["source_matches"]
    diagnostics["unmatched_source"] = []
    diagnostics["warnings"] = [message for message in diagnostics.get("warnings", [])
                               if not re.fullmatch(r"\d+ 段原文未匹配到拆分结果，请核对是否遗漏。", message)]
    questions[:] = staged
    return frozenset(indices)


def restore_source_anchors(questions, source, diagnostics, allowed_images):
    """Reinsert a missing original image only at a proven field/option boundary.

    Neither file order nor neighbouring questions are evidence. Require a
    unique numbered source match, exact non-image content, no other claimant
    and a successful second local comparison including the image positions.
    """
    from collections import Counter
    from copy import deepcopy
    import re

    from .content_locks import lock_visible_math, reconcile_visible_math
    from .question_assets import image_reference_spans
    from .source_metadata import _canonical_answer, _canonical_body

    if not allowed_images:
        return
    fields = {"content": "题干", "answer_markdown": "原版答案"}
    reasons = {f"{label}插图的引用或所在位置与原文不同，请核对缺图、错图及选项位置。": field
               for field, label in fields.items()}
    pending = {index: review for index, question in enumerate(questions)
               if (review := question.get("source_review")) and review.get("required") is True
               and review.get("reasons") and all(r in reasons for r in review["reasons"])}
    if not pending:
        return
    matches = diagnostics.get("source_matches", [])
    allowed = set(allowed_images)
    occupied = Counter(path for q in questions for field in fields
                       for _, _, path in image_reference_spans(q.get(field, "")))
    source_counts = Counter(path for _, _, path in image_reference_spans(source))
    restored = {}
    for index, review in pending.items():
        updates = {}
        for reason in review["reasons"]:
            field = reasons[reason]
            rows = [m for m in matches if m["question_index"] == index and m["field"] == field]
            if len(rows) != 1 or type(rows[0].get("source_number")) is not int:
                break
            record = rows[0]
            excerpt = source[record["source_start"]:record["source_end"]]
            if (excerpt != record["source_excerpt"] or len(excerpt) > 40000
                    or sum(m["field"] == field and m.get("source_number") == record["source_number"]
                           for m in matches) != 1):
                break
            if field == "content":
                original, marker, issues, _ = _canonical_body(excerpt)
                if issues or marker:
                    break
            else:
                original = _canonical_answer(excerpt)
            target = questions[index].get(field) or ""
            images = [path for _, _, path in image_reference_spans(
                original, local_only=False, tex_comments=False, markdown_mode=True)]
            retained = [path for _, _, path in image_reference_spans(
                target, local_only=False, tex_comments=False, markdown_mode=True)]
            if (not images or len(images) > 16 or len(retained) >= len(images)
                    or retained != [path for path in images if path in retained]
                    or any(path not in allowed or source_counts[path] != 1
                           or occupied[path] != int(path in retained) for path in images)):
                break
            # Leave every existing image in place: in a multi-step solution
            # both its URL and position must still match the numbered source.
            without, count = re.subn(r"!\[(?:插图)?\]\(([^)\n]+)\)",
                lambda m: "" if m[1] in images and m[1] not in retained else m[0], original)
            compact = lambda value: re.sub(r"[ \t]*\n[ \t\n]*", "\n", value.strip())
            if count != len(images) or not target.strip() or compact(without) != compact(target):
                break
            updates[field] = original
        else:
            restored[index] = updates
    if not restored:
        return
    probe = [{field: restored.get(i, {}).get(field, q.get(field) or "") for field in fields}
             for i, q in enumerate(questions)]
    report = reconcile_visible_math(probe, lock_visible_math(source, "anchor_check")[1], source)
    for index, updates in restored.items():
        before = [m for m in matches if m["question_index"] == index]
        after = [m for m in report["source_matches"] if m["question_index"] == index]
        if before != after or (probe[index].get("source_review") or {}).get("required"):
            continue
        question = questions[index]
        question.update(updates)
        question["referenced_images"] = embedded_question_assets(question["content"], question.get("answer_markdown", ""))
        diagnostics.setdefault("restored_image_anchors", []).append({
            "question_index": index, "fields": list(updates), "reasons": deepcopy(pending[index]["reasons"])})
        question.pop("source_review")
    diagnostics["source_review_count"] = sum(bool((q.get("source_review") or {}).get("required")) for q in questions)


def post_process_pdf_parsed_questions(
    parsed_questions: list, paper_title: str, task_id: str = None, ocr_results: list = None,
    *, temp_upload_dir, upload_url_prefix: str, source_body_preserved: bool = False, preserved_indices=None,
) -> list:
    """PDF/Word 解析卡片后处理：修复图片路径并登记资产，保留正文中的图片锚点。

    image_paths 负责资产生命周期，不能替代选项、表格或正文中的图片位置。
    """
    import re
    import os
    import glob
    preserved = (set(range(len(parsed_questions))) if source_body_preserved else set(preserved_indices or ()))
    if any(type(index) is not int or not 0 <= index < len(parsed_questions) for index in preserved):
        raise ValueError("保真题目位置无效。")

    # 0. 规范化所有拆解题目的填空下划线为 \fillin 宏
    for index, q in enumerate(parsed_questions):
        if q.get("content"):
            q["content"] = (normalize_source_fillin(q["content"], normalize_fillin_macro)
                            if index in preserved else normalize_fillin_macro(q["content"]))

    # 1. 搜集该 PDF 任务在 tmp 文件夹中生成的所有物理裁剪图片，按生成时间（mtime）进行排序
    task_crop_urls = []
    if task_id:
        crop_pattern = os.path.join(temp_upload_dir, f"pdf_crop_{task_id}_*.png")
        crop_files = glob.glob(crop_pattern)
        crop_files.sort(key=lambda x: os.path.getmtime(x))
        task_crop_urls = [f"/{upload_url_prefix}/tmp/{os.path.basename(f)}" for f in crop_files]
        print(f"[PDF PostProcess] 发现任务 {task_id} 的实际裁剪图片 {len(task_crop_urls)} 张: {task_crop_urls}")

    # 2. 顺序提取出所有题目中未成功解析的插图占位符（例如 图1.png, 图2.png, 图1, 图2 等，特征是不以 /static/ 开头的图片引用路径）
    placeholders_in_order = []
    placeholder_seen = set()

    # 匹配 Markdown 图片格式: ![alt](url)
    md_pattern = r'!\[.*?\]\(([^)]+)\)'
    # 匹配 LaTeX 图片格式: \includegraphics[...]{path}
    latex_pattern = r'\\includegraphics(?:\[.*?\])?\{([^}]+)\}'

    for index, q in enumerate(parsed_questions):
        if index in preserved:
            continue
        for field in ["content", "answer_markdown"]:
            text_val = q.get(field, "")
            if isinstance(text_val, str):
                # 提取 Markdown 图片占位符
                for m in re.finditer(md_pattern, text_val):
                    url = m.group(1).strip()
                    if url and not url.startswith("/static/") and url not in placeholder_seen:
                        placeholder_seen.add(url)
                        placeholders_in_order.append(url)
                # 提取 LaTeX 图片占位符
                for m in re.finditer(latex_pattern, text_val):
                    url = m.group(1).strip()
                    if url and not url.startswith("/static/") and url not in placeholder_seen:
                        placeholder_seen.add(url)
                        placeholders_in_order.append(url)

    # 3. 建立占位符与物理裁剪图片路径的 1-to-1 映射关系
    mapping = {}
    for idx, ph in enumerate(placeholders_in_order):
        if idx < len(task_crop_urls):
            mapping[ph] = task_crop_urls[idx]
    if mapping:
        print(f"[PDF PostProcess] 成功建立占位符修复映射: {mapping}")

    # 4. 对每个题目卡片进行字段修补、占位符替换与资源晋升准备
    for index, q in enumerate(parsed_questions):
        q["source"] = (q.get("source") or paper_title).strip()

        # 清理多余的双重转义 \n
        if index not in preserved:
            for field in ["content", "answer_markdown"]:
                if field in q and isinstance(q[field], str):
                    text = q[field]
                    text = re.sub(r'\\n(?![a-zA-Z])', '\n', text)
                    q[field] = text

        # 智能替换 Markdown 和 LaTeX 字段中的图片占位符
        for field in ["content", "answer_markdown"]:
            if field in q and isinstance(q[field], str):
                # 替换已建立映射的非标准路径
                for ph, real_url in (() if index in preserved else mapping.items()):
                    if ph in q[field]:
                        q[field] = q[field].replace(ph, real_url)
                        # 如果是 LaTeX 的 \includegraphics 语法，顺带转换为 Markdown 图片语法以供前端预览渲染
                        latex_img_pattern = r'\\includegraphics(?:\[.*?\])?\{' + re.escape(real_url) + r'\}'
                        q[field] = re.sub(latex_img_pattern, f'![插图]({real_url})', q[field])

        # 寻找本题正文中夹带的所有临时图片 URL (注意：UUID 中含有 -，所以 regex 必须支持 [a-zA-Z0-9_-]+)
        found_crops = {}
        if index in preserved:
            # Literal source examples are not live image references. The
            # optimizer already conserves real anchors in both source fields.
            for path in embedded_question_assets(q.get("content", ""), q.get("answer_markdown", "")):
                if "/tmp/" in path:
                    found_crops[path] = None
        else:
            for field in ["content", "answer_markdown"]:
                if field in q and isinstance(q[field], str):
                    for match in re.finditer(r'/static/(?:uploads|test_uploads)/tmp/[a-zA-Z0-9_.-]+', q[field]):
                        found_crops[match.group(0)] = None

        # 顺带检查 referenced_images 属性并应用修复映射
        ref_imgs = [] if index in preserved else q.get("referenced_images", [])
        for ref in ref_imgs:
            mapped_ref = mapping.get(ref, ref)
            if "/tmp/" in mapped_ref:
                filename = os.path.basename(mapped_ref)
                found_crops[f"/{upload_url_prefix}/tmp/{filename}"] = None

        # 按正文、解答、补充引用的首次出现顺序登记，不能用无序集合打乱图片。
        q["image_paths"] = list(found_crops)

    # 5. 极致兜底机制：如果大模型在拆题时完全删除了图片占位标记或路径，导致最终题目关联的图片为空，
    # 我们利用 3-shingle 文本重合度，将原始 PDF 物理页面产生的物理插图自动关联绑定回拆分出的题目！
    if ocr_results and task_id and len(preserved) < len(parsed_questions):
        page_crops = {}
        for p_idx, page_text in enumerate(ocr_results):
            # 获取当前页生成的所有 pdf_crop_ 临时文件 URL
            urls_on_page = re.findall(r'/static/uploads(?:_test|/test_uploads|/uploads)?/tmp/pdf_crop_[a-zA-Z0-9_-]+\.png', page_text or "")
            page_crops[p_idx] = list(dict.fromkeys(urls_on_page))

        print(f"[PDF PostProcess Failsafe] 每页识别到的插图关系: {page_crops}")

        for index, q in enumerate(parsed_questions):
            if index in preserved:
                continue
            if not q.get("image_paths"):
                p_source = find_source_page_by_overlap(q.get("content", ""), ocr_results)
                crops = page_crops.get(p_source, [])
                if crops:
                    q["image_paths"] = crops
                    print(f"[PDF PostProcess Failsafe] 成功通过重合度，将第 {p_source + 1} 页的插图 {crops} 兜底分配给题目: {q.get('content')[:40]}...")

    # Keep image markup in place. The preview already skips thumbnails for images
    # rendered in Markdown; stripping markup here empties image-only choices and
    # destroys the relationship between an option label and its graph.
    knowledge_catalog = (load_ai_knowledge_catalog() if any(
        not hasattr(question.get("knowledge_points"), "catalog") for question in parsed_questions) else [])
    for question in parsed_questions:
        if "knowledge_points" in question:
            annotate_ai_knowledge_points(question, knowledge_catalog)
    return parsed_questions
