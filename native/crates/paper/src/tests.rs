use super::*;
use crate::model::{build, source_text};
fn payload() -> Value {
    json!({"title":"标题","questions":[{"id":1,"score":0,"solution_space_lines":2},{"id":2,"score":3}],"section_order":["detailed_answer","single_choice"]})
}
#[test]
fn ids_and_fields() {
    for v in [
        json!({"questions":[]}),
        json!({"questions":[{"id":1},{"id":"1"}]}),
        json!({"questions":[{"id":true}]}),
        json!({"questions":[{"id":"../1"}]}),
    ] {
        assert!(ids(&v).is_err());
    }
    let s = "中🟢见例1。";
    let refs = json!([{"field":"content","start":3,"end":5,"text":"例1","seq_num":6,"status":"resolved","field_sha256":hash(s)},{"field":"content","start":3,"end":5,"text":"例1","label_key":"例2","status":"target_deleted","field_sha256":hash(s)}]);
    let mut q = json!({"content":s,"question_references":refs});
    assert_eq!(
        source_text(&q, "content"),
        "中🟢见题库第 6 题（原例1；例2目标已删除）。"
    );
    q["content"] = "中🟢见例1。已改".into();
    assert_eq!(source_text(&q, "content"), q["content"].as_str().unwrap());
}
#[test]
fn native_content_and_teacher_boundaries() {
    let q1 = json!({"id":1,"question_type":"detailed_answer","content":"<!-- MathBank source attribution:\n作者\n-->\n\n证明 $\\frac{1}{x}$","answer_markdown":"保密 ![答案](/static/uploads/secret.png)","image_paths":["/static/uploads/secret.png"]});
    let q2 = json!({"id":2,"question_type":"single_choice","content":"第二题","answer_markdown":"答案二"});
    let qs = [q1, q2];
    let p = payload();
    let student = build(&p, &qs, false, false).unwrap();
    let t = render::latex(&student, "");
    assert!(t.contains("（0分）"));
    assert!(!t.contains("保密") && !t.contains("secret.png") && !t.contains("作者"));
    assert!(t.find("证明").unwrap() < t.find("第二题").unwrap());
    let bad = json!({"questions":[{"id":1,"score":105},{"id":2}]});
    assert!(build(&bad, &qs, false, false).is_err());
}
#[test]
fn unsupported_commands_are_not_executed() {
    for input in [
        r"$\input{local}$",
        r"$\begin{document}x\end{document}$",
        r"$x^^41$",
        r"\begin{tikzpicture}\draw [unregistered] (0,0)--(1,1);\end{tikzpicture}",
        r"$\frac{x}{y$",
        r"$x_2",
        r"$\end{matrix}$",
    ] {
        let q = json!({"id":1,"question_type":"single_choice","content":input});
        assert!(
            build(&json!({"questions":[{"id":1}]}), &[q], false, false).is_err(),
            "unexpected input accepted"
        );
    }
}

#[test]
fn legacy_school_notation_fixture_is_consumed_without_rewriting_storage() {
    let samples: Value = serde_json::from_str(include_str!(
        "../../../../tests/fixtures/school_math_symbols.json"
    ))
    .unwrap();
    let mut n = 0;
    for sample in samples["samples"].as_array().unwrap() {
        let input = sample["latex"].as_str().unwrap();
        let id = sample["id"].as_str().unwrap();
        let q = json!({"question_type":"detailed_answer","id":1,"content":format!("已知 \u{24}{input}\u{24}。")});
        let result = build(
            &json!({"questions":[{"id":1,"score":0}]}),
            std::slice::from_ref(&q),
            false,
            false,
        );
        let supported = sample["scope"] != "custom_shorthand"
            && !matches!(id, "blackboard_mathds" | "blackboard_mathbbm");
        assert_eq!(result.is_ok(), supported, "{id}");
        n += usize::from(supported);
    }
    assert_eq!(n, 114);
}
#[test]
fn blanks_never_publish_private_answers_or_answer_images() {
    let q = json!({"id":1,"question_type":"fill_in_blank","content":r"数值 \fillin[width=2cm][$SECRET$]；又 $x=\fillin[9]$。","answer_markdown":"另解"});
    let p = json!({"questions":[{"id":1}]});
    let d = build(&p, std::slice::from_ref(&q), false, false).unwrap();
    let tex = render::latex(&d, "");
    assert!(!tex.contains("SECRET") && !tex.contains("[9]"));
    let d = build(&p, &[q], true, false).unwrap();
    assert!(render::latex(&d, "").contains("SECRET"));
}
