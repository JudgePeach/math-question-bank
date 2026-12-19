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
fn resolve(name: &str) -> Option<(PathBuf, &'static str)> {
    let exe = format!("{name}{}", env::consts::EXE_SUFFIX);
    let real = |p: &Path| {
        if !p.is_absolute() || !p.is_file() {
            return false;
        }
        #[cfg(windows)]
        if !p
            .extension()
            .and_then(|s| s.to_str())
            .is_some_and(|s| s.eq_ignore_ascii_case("exe"))
        {
            return false;
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if p.metadata()
                .ok()
                .is_none_or(|m| m.permissions().mode() & 0o111 == 0)
            {
                return false;
            }
        }
        true
    };
    let env_key = match name {
        "pandoc" => Some("MATHBANK_PANDOC_PATH"),
        "xelatex" => Some("MATHBANK_XELATEX_PATH"),
        _ => None,
    };
    if let Some(p) = env_key
        .and_then(env::var_os)
        .map(PathBuf::from)
        .filter(|p| real(p))
    {
        return Some((p, "configured"));
    }
    let mut system = env::var_os("PATH").map_or_else(Vec::new, |e| {
        env::split_paths(&e)
            .filter(|d| d.is_absolute())
            .map(|d| d.join(&exe))
            .collect()
    });
    #[cfg(windows)]
    if name == "pandoc" {
        for base in ["ProgramFiles", "LOCALAPPDATA"] {
            if let Some(p) = env::var_os(base) {
                system.push(PathBuf::from(p).join("Pandoc").join(&exe));
            }
        }
    }
    #[cfg(not(windows))]
    for d in [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/Library/TeX/texbin",
        "/usr/bin",
    ] {
        system.push(Path::new(d).join(&exe));
    }
    system.into_iter().find(|p| real(p)).map(|p| (p, "system"))
}
pub fn executable(name: &str) -> Option<PathBuf> {
    resolve(name).map(|p| p.0)
}
fn command(dir: &Path, exe: &Path, args: &[&str]) -> Command {
    let mut cmd = Command::new(exe);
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
    cmd
}
fn wait(mut cmd: Command, timeout: Duration) -> Result<bool> {
    let mut child = cmd
        .spawn()
        .map_err(|_| unavailable("无法启动本地排版组件"))?;
    let start = Instant::now();
    loop {
        if let Some(exit) = child.try_wait()? {
            return Ok(exit.success());
        }
        if start.elapsed() > timeout {
            let _ = child.kill();
            let _ = child.wait();
            return Err(fail("排版超时，已停止本次操作"));
        }
        thread::sleep(Duration::from_millis(40));
    }
}
pub fn run(dir: &Path, name: &str, args: &[&str], timeout: Duration) -> Result<()> {
    let exe = executable(name).ok_or_else(|| {
        unavailable(match name {
            "xelatex" => "未安装 XeLaTeX 或不在 PATH 中",
            "pandoc" => "未安装 Pandoc 或不在 PATH 中",
            _ => "缺少可用的本地 PDF 光栅化组件",
        })
    })?;
    if wait(command(dir, &exe, args), timeout)? {
        return Ok(());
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
type ProbeCache = BTreeMap<
    &'static str,
    (
        PathBuf,
        Option<std::time::SystemTime>,
        Option<String>,
        Instant,
    ),
>;
static PROBE: LazyLock<Mutex<ProbeCache>> = LazyLock::new(Default::default);
fn version(dir: &Path, exe: &Path, kind: &str) -> Option<String> {
    let result = tempfile::tempfile().ok()?;
    let mut cmd = command(dir, exe, &["--version"]);
    cmd.stdout(result.try_clone().ok()?);
    if !wait(cmd, Duration::from_secs(4)).ok()? {
        return None;
    }
    use std::io::{Seek, SeekFrom};
    let mut result = result;
    result.seek(SeekFrom::Start(0)).ok()?;
    let mut text = String::new();
    result.take(4096).read_to_string(&mut text).ok()?;
    let line = text.lines().next()?.trim();
    if line.len() > 160 {
        return None;
    }
    let version = match kind {
        "pandoc" => {
            let v = line.strip_prefix("pandoc ")?;
            let release = v.split_ascii_whitespace().next()?;
            if release.split('.').next()?.parse::<u16>().ok()? < 3 {
                return None;
            }
            release
        }
        "xelatex" => {
            let v = line.strip_prefix("XeTeX ")?;
            return Some(format!(
                "XeTeX {}",
                v.chars()
                    .filter(|c| c.is_ascii_alphanumeric() || " -.()/".contains(*c))
                    .collect::<String>()
            ));
        }
        _ => return None,
    };
    if version.bytes().all(|b| b.is_ascii_digit() || b == b'.') {
        Some(format!("pandoc {version}"))
    } else {
        None
    }
}
pub fn status(kind: &str) -> Value {
    let (name, message) = match kind {
        "pandoc" => (
            "pandoc",
            "未找到可运行的 Pandoc 3；可手动安装或明确选择将公式转为图片。",
        ),
        "xelatex" => (
            "xelatex",
            "未找到可运行的 XeLaTeX；可安装 TeX Live 或仅导出 LaTeX 源码。",
        ),
        _ => return json!({"status":"unsupported","available":false}),
    };
    let mut out = json!({"status":"missing","available":false,"path":null,"version":null,"source":null,
        "platform":match (env::consts::OS,env::consts::ARCH){("macos","aarch64")=>"macos-arm64",("macos","x86_64")=>"macos-x86_64",("windows","x86_64")=>"windows-x86_64",_=>"other"},
        "download_size":null,"installation":"manual","message":message,
        "compatibility_mode":if name=="pandoc"{Some("raster")}else{None},
        "probe":"version"});
    if let Some((binary, source)) = resolve(name) {
        let modified = binary.metadata().ok().and_then(|m| m.modified().ok());
        let Ok(mut cache) = PROBE.lock() else {
            return out;
        };
        let cached = cache.get(name).filter(|v| {
            v.0 == binary && v.1 == modified && v.3.elapsed() < Duration::from_secs(20)
        });
        let version = if let Some(v) = cached {
            v.2.clone()
        } else {
            let v = tempfile::tempdir()
                .ok()
                .and_then(|d| version(d.path(), &binary, name));
            cache.insert(name, (binary, modified, v.clone(), Instant::now()));
            v
        };
        if let Some(v) = version {
            out["status"] = "ready".into();
            out["available"] = true.into();
            out["version"] = v.into();
            out["source"] = source.into();
            out["message"] = Value::Null;
        }
    }
    out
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
