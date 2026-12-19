//! Bounded local subprocesses; no shell, no user-supplied program or arguments.
use super::*;
use std::{
    collections::VecDeque,
    env, fs,
    io::Read,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{LazyLock, Mutex},
    thread,
    time::{Duration, Instant},
};
pub fn executable(name: &str) -> Option<PathBuf> {
    let exe = format!("{name}{}", env::consts::EXE_SUFFIX);
    env::split_paths(&env::var_os("PATH")?)
        .filter(|d| d.is_absolute())
        .map(|d| d.join(&exe))
        .find(|p| p.is_file())
}
pub fn run(dir: &Path, name: &str, args: &[&str], timeout: Duration) -> Result<()> {
    let exe = executable(name).ok_or_else(|| {
        unavailable(match name {
            "xelatex" => "未安装 XeLaTeX 或不在 PATH 中",
            "pandoc" => "未安装 Pandoc 或不在 PATH 中",
            _ => "缺少可用的本地 PDF 光栅化组件",
        })
    })?;
    let mut cmd = Command::new(&exe);
    cmd.current_dir(dir)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    // Never inherit credentials, project paths or user-controlled TeX search directories.
    cmd.env_clear();
    for var in [
        "SystemRoot",
        "WINDIR",
        "SystemDrive",
        "PATH",
        "TEMP",
        "TMP",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "LANG",
        "LC_ALL",
        "FONTCONFIG_PATH",
    ] {
        if let Some(v) = env::var_os(var) {
            cmd.env(var, v);
        }
    }
    cmd.env("openin_any", "p")
        .env("openout_any", "p")
        .env("shell_escape", "f")
        .env("TEXMFOUTPUT", dir);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd
        .spawn()
        .map_err(|_| unavailable("无法启动本地排版组件"))?;
    let start = Instant::now();
    loop {
        if let Some(exit) = child.try_wait()? {
            if exit.success() {
                return Ok(());
            }
            break;
        }
        if start.elapsed() > timeout {
            let _ = child.kill();
            let _ = child.wait();
            return Err(fail("排版超时，已停止本次操作"));
        }
        thread::sleep(Duration::from_millis(40));
    }
    let mut e = fail(match name {
        "xelatex" => "XeLaTeX 编译失败",
        "pandoc" => "Pandoc 转换失败",
        _ => "公式图片回退失败",
    });
    // Do not echo paths, source or full compiler logs. Expose a stable category and line.
    if name == "xelatex" {
        let mut log = String::new();
        if let Ok(f) = fs::File::open(dir.join("main.log")) {
            let _ = f.take(3 << 20).read_to_string(&mut log);
        }
        e.line = log.lines().find_map(|line| {
            line.strip_prefix("l.")?
                .split_whitespace()
                .next()?
                .parse()
                .ok()
        });
        for (needle, label) in [
            ("Missing character:", "字体缺字，已阻止不完整 PDF"),
            ("Undefined control sequence", "模板或公式存在不能识别的命令"),
            ("not found", "缺少 XeLaTeX 宏包或字体"),
            ("Missing $", "公式边界不完整"),
        ] {
            if log
                .lines()
                .any(|l| l.starts_with("!") && l.contains(needle))
            {
                e.message = label.into();
                break;
            }
        }
    }
    Err(e)
}
type Cache = VecDeque<(String, Vec<u8>)>;
static CACHE: LazyLock<Mutex<Cache>> = LazyLock::new(Default::default);
pub fn pdf(dir: &Path, source: &str) -> Result<Vec<u8>> {
    // Source embeds content-addressed image names. Change of compiler version/path/mtime
    // invalidates the in-process, byte- and entry-bounded cache.
    let xe = executable("xelatex").ok_or_else(|| unavailable("未安装 XeLaTeX 或不在 PATH 中"))?;
    let key = hash(format!(
        "p9-fontcheck-v1:{}:{:?}:{}",
        xe.display(),
        xe.metadata()?.modified().ok(),
        source
    ));
    if let Ok(mut cache) = CACHE.lock() {
        if let Some(pos) = cache.iter().position(|v| v.0 == key) {
            let hit = cache.remove(pos).unwrap();
            let bytes = hit.1.clone();
            cache.push_back(hit);
            return Ok(bytes);
        }
    }
    let sandbox = tempfile::Builder::new().prefix("pdf-").tempdir_in(dir)?;
    if dir.join("images").is_dir() {
        fs::create_dir(sandbox.path().join("images"))?;
        for file in fs::read_dir(dir.join("images"))? {
            let file = file?;
            if file.file_type()?.is_file() {
                fs::copy(
                    file.path(),
                    sandbox.path().join("images").join(file.file_name()),
                )?;
            }
        }
    }
    fs::write(sandbox.path().join("main.tex"), source)?;
    for _ in 0..2 {
        run(
            sandbox.path(),
            "xelatex",
            &[
                "-no-shell-escape",
                "-interaction=nonstopmode",
                "-halt-on-error",
                "main.tex",
            ],
            crate::LATEX_EXPORT,
        )
        .map_err(|mut e| {
            if let Some(line) = e.line {
                e.question_id = source
                    .lines()
                    .take(line)
                    .filter_map(|s| s.strip_prefix("% MathBank-Question-ID: ")?.parse().ok())
                    .last();
            }
            e
        })?;
    }
    let log = fs::read(sandbox.path().join("main.log"))?;
    if String::from_utf8_lossy(&log).contains("Missing character:") {
        return Err(fail("字体缺字，未返回不完整 PDF"));
    }
    let bytes = mathbank_core::files::read(&sandbox.path().join("main.pdf"), 48 << 20)?;
    if !bytes.starts_with(b"%PDF-")
        || !bytes.ends_with(b"%%EOF\n") && !bytes.ends_with(b"%%EOF\r\n")
    {
        return Err(fail("PDF 输出不完整"));
    }
    if let Ok(mut cache) = CACHE.lock() {
        while !cache.is_empty()
            && (cache.len() >= 12
                || cache.iter().map(|v| v.1.len()).sum::<usize>() + bytes.len() > 48 << 20)
        {
            cache.pop_front();
        }
        cache.push_back((key, bytes.clone()));
    }
    Ok(bytes)
}
pub fn raster(dir: &Path, body: &str, math: bool) -> Result<(String, f64, f64)> {
    let sandbox = tempfile::Builder::new()
        .prefix("fallback-")
        .tempdir_in(dir)?;
    let source=format!("\\documentclass[border=1pt]{{standalone}}\n\\usepackage[UTF8,fontset=fandol]{{ctex}}\n{}\n\\tracinglostchars=3\n\\usepackage{{adjustbox}}\n\\begin{{document}}\n\\begin{{adjustbox}}{{max width=15cm,max height=6cm}}{}\\end{{adjustbox}}\n\\end{{document}}",render::MATH_PREAMBLE,if math{format!(r"\(\displaystyle {body}\)")}else{body.into()});
    let bytes = pdf(sandbox.path(), &source)?;
    fs::write(sandbox.path().join("input.pdf"), bytes)?;
    run(
        sandbox.path(),
        "pdftocairo",
        &["-singlefile", "-png", "-r", "160", "input.pdf", "fall"],
        Duration::from_secs(40),
    )?;
    let png = mathbank_core::files::read(&sandbox.path().join("fall.png"), 6 << 20)?;
    let path = format!("images/f{}.png", &hash(&png)[..32]);
    let (w, h) = image::ImageReader::new(std::io::Cursor::new(&png))
        .with_guessed_format()?
        .into_dimensions()
        .map_err(|_| fail("回退图片无效"))?;
    if u64::from(w) * u64::from(h) > 8_000_000 {
        return Err(fail("回退图片过大"));
    }
    fs::create_dir_all(dir.join("images"))?;
    fs::write(dir.join(&path), png)?;
    Ok((path, w as f64 / 160. * 2.54, h as f64 / 160. * 2.54))
}
