//! Conservative projection of native PDF evidence into explicitly reviewed queue cards.
//! The queue owns the source bytes. This processor neither uploads nor saves a question.
use super::*;
use base64::{engine::general_purpose::STANDARD, Engine};
use mathbank_core::files;
use std::{collections::BTreeMap, path::Path};

#[cfg(windows)]
#[path = "native_queue_pdf_poppler.rs"]
mod poppler;

pub(crate) fn local_text_tool_opted_in() -> bool {
    #[cfg(windows)]
    {
        poppler::configured()
    }
    #[cfg(not(windows))]
    {
        false
    }
}

const MAX_PAGES: usize = 32; // Same as the evidence engine.
const MAX_SOURCE: usize = 16 << 20;
const MAX_CARDS: usize = 200;
const MAX_LINE: usize = 512;

pub(super) fn page_selection(input: &str) -> Option<Option<Vec<u32>>> {
    let input = input.trim();
    if input.is_empty() {
        return Some(None);
    }
    if input.len() > 256 {
        return None;
    }
    let endpoint = |s: &str| {
        let s = s.trim();
        if s.is_empty() || !s.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        s.parse::<u32>().ok()?.checked_sub(1)
    };
    let mut selected = vec![];
    for part in input.split([',', '，']) {
        let (start, end) = if let Some((left, right)) = part.split_once('-') {
            (endpoint(left)?, endpoint(right)?)
        } else {
            let page = endpoint(part)?;
            (page, page)
        };
        let len = end.checked_sub(start)?.checked_add(1)?;
        if len as usize > MAX_PAGES - selected.len()
            || selected.last().is_some_and(|last| *last >= start)
        {
            return None;
        }
        selected.extend(start..=end);
    }
    Some(Some(selected))
}

fn failure(code: &str, message: &str) -> Value {
    json!({"status":"error","error":message,"data":[],"page_numbers":[],
        "diagnostics":{"native_pdf_queue":true,"code":code,"model_requests":0,"warnings":[message]}})
}

fn engine_error(code: &str) -> (&'static str, &'static str) {
    match code {
        "PDF_EXPLICIT_PAGE_RANGE_REQUIRED" => (
            "PDF_EXPLICIT_PAGE_RANGE_REQUIRED",
            "原件超过 32 页；请明确选择至多 32 页。未生成题卡，原件已保留。",
        ),
        "PDF_INVALID_PAGE_SELECTION" => (
            "PDF_INVALID_PAGE_SELECTION",
            "所选页码超出原件范围。未生成题卡，原件已保留。",
        ),
        "PDF_BUSY" => (
            "PDF_BUSY",
            "本地 PDF 引擎正在处理其他原件。未生成题卡，原件已保留。",
        ),
        _ => (
            "PDF_QUEUE_EVIDENCE_UNAVAILABLE",
            "暂无法核对这个 PDF 原件（例如损坏、加密或超出本地取证上限）。未生成题卡，原件已保留。",
        ),
    }
}

fn plain_line(s: &str) -> bool {
    // This is a plain-text projection, not a formula recognizer or a way to
    // turn source markup into active Markdown. Keep even inline mathematical
    // operators, links, decoration, and nested structures out of this subset.
    !s.trim().is_empty()
        && s.len() <= MAX_LINE
        && s.chars().any(char::is_alphabetic)
        && s.chars().all(|c| {
            c.is_ascii_alphanumeric()
                || matches!(
                    c,
                    ' ' | '.'
                        | ','
                        | '?'
                        | '!'
                        | ':'
                        | ';'
                        | '，'
                        | '。'
                        | '、'
                        | '？'
                        | '！'
                        | '：'
                        | '；'
                        | '．'
                        | '“'
                        | '”'
                        | '‘'
                        | '’'
                        | '\u{3000}'
                        | '\u{3400}'..='\u{9fff}'
                )
        })
}

