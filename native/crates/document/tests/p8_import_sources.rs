use mathbank_document::imports::{
    draft, preflight,
    Format::{Markdown, Tex},
};
use std::collections::BTreeMap;
const LIMIT: usize = 5 * 1024 * 1024;
#[test]
fn file_inspection_matches_legacy_utf8_utf16_and_gb18030_fields() {
    let s = "# 高一试卷\n\n1. 计算 $x+1$。";
    let (gb, _, error) = encoding_rs::GB18030.encode(s);
    assert!(!error);
    let little: Vec<_> = [0xff, 0xfe]
        .into_iter()
        .chain(s.encode_utf16().flat_map(u16::to_le_bytes))
        .collect();
    let big: Vec<_> = [0xfe, 0xff]
        .into_iter()
        .chain(s.encode_utf16().flat_map(u16::to_be_bytes))
        .collect();
    for (b, encoding) in [
        (s.as_bytes(), "utf-8-sig"),
        (gb.as_ref(), "gb18030"),
        (&little, "utf-16"),
        (&big, "utf-16"),
    ] {
        let r = preflight(Markdown, b, LIMIT).unwrap();
        assert_eq!(r["source"], s);
        assert_eq!(r["title"], "高一试卷");
        assert_eq!(r["diagnostics"]["encoding"], encoding);
        assert_eq!(r["diagnostics"]["encoding_fallback"], encoding == "gb18030");
    }
    assert!(preflight(Tex, b"", LIMIT).is_err());
    assert!(preflight(Markdown, b"content", 2).is_err());
}
#[test]
fn markdown_h1_reference_literals_and_anchored_original_answers() {
    let title = "~~~md\n# Fake\n~~~\n<!-- # Other -->\n高一期末\n======\n";
    assert_eq!(
        preflight(Markdown, title.as_bytes(), LIMIT).unwrap()["title"],
        "高一期末"
    );
    let src="# 原卷\n\n1. 增长 20%，$r=20\\%$。 ![题](figs/curve.png \"题图\")\n```md\n2. ![代码](curve.png)\n```\n2. 计算 \\(x+1\\)。\n\n参考答案：\n1. 先看 ![答案](<curve.png> \"原图\")，$r$。\n2. \\(2\\)。";
    let map = BTreeMap::from([("CURVE.PNG".into(), "/static/uploads/test.png".into())]);
    let out = draft(Markdown, src, "", &map, LIMIT).unwrap();
    let q = out["questions"].as_array().unwrap();
    assert_eq!(q.len(), 2);
    assert_eq!(q[0]["source"], "原卷");
    assert_eq!(q[0]["content"],"增长 20\\%，$r=20\\%$。 ![题](/static/uploads/test.png \"题图\")\n```md\n2. ![代码](curve.png)\n```");
    assert_eq!(
        q[0]["answer_markdown"],
        "先看 ![答案](</static/uploads/test.png> \"原图\")，$r$。"
    );
    assert_eq!(
        q[0]["image_paths"],
        serde_json::json!(["/static/uploads/test.png"])
    );
    assert_eq!(q[1]["answer_markdown"], r"\(2\)。");
    assert_eq!(out["source"], src);
}
#[test]
fn tex_preflight_and_draft_preserve_macros_choices_table_and_figure_position() {
    let src = r"\documentclass{exam}
% ordinary comment
\newcommand{\R}{\mathbb{R}}
\newcommand{\abs}[1]{\left|#1\right|}
\title{\textbf{代数试卷}}
\begin{document}
\begin{questions}
\question 已知 $x\in\R$，求 $\abs{x}$。
\begin{choices}\choice $a$ \CorrectChoice $b$\end{choices}
\question 如图\includegraphics[width=4cm]{figs/chart}。
\begin{tabular}{cc}甲&乙\\1&2\end{tabular}
【答案】\(\frac{1}{2}\)
\end{questions}
\end{document}";
    let pf = preflight(Tex, src.as_bytes(), LIMIT).unwrap();
    assert_eq!(pf["title"], "代数试卷");
    assert_eq!(pf["source"], src);
    for (k, n) in [
        ("comments_removed", 1),
        ("macros_found", 2),
        ("macros_expanded", 2),
        ("question_count_estimate", 2),
        ("choice_commands_converted", 2),
        ("table_environment_count", 1),
    ] {
        assert_eq!(pf["diagnostics"][k], n, "{k}")
    }
    let map = BTreeMap::from([("CHART.PNG".into(), "/static/uploads/chart.png".into())]);
    let out = draft(Tex, src, "", &map, LIMIT).unwrap();
    let q = &out["questions"];
    assert_eq!(
        q[0]["content"],
        "已知 $x\\in\\mathbb{R}$，求 $\\left|x\\right|$。\n\nA. $a$\n\nB. $b$"
    );
    assert_eq!(q[0]["answer_markdown"], "B");
    let raw = q[0]["source_review"]["source_excerpt"].as_str().unwrap();
    assert!(raw.contains(r"$x\in\R$") && raw.contains(r"\CorrectChoice $b$"));
    assert!(!raw.contains(r"\mathbb{R}"));
    assert_eq!(q[0]["question_type"], "single_choice");
    assert!(q[1]["content"]
        .as_str()
        .unwrap()
        .starts_with("如图![插图](/static/uploads/chart.png)。"));
    assert!(q[1]["content"]
        .as_str()
        .unwrap()
        .contains(r"\begin{tabular}{cc}甲&乙\\1&2\end{tabular}"));
    assert_eq!(q[1]["answer_markdown"], r"\(\frac{1}{2}\)");
}
#[test]
fn ambiguous_sources_and_incomplete_images_produce_no_candidates() {
    let empty = BTreeMap::new();
    for s in [
        "unmarked",
        "1. $x\0y$",
        "1. one\n3. lost?",
        "Shared stem\n1. q",
        "1. a ![missing](chart.png)",
        "1. ![external](https://invalid.example/a.png)",
        "1. ![x][fig]",
        "1. $x",
        "1. q\n2. v\n参考答案：\n1. first",
        "1. q\n【答案】answer\n参考答案：\n1. other",
    ] {
        assert!(draft(Markdown, s, "", &empty, LIMIT).is_err(), "{s:?}")
    }
    for s in [
        r"\begin{document}\question q\input{other}\end{document}",
        r"\begin{document}\question q\end{document} trailing",
        r"\newcommand{\foo}[2]{#1+#2}\begin{document}\question $\foo{a}{b}$\end{document}",
    ] {
        assert!(draft(Tex, s, "", &empty, LIMIT).is_err(), "{s:?}")
    }
    let ambiguous = BTreeMap::from([
        ("a.png".into(), "/static/uploads/1.png".into()),
        ("a.jpg".into(), "/static/uploads/2.jpg".into()),
    ]);
    assert!(draft(Markdown, "1. ![original](a)", "", &ambiguous, LIMIT).is_err());
}

#[test]
fn frozen_preflight_diagnostics_match_in_full() {
    use base64::{engine::general_purpose::STANDARD, Engine as _};
    let fixture: serde_json::Value =
        serde_json::from_str(include_str!("p8_import_golden.json")).unwrap();
    for case in fixture["cases"].as_array().unwrap() {
        let fmt = if case["format"] == "tex" {
            Tex
        } else {
            Markdown
        };
        let bytes = STANDARD.decode(case["base64"].as_str().unwrap()).unwrap();
        let actual = preflight(fmt, &bytes, LIMIT).unwrap();
        assert_eq!(actual, case["response"], "{}", case["response"]["source"]);
    }
}

#[test]
fn tex_environments_separate_original_solutions_but_reject_dynamic_preambles() {
    let body = r"\begin{exercise}求 $x$。\begin{solution}答案为 \(2\)。\end{solution}\end{exercise}
\begin{problem}计算 $y$。\begin{proof}由 $a=b$ 得证。\end{proof}\end{problem}";
    let d = draft(Tex, body, "", &BTreeMap::new(), LIMIT).unwrap();
    assert_eq!(d["questions"][0]["content"], "求 $x$。");
    assert_eq!(d["questions"][0]["answer_markdown"], r"答案为 \(2\)。");
    assert_eq!(d["questions"][1]["answer_markdown"], "由 $a=b$ 得证。");
    assert_eq!(d["source"], body);
    for source in [
        r"\let\foo\sin\begin{document}\question $\foo x$\end{document}",
        r"\usepackage{custom-course}\begin{document}\question $\cost x$\end{document}",
        r"\begin{question}a\end{question} unattached",
        r"\question q\begin{solution}A\end{solution} next?",
    ] {
        assert!(
            draft(Tex, source, "", &BTreeMap::new(), LIMIT).is_err(),
            "{source}"
        )
    }
}
#[test]
fn markdown_list_continuation_image_is_never_confused_with_an_indented_code_sample() {
    let map = BTreeMap::from([("pic.png".into(), "/static/uploads/ok.png".into())]);
    let out = draft(
        Markdown,
        "1. 观察\n    ![图](pic.png)\n再访问 https://example.invalid/a%20b",
        "",
        &map,
        LIMIT,
    )
    .unwrap();
    assert_eq!(
        out["questions"][0]["content"],
        "观察\n    ![图](/static/uploads/ok.png)\n再访问 https://example.invalid/a%20b"
    );
}

#[test]
fn never_guess_a_duplicate_json_image_mapping() {
    use mathbank_document::imports::parse_image_mapping;
    for bad in [
        r#"{"plot.png":"a","plot.png":"b"}"#,
        r#"{}{}"#,
        r#"{"plot.png":123}"#,
    ] {
        assert!(parse_image_mapping(bad).is_err())
    }
    assert_eq!(
        parse_image_mapping(r#"{"figure":"x"}"#).unwrap()["figure"],
        "x"
    );
}
