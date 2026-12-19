//! Only creates new synthetic labs, never accepts an existing root or arbitrary destination.
use mathbank_core::paths::Project;
use serde_json::{json, Value};
use std::{fs, path::PathBuf};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../.system_generated/native-validation");
    fs::create_dir_all(&base)?;
    let root = base.join(format!("p5-paper-{}", uuid::Uuid::new_v4().simple()));
    fs::create_dir(&root)?;
    fs::write(
        root.join(".mathbank-lab"),
        "7522ac3aa20f3cfe58eec81697a5934f3568fe8a",
    )?;
    fs::create_dir_all(root.join("static/uploads"))?;
    let mut img = image::RgbImage::new(240, 120);
    for (x, y, pixel) in img.enumerate_pixels_mut() {
        let a = 120i32 - (x as i32 - 120).abs();
        let val = if (a / 2 - y as i32).abs() < 2 { 0 } else { 255 };
        *pixel = image::Rgb([val, val, val]);
    }
    img.save(root.join("static/uploads/figure.png"))?;
    let qs = vec![
        json!({"id":1,"question_type":"single_choice","content":r"常数 $\iu+\eu$ 与 $\sfrac{3}{4}$，▱ 的圆弧 $\widearc{AB}$ 与角度 $\ang{30}$。\begin{choices}\item $2$\item $3$\end{choices}","answer_markdown":"TEACHER-ONLY：选 B。"}),
        json!({"id":2,"question_type":"detailed_answer","content":"函数 $f(x)=\\frac{x^2}{2}$ 的示意图：![图](/static/uploads/figure.png)\n\n| 项目 | 值 |\n|---|---|\n| 甲 | $x^2$ |","answer_markdown":r"分式 $\frac{1}{2}$；回退样本 $\cfrac[l]{1}{2}$。","image_paths":["/static/uploads/figure.png"],"image_layouts":{"figure.png":{"align":"right","size":"small"}}}),
        json!({"id":3,"question_type":"detailed_answer","content":r"读图。 \begin{tikzpicture}\draw[thick] (0,0)--(1.8,0)--(0,1)--cycle;\end{tikzpicture}","answer_markdown":"三角形。"}),
    ];
    let mut p = json!({"title":"合成数学校验卷","subtitle":"学生与教师试卷","paper_type":"exam_19","questions":[{"id":1,"score":0},{"id":2,"score":9,"solution_space_lines":3,"figure_size":"small"},{"id":3,"score":8,"solution_space_lines":2}],"as_single_docx":true});
    let project = Project::open(&root)?;
    for (target, file) in [
        ("tex", "sources.zip"),
        ("bundle", "bundle.zip"),
        ("word", "student.docx"),
        ("word", "teacher.docx"),
    ] {
        p["include_answers"] = Value::Bool(file == "teacher.docx");
        let a = mathbank_paper::export(&project, target, &p, &qs)?;
        fs::write(root.join(file), a.bytes)?;
        println!("{file}: native={} fallback={}", a.native, a.fallback);
    }
    if std::env::args().any(|a| a == "--mixed") {
        let mut questions = vec![];
        let mut cart = vec![];
        for n in 1..=24 {
            let mut q = qs[if n % 5 == 0 {
                1
            } else if n % 5 == 1 {
                0
            } else {
                2
            }]
            .clone();
            if n % 5 == 2 {
                q = json!({"content":r"填空 $x=\fillin[width=2cm][FILLPRIVATE]$。","question_type":"fill_in_blank","answer_markdown":"填空说明。"});
            } else if n % 5 == 3 {
                q = json!({"content":"计算函数 $f(x)=x^2+1$ 在给定区间内的最小值。","question_type":"detailed_answer","answer_markdown":"取到最小值。"});
            } else if n % 5 == 4 {
                q = json!({"content":"证明命题 $x^2+1>0$。","question_type":"detailed_answer","answer_markdown":"由平方非负可得。"});
            }
            q["id"] = n.into();
            q["content"] = format!("QMARK{n:02} {}", q["content"].as_str().unwrap()).into();
            if n == 24 {
                q["answer_markdown"] = "FINALANSWER：证明结束。".into();
            }
            questions.push(q);
            cart.push(json!({"id":n,"score":if n%3==0{0}else{5},"solution_space_lines":if n%3==0{5}else{2}}));
        }
        let mut opts = json!({"title":"综合分页验证","questions":cart,"paper_type":"exam","solution_space_default":1,"as_single_docx":true});
        for teacher in [false, true] {
            opts["include_answers"] = teacher.into();
            for (target, ext) in [("word", "docx"), ("pdf", "pdf")] {
                let file = format!(
                    "mixed-{}.{}",
                    if teacher { "teacher" } else { "student" },
                    ext
                );
                let a = mathbank_paper::export(&project, target, &opts, &questions)?;
                println!("{file}: native={}, fallback={}", a.native, a.fallback);
                fs::write(root.join(file), a.bytes)?;
            }
        }
    }
    if std::env::args().any(|x| x == "--symbols") {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../../tests/fixtures/school_math_symbols.json"
        ))?;
        let mut qs = vec![];
        let mut cart = vec![];
        for s in fixture["samples"].as_array().unwrap() {
            let slug = s["id"].as_str().unwrap();
            if s["scope"] == "custom_shorthand"
                || matches!(slug, "blackboard_mathds" | "blackboard_mathbbm")
            {
                continue;
            }
            let n = qs.len() + 1;
            let formula = s["latex"].as_str().unwrap();
            qs.push(json!({"id":n,"question_type":"detailed_answer","content":format!("{slug}：\u{24}{formula}\u{24}。")}));
            cart.push(json!({"id":n,"score":0,"solution_space_lines":0}));
        }
        let p = json!({"title":"原版符号样本","paper_type":"quiz","questions":cart,"as_single_docx":true});
        for (route, file) in [
            ("tex", "symbols-tex.zip"),
            ("pdf", "symbols.pdf"),
            ("word", "symbols.docx"),
        ] {
            let a = mathbank_paper::export(&project, route, &p, &qs)?;
            fs::write(root.join(file), a.bytes)?;
            println!(
                "{file}: samples={}, native={}, fallback={}",
                qs.len(),
                a.native,
                a.fallback
            );
        }
    }
    println!(
        "SYNTHETIC_LAB={}",
        root.file_name().unwrap().to_string_lossy()
    );
    Ok(())
}