fn project(evidence: &Value, title: &str) -> Option<Value> {
    if evidence["model_requests"] != 0 || evidence["engine"] != "mupdf_native_evidence" {
        return None;
    }
    let digest = evidence["document_sha256"].as_str()?;
    let selection = evidence["selected_page_indices"].as_array()?;
    let mut pages: BTreeMap<u64, Vec<&'static str>> = selection
        .iter()
        .map(|n| Some((n.as_u64()?, vec![])))
        .collect::<Option<_>>()?;
    if pages.is_empty() || pages.len() > MAX_PAGES {
        return None;
    }
    let by_page: BTreeMap<_, _> = evidence["pages"]
        .as_array()?
        .iter()
        .map(|p| Some((p["page_index"].as_u64()?, p)))
        .collect::<Option<_>>()?;
    for (page, flags) in &mut pages {
        match by_page.get(page) {
            Some(value)
                if value["figures"].as_array()?.is_empty()
                    && value["quality_reasons"].as_array()?.is_empty() => {}
            Some(_) => flags.push("visual_or_unverified_content"),
            None => flags.push("native_evidence_unavailable"),
        }
    }
    for review in evidence["review"].as_array()? {
        pages
            .get_mut(&review["page_index"].as_u64()?)?
            .push("ambiguous_layout_or_unassigned_lines");
    }
    for failed in evidence["failures"].as_array()? {
        pages
            .get_mut(&failed["page_index"].as_u64()?)?
            .push("native_evidence_unavailable");
    }
    let questions = evidence["questions"].as_array()?;
    if questions.len() > MAX_CARDS {
        return Some(failure(
            "PDF_QUEUE_TOO_MANY_CANDIDATES",
            "候选题卡超过 200 张，请缩小页码范围。未生成题卡，原件已保留。",
        ));
    }
    let mut candidates = Vec::with_capacity(questions.len());
    for q in questions {
        let content = q["content"].as_str()?;
        let number = q["number"].as_u64()?;
        let source = &q["source"];
        let spans = source["spans"].as_array()?;
        if spans.is_empty() || source["document_sha256"].as_str()? != digest {
            return None;
        }
        let idx = spans[0]["page_index"].as_u64()?;
        let start = spans[0]["first_line"].as_u64()?;
        let end = spans[0]["end_line"].as_u64()?;
        let acceptable = spans.len() == 1
            && start.checked_add(1) == Some(end)
            && q["quality_reasons"].as_array()?.is_empty()
            && plain_line(content);
        if !acceptable {
            for span in spans {
                pages
                    .get_mut(&span["page_index"].as_u64()?)?
                    .push("complex_text_or_open_boundary");
            }
            continue;
        }
        let page = by_page.get(&idx)?;
        let line = page["lines"]
            .as_array()?
            .get(usize::try_from(start).ok()?)?;
        let flags = pages.get_mut(&idx)?;
        if line["text"].as_str()? != content
            || source["text_sha256"].as_str()? != hash(content.as_bytes())
        {
            flags.push("source_text_not_verified");
            continue;
        }
        let id = format!("native-pdf-{digest}-{idx}-{start}");
        let display = format!(
            "本地读取原件第 {} 页；未转换公式、未提取答案或配图，请对照原件和教材后再入库。",
            idx + 1
        );
        candidates.push((
            idx,
            json!({"import_item_id":id,"source_number":number,"content":content,
                "answer_markdown":"","question_type":"","difficulty":null,"source":title,
                "category_compulsory":"","category_chapter":"","category_knowledge":"","image_paths":[],
                "classification_review":{"required":true,"original":{}},
                "source_review":{"required":true,"source_excerpt":content,"reasons":[display],
                    "native_pdf_page":idx+1,"source_sha256":digest,"native_text_sha256":source["text_sha256"]}}),
        ));
    }
    // Never offer part of a page as though its remaining figures, lines or
    // uncertain boundary were accounted for. Keep the original intact.
    let data: Vec<_> = candidates
        .into_iter()
        .filter(|(idx, _)| pages.get(idx).is_some_and(Vec::is_empty))
        .map(|(_, card)| card)
        .collect();
    let review: Vec<_> = pages
        .iter_mut()
        .filter(|(_, flags)| !flags.is_empty())
        .map(|(idx, flags)| {
            flags.sort_unstable();
            flags.dedup();
            json!({"page_number":idx+1,"reasons":flags})
        })
        .collect();
    let page_numbers: Vec<_> = pages.keys().map(|idx| idx + 1).collect();
    let pending = if !review.is_empty() {
        let numbers = review
            .iter()
            .filter_map(|page| page["page_number"].as_u64())
            .map(|n| n.to_string())
            .collect::<Vec<_>>()
            .join("、");
        format!("原件第 {numbers} 页含不能安全转为题卡的内容或不确定的题界；这些页未生成题卡，原件已保留。")
    } else if data.is_empty() {
        "没有可安全分出的纯文字题卡；请核对原件。".into()
    } else {
        String::new()
    };
    let mut warnings = vec!["仅整理可追溯的纯文字候选，未核对公式或补齐答案，不调用模型。"];
    if !pending.is_empty() {
        warnings.push(&pending);
    }
    Some(json!({
        "status":if pending.is_empty(){"completed"}else{"partial"},
        "error":if pending.is_empty(){None}else{Some(pending.as_str())},
        "page_numbers":page_numbers,"data":data,
        "diagnostics":{"native_pdf_queue":true,"source_page_count":evidence["source_page_count"],
            "document_sha256":digest,"native_pdf_review_pages":review,
            "warnings":warnings,"model_requests":0}
    }))
}

fn inspect(bytes: &[u8], title: &str, selected: Option<Vec<u32>>, cache: &Path) -> Value {
    let mut input = json!({"operation":"split","pdf_base64":STANDARD.encode(bytes)});
    if let Some(indices) = selected {
        input["page_indices"] = json!(indices);
    }
    match mathbank_document::pdf::dispatch(&input, cache) {
        Ok(evidence) => project(&evidence, title).unwrap_or_else(|| {
            failure(
                "PDF_QUEUE_EVIDENCE_UNAVAILABLE",
                "本地 PDF 证据不完整。未生成题卡，原件已保留。",
            )
        }),
        Err(why) => {
            let (code, message) = engine_error(&why);
            failure(code, message)
        }
    }
}

pub(super) fn process(
    library: &Library,
    bytes: &[u8],
    title: &str,
    page_range: &str,
    strategy: &str,
) -> Result<Value> {
    if strategy != "native_preferred" {
        return Ok(failure(
            "PDF_QUEUE_STRATEGY_UNSUPPORTED",
            "原生批量队列仅支持本地文字优先；所选策略不会改用其他策略、OCR 或模型，原件已保留。",
        ));
    }
    if !mathbank_document::pdf::AVAILABLE && !local_text_tool_opted_in() {
        return Ok(failure(
            "MUPDF_UNAVAILABLE",
            "未启用本地 PDF 组件。原件已保留，不生成题卡；Windows 可另行配置可信现装 Poppler，仅提取供核对的文字。",
        ));
    }
    let Some(indices) = page_selection(page_range) else {
        return Ok(failure(
            "PDF_INVALID_PAGE_SELECTION",
            "请输入按顺序排列且不重复的正整数页码或区间，最多 32 页。原件已保留。",
        ));
    };
    if bytes.len() > MAX_SOURCE || !bytes.starts_with(b"%PDF-") {
        return Ok(failure(
            "PDF_INVALID_SOURCE",
            "不是可读取的 PDF 原件，或超过 16 MiB 本地核对上限。原件已保留。",
        ));
    }
    #[cfg(windows)]
    if !mathbank_document::pdf::AVAILABLE {
        let scratch = library.project.state().join("native-poppler");
        if files::descend(library.project.root(), &scratch, true).is_err() {
            return Ok(failure(
                "PDF_POPPLER_LOCAL_COPY_FAILED",
                "无法建立本地临时核对区；已保留原件，未生成题卡。",
            ));
        }
        let mut report = poppler::process(bytes, indices, &scratch);
        report["diagnostics"]["document_sha256"] = json!(hash(bytes));
        return Ok(report);
    }
    let cache = library.project.state().join("native_pdf_cache");
    if files::descend(library.project.root(), &cache, true).is_err() {
        return Ok(failure(
            "PDF_QUEUE_CACHE_UNAVAILABLE",
            "本地 PDF 缓存不可用。未生成题卡，原件已保留。",
        ));
    }
    Ok(inspect(bytes, title, indices, &cache))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn selection_is_one_based_ordered_bounded_and_never_clipped() {
        assert_eq!(page_selection(" "), Some(None));
        assert_eq!(page_selection("1，3 - 4,8"), Some(Some(vec![0, 2, 3, 7])));
        assert_eq!(page_selection("1-32").unwrap().unwrap().len(), 32);
        for invalid in [
            "0",
            "3,2",
            "1-3,3",
            "1-33",
            "2-1",
            "1,",
            "+1",
            "1-4294967295",
        ] {
            assert_eq!(page_selection(invalid), None, "{invalid}");
        }
    }

    #[test]
    fn formulas_or_markup_never_pass_as_plain_text() {
        assert!(plain_line("1. State the rule."));
        assert!(plain_line("第1题：说明推理依据。"));
        for text in [
            "1. 求 x=3",
            "1. Solve x^2",
            "1. Find f(x)",
            "1. Solve 5＋7",
            "1. x\\frac",
            "1. markup [here]",
            "1. Image <tag>",
            "1. markup *bold*",
            "1. ${x}$",
            "1. hello\nworld",
        ] {
            assert!(!plain_line(text), "{text}");
        }
    }

    #[cfg(feature = "mupdf")]
    #[test]
    fn synthetic_pdf_preserves_exact_page_numbers_and_holds_figures_and_open_boundaries() {
        use std::fmt::Write as _;
        let text = |line: &str| format!("BT /F1 12 Tf 36 680 Td ({line}) Tj ET");
        let streams = [
            text("1. State the premise."),
            text("2. Describe the drawing.") + "\n40 400 45 45 re S",
            text("3. State the rule.") + "\nBT /F1 12 Tf 36 650 Td (4. Explain the answer.) Tj ET",
        ];
        let mut objects = vec![
            "<< /Type /Catalog /Pages 2 0 R >>".into(),
            "<< /Type /Pages /Kids [4 0 R 6 0 R 8 0 R] /Count 3 >>".into(),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".into(),
        ];
        for stream in streams {
            let contents = objects.len() + 2;
            objects.push(format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 720] /Resources << /Font << /F1 3 0 R >> >> /Contents {contents} 0 R >>"));
            objects.push(format!(
                "<< /Length {} >>\nstream\n{stream}\nendstream",
                stream.len()
            ));
        }
        let mut pdf = "%PDF-1.4\n".to_owned();
        let mut offsets = vec![];
        for (index, object) in objects.iter().enumerate() {
            offsets.push(pdf.len());
            writeln!(pdf, "{} 0 obj\n{object}\nendobj", index + 1).unwrap();
        }
        let xref = pdf.len();
        writeln!(pdf, "xref\n0 {}\n0000000000 65535 f ", offsets.len() + 1).unwrap();
        for offset in offsets {
            writeln!(pdf, "{offset:010} 00000 n ").unwrap();
        }
        writeln!(
            pdf,
            "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF",
            objects.len() + 1
        )
        .unwrap();
        let cache = tempfile::tempdir().unwrap();
        let only_last = inspect(pdf.as_bytes(), "合成卷", Some(vec![2]), cache.path());
        assert_eq!(only_last["status"], "completed", "{only_last}");
        assert_eq!(only_last["page_numbers"], json!([3]));
        assert_eq!(only_last["data"][0]["source_number"], 3);
        assert_eq!(only_last["data"][0]["source_review"]["native_pdf_page"], 3);
        assert_eq!(only_last["data"][0]["content"], "3. State the rule.");
        assert_eq!(only_last["data"][1]["content"], "4. Explain the answer.");
        assert_eq!(only_last["data"][0]["source"], "合成卷");
        assert_eq!(only_last["data"][0]["answer_markdown"], "");
        assert_eq!(only_last["data"][0]["image_paths"], json!([]));
        assert_eq!(only_last["diagnostics"]["model_requests"], 0);

        let mixed = inspect(pdf.as_bytes(), "合成卷", None, cache.path());
        assert_eq!(mixed["status"], "partial", "{mixed}");
        assert_eq!(mixed["page_numbers"], json!([1, 2, 3]));
        assert_eq!(mixed["data"].as_array().unwrap().len(), 3);
        assert_eq!(
            mixed["diagnostics"]["native_pdf_review_pages"][0]["page_number"],
            2
        );
        assert_eq!(mixed["data"][1]["source_number"], 3);
        let open = inspect(pdf.as_bytes(), "合成卷", Some(vec![0]), cache.path());
        assert_eq!(open["status"], "partial", "{open}");
        assert_eq!(open["data"], json!([]));
        assert_eq!(
            open["diagnostics"]["native_pdf_review_pages"][0]["page_number"],
            1
        );
        let range = inspect(pdf.as_bytes(), "合成卷", Some(vec![3]), cache.path());
        assert_eq!(range["status"], "error");
        assert_eq!(range["diagnostics"]["code"], "PDF_INVALID_PAGE_SELECTION");
    }
}
