//! Optional, locally installed Windows Poppler tools. Text is a review-only
//! extract, never a claim that formulas, figures or reading order are complete.
use super::{failure, MAX_PAGES};
use mathbank_core::files;
use serde_json::{json, Value};
use std::{
    env, fs,
    io::{self, Read, Write},
    os::windows::{ffi::OsStrExt, fs::OpenOptionsExt, process::CommandExt},
    path::{Component, Path, PathBuf, Prefix},
    process::{Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

const OPT_IN: &str = "MATHBANK_POPPLER_BIN";
const PAGE_BYTES: usize = 32 << 10;
const TOTAL_BYTES: usize = 256 << 10;
const STDERR_BYTES: usize = 8 << 10;
const SESSION_TIME: Duration = Duration::from_secs(15);
const PROCESS_TIME: Duration = Duration::from_secs(3);

pub(super) fn configured() -> bool {
    env::var_os(OPT_IN).is_some_and(|v| !v.is_empty())
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetDriveTypeW(root_path: *const u16) -> u32;
}

fn invalid() -> io::Error {
    io::Error::new(
        io::ErrorKind::InvalidInput,
        "untrusted local PDF utility path",
    )
}

// Hold all inspected directories against replacement. No network, mapped,
// removable or reparse-point path is allowed. This verifies the location,
// not the provenance of binaries that the user explicitly opted to trust.
fn pin_directories(path: &Path) -> io::Result<Vec<fs::File>> {
    let mut parts = path.components();
    let prefix = match parts.next() {
        Some(Component::Prefix(p))
            if matches!(p.kind(), Prefix::Disk(_) | Prefix::VerbatimDisk(_)) =>
        {
            p
        }
        _ => return Err(invalid()),
    };
    if parts.next() != Some(Component::RootDir) {
        return Err(invalid());
    }
    let mut at = PathBuf::from(prefix.as_os_str());
    at.push("\\");
    let root_wide: Vec<_> = at.as_os_str().encode_wide().chain([0]).collect();
    // SAFETY: root_wide owns a NUL-terminated, validated absolute drive root.
    if unsafe { GetDriveTypeW(root_wide.as_ptr()) } != 3 {
        return Err(invalid());
    }
    let mut pins = vec![];
    for component in parts {
        let Component::Normal(name) = component else {
            return Err(invalid());
        };
        at.push(name);
        let handle = fs::OpenOptions::new()
            .read(true)
            .share_mode(3) // share read/write, not delete
            .custom_flags(0x0220_0000) // BACKUP_SEMANTICS | OPEN_REPARSE_POINT
            .open(&at)?;
        let meta = handle.metadata()?;
        if !meta.is_dir() || files::linked(&meta) {
            return Err(invalid());
        }
        pins.push(handle);
    }
    if pins.is_empty() {
        return Err(invalid());
    }
    Ok(pins)
}

struct Tool {
    path: PathBuf,
    _pin: fs::File,
}

impl Tool {
    fn open(directory: &Path, name: &str) -> io::Result<Self> {
        let path = directory.join(name);
        let mut pin = fs::OpenOptions::new()
            .read(true)
            .share_mode(1) // pin the binary against replacement and writing
            .custom_flags(0x0020_0000)
            .open(&path)?;
        let meta = pin.metadata()?;
        let mut signature = [0; 2];
        if !meta.is_file()
            || files::linked(&meta)
            || pin.read_exact(&mut signature).is_err()
            || signature != *b"MZ"
        {
            return Err(invalid());
        }
        Ok(Self { path, _pin: pin })
    }
}

fn capture(
    reader: impl Read + Send + 'static,
    limit: usize,
) -> io::Result<mpsc::Receiver<io::Result<Vec<u8>>>> {
    let (sender, receiver) = mpsc::channel();
    thread::Builder::new().spawn(move || {
        let mut bytes = Vec::new();
        let result = reader.take((limit + 1) as u64).read_to_end(&mut bytes);
        let result = result.and_then(|_| {
            if bytes.len() > limit {
                Err(io::Error::other("PDF utility output limit"))
            } else {
                Ok(bytes)
            }
        });
        let _ = sender.send(result);
    })?;
    Ok(receiver)
}

#[derive(Debug)]
struct ToolOutput {
    success: bool,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
}

fn invoke(
    tool: &Tool,
    cwd: &Path,
    args: &[&std::ffi::OsStr],
    session_deadline: Instant,
    limit: usize,
) -> io::Result<ToolOutput> {
    let deadline = session_deadline.min(Instant::now() + PROCESS_TIME);
    if Instant::now() >= deadline {
        return Err(io::Error::new(
            io::ErrorKind::TimedOut,
            "PDF utility time limit",
        ));
    }
    let mut child = Command::new(&tool.path)
        .args(args)
        .current_dir(cwd)
        .env_clear()
        .env("LANG", "C")
        .env("LC_ALL", "C")
        .creation_flags(0x0800_0000) // CREATE_NO_WINDOW
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()?;
    let result = (|| {
        let out = capture(child.stdout.take().ok_or_else(invalid)?, limit)?;
        let err = capture(child.stderr.take().ok_or_else(invalid)?, STDERR_BYTES)?;
        let (mut stdout, mut stderr, mut status) = (None, None, None);
        loop {
            for (buffer, receiver) in [(&mut stdout, &out), (&mut stderr, &err)] {
                if buffer.is_none() {
                    match receiver.try_recv() {
                        Ok(result) => *buffer = Some(result?),
                        Err(mpsc::TryRecvError::Empty) => {}
                        Err(mpsc::TryRecvError::Disconnected) => {
                            return Err(io::Error::other("PDF utility pipe closed"));
                        }
                    }
                }
            }
            if status.is_none() {
                status = child.try_wait()?;
            }
            if let (Some(exit), Some(_), Some(_)) = (status, &stdout, &stderr) {
                return Ok(ToolOutput {
                    success: exit.success(),
                    stdout: stdout.unwrap(),
                    stderr: stderr.unwrap(),
                });
            }
            if Instant::now() >= deadline {
                return Err(io::Error::new(
                    io::ErrorKind::TimedOut,
                    "PDF utility time limit",
                ));
            }
            thread::sleep(Duration::from_millis(10));
        }
    })();
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

fn version(tool: &Tool, cwd: &Path, name: &str, deadline: Instant) -> io::Result<String> {
    let output = invoke(tool, cwd, &["-v".as_ref()], deadline, STDERR_BYTES)?;
    let prefix = format!("{name} version ");
    let identify = |bytes: &[u8]| {
        std::str::from_utf8(bytes)
            .ok()?
            .lines()
            .next()?
            .strip_prefix(&prefix)
            .filter(|s| {
                s.len() <= 24
                    && s.split('.').count() == 3
                    && s.split('.')
                        .all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
            })
            .map(str::to_owned)
    };
    if !output.success {
        return Err(invalid());
    }
    identify(&output.stderr)
        .or_else(|| identify(&output.stdout))
        .ok_or_else(invalid)
}

fn page_count(output: &[u8]) -> Option<u32> {
    let report = std::str::from_utf8(output).ok()?;
    let mut fields = report
        .lines()
        .filter_map(|line| line.strip_prefix("Pages:"));
    let count: u32 = fields.next()?.trim().parse().ok()?;
    if count == 0 || fields.next().is_some() {
        return None;
    }
    Some(count)
}

fn page_text(output: &[u8]) -> Option<&str> {
    let text = std::str::from_utf8(output).ok()?.strip_suffix('\x0c')?;
    // Actual page boundaries come from the tool's single trailing form feed.
    // Do not feed control characters/bidi overrides into the review surface.
    (!text.trim().is_empty()
        && text.chars().all(|c| {
            matches!(c, '\t' | '\n')
                || !(c.is_control()
                    || matches!(c, '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}' | '\u{fffd}'))
        }))
    .then(|| text.trim_end_matches('\n'))
}

fn extract(input: &[u8], selection: Option<Vec<u32>>, dir: &Path, tools: &Path) -> Value {
    let deadline = Instant::now() + SESSION_TIME;
    let unavailable = || {
        failure(
            "PDF_POPPLER_UNAVAILABLE",
            "已配置的本地 Poppler 工具不可用、不是匹配版本或无法安全读取；未生成题卡，原件已保留。",
        )
    };
    let Ok(_pins) = pin_directories(tools) else {
        return unavailable();
    };
    let (Ok(info), Ok(text)) = (
        Tool::open(tools, "pdfinfo.exe"),
        Tool::open(tools, "pdftotext.exe"),
    ) else {
        return unavailable();
    };
    let (Ok(info_version), Ok(text_version)) = (
        version(&info, dir, "pdfinfo", deadline),
        version(&text, dir, "pdftotext", deadline),
    ) else {
        return unavailable();
    };
    if info_version != text_version {
        return unavailable();
    }
    let source = dir.join("source.pdf");
    let write = || -> io::Result<()> {
        let mut file = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&source)?;
        file.write_all(input)
    };
    if write().is_err() {
        return failure(
            "PDF_POPPLER_LOCAL_COPY_FAILED",
            "无法建立本地临时核对副本；已保留原件，未生成题卡。",
        );
    }
    let source_guard = fs::OpenOptions::new()
        .read(true)
        .share_mode(1)
        .open(&source);
    let Ok(_source_guard) = source_guard else {
        return failure(
            "PDF_POPPLER_LOCAL_COPY_FAILED",
            "无法锁定本地核对副本；已保留原件，未生成题卡。",
        );
    };
    let setup = |command: &Tool, args: &[&std::ffi::OsStr], limit| {
        invoke(command, dir, args, deadline, limit)
    };
    // For pdfinfo '-f 1 -l 1' bounds dimension reporting, and does not change
    // the actual source page count printed by Poppler.
    let Some(count) = setup(
        &info,
        &[
            "-f".as_ref(),
            "1".as_ref(),
            "-l".as_ref(),
            "1".as_ref(),
            source.as_os_str(),
        ],
        PAGE_BYTES,
    )
    .ok()
    .filter(|out| out.success && out.stderr.is_empty())
    .and_then(|out| page_count(&out.stdout)) else {
        return failure(
            "PDF_POPPLER_SOURCE_UNREADABLE",
            "本地 Poppler 无法核对该 PDF 的总页数，例如原件损坏、加密或超过读取限制；原件已保留。",
        );
    };
    let selected: Vec<_> = match selection {
        Some(indices) if indices.iter().all(|&n| n < count) => {
            indices.into_iter().map(|n| n + 1).collect()
        }
        Some(_) => {
            return failure(
                "PDF_INVALID_PAGE_SELECTION",
                "所选页码超出原件范围。原件已保留。",
            )
        }
        None if count as usize <= MAX_PAGES => (1..=count).collect(),
        None => {
            return failure(
                "PDF_EXPLICIT_PAGE_RANGE_REQUIRED",
                "原件超过 32 页；请明确选择至多 32 页。原件已保留。",
            )
        }
    };
    let (mut reference, mut omitted, mut total) = (vec![], vec![], 0);
    for &number in &selected {
        let n = number.to_string();
        let args = [
            "-f".as_ref(),
            n.as_ref(),
            "-l".as_ref(),
            n.as_ref(),
            "-layout".as_ref(),
            "-enc".as_ref(),
            "UTF-8".as_ref(),
            "-eol".as_ref(),
            "unix".as_ref(),
            source.as_os_str(),
            "-".as_ref(),
        ];
        let output = setup(&text, &args, PAGE_BYTES);
        let Some(page) = output
            .as_ref()
            .ok()
            .filter(|out| out.success && out.stderr.is_empty())
            .and_then(|out| page_text(&out.stdout))
            .filter(|value| total + value.len() <= TOTAL_BYTES)
        else {
            omitted.push(number);
            continue;
        };
        total += page.len();
        reference.push(json!({"page_number":number,"text":page}));
    }
    let message = if reference.is_empty() {
        "本地 Poppler 未取得可显示的文本，可能是扫描页、含异常字符或超过上限。没有生成题卡；原件已保留。"
    } else {
        "已提取所选页的可读文字供人工参考。图片、数学与版式完整性未经核验；没有生成题卡。请对照已保留的原件。"
    };
    json!({"status":"partial","error":message,"data":[],"page_numbers":selected,
        "diagnostics":{"native_pdf_queue":true,"native_pdf_text_only":true,
            "engine":"poppler-local-text","engine_version":text_version,"source_page_count":count,
            "native_pdf_text_pages":reference,"native_pdf_text_omitted_pages":omitted,
            "warnings":[message],"model_requests":0}})
}

pub(super) fn process(bytes: &[u8], selection: Option<Vec<u32>>, scratch: &Path) -> Value {
    let Some(config) = env::var_os(OPT_IN).filter(|v| !v.is_empty()) else {
        return failure(
            "MUPDF_UNAVAILABLE",
            "此便携构建未启用本地 PDF 组件；原件已保留。",
        );
    };
    let Ok(temp) = tempfile::Builder::new()
        .prefix("pdf-review-")
        .tempdir_in(scratch)
    else {
        return failure(
            "PDF_POPPLER_LOCAL_COPY_FAILED",
            "无法建立本地临时核对区；已保留原件，未生成题卡。",
        );
    };
    extract(bytes, selection, temp.path(), Path::new(&config))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn does_not_trust_pdfinfo_metadata_page_duplicates_or_controls() {
        assert_eq!(page_count(b"Title: plain\nPages:   3\n"), Some(3));
        assert_eq!(page_count(b"Title: injected\nPages: 1\nPages: 3\n"), None);
        assert_eq!(page_count(b"Pages: 0\n"), None);
        assert_eq!(page_text(b"1. example\n\x0c"), Some("1. example"));
        assert_eq!(page_text(b"1. unbounded"), None);
        assert_eq!(page_text(b"1. fake\x0c\x0c"), None);
        assert_eq!(page_text("1. invalid\u{202e}\x0c".as_bytes()), None);
        assert_eq!(page_text(b"\x0c"), None);
    }

    #[test]
    fn relative_or_unc_component_paths_are_not_trusted() {
        assert!(pin_directories(Path::new("relative")).is_err());
        assert!(pin_directories(Path::new(r"\\invalid\pdf")).is_err());
    }

    #[test]
    fn accepts_absent_opt_in_without_opening_a_scratch_directory() {
        if !configured() {
            let missing = Path::new(r"C:\mathbank-unused-test-scratch");
            let report = process(b"", None, missing);
            assert_eq!(report["diagnostics"]["code"], "MUPDF_UNAVAILABLE");
            assert_eq!(report["data"], json!([]));
        }
    }

    #[test]
    fn pipe_capture_aborts_at_the_byte_ceiling() {
        let reader = io::Cursor::new(vec![b'x'; 1025]);
        assert!(capture(reader, 1024)
            .unwrap()
            .recv_timeout(Duration::from_secs(1))
            .unwrap()
            .is_err());
    }

    #[test]
    #[ignore = "requires independently installed Poppler and explicit MATHBANK_POPPLER_BIN"]
    fn windows_poppler_uses_original_page_numbers_and_only_returns_review_text() {
        use std::fmt::Write as _;
        fn fixture() -> String {
            let mut objects = vec![
                "<< /Type /Catalog /Pages 2 0 R >>".to_owned(),
                "<< /Type /Pages /Kids [4 0 R 6 0 R 8 0 R] /Count 3 >>".to_owned(),
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>".to_owned(),
            ];
            for stream in [
                "BT /F1 12 Tf 40 680 Td (1. Window test first original page.) Tj ET",
                "BT /F1 12 Tf 40 680 Td (2. Window test second original page.) Tj ET",
                "",
            ] {
                let content_ref = objects.len() + 2;
                objects.push(format!("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 720] /Resources << /Font << /F1 3 0 R >> >> /Contents {content_ref} 0 R >>"));
                objects.push(format!(
                    "<< /Length {} >>\nstream\n{stream}\nendstream",
                    stream.len()
                ));
            }
            let mut out = "%PDF-1.4\n".to_owned();
            let mut offsets = vec![];
            for (i, obj) in objects.iter().enumerate() {
                offsets.push(out.len());
                writeln!(out, "{} 0 obj\n{obj}\nendobj", i + 1).unwrap();
            }
            let xref = out.len();
            writeln!(out, "xref\n0 {}\n0000000000 65535 f ", objects.len() + 1).unwrap();
            for offset in offsets {
                writeln!(out, "{offset:010} 00000 n ").unwrap();
            }
            writeln!(
                out,
                "trailer\n<< /Size {} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF",
                objects.len() + 1
            )
            .unwrap();
            out
        }
        assert!(
            configured(),
            "opt in to a pre-installed copy to run this test"
        );
        let scratch = tempfile::tempdir().unwrap();
        let raw = fixture();
        let report = process(raw.as_bytes(), Some(vec![1, 2]), scratch.path());
        assert_eq!(report["status"], "partial", "{report}");
        assert_eq!(report["page_numbers"], json!([2, 3]));
        assert_eq!(report["data"], json!([]));
        let diagnostics = &report["diagnostics"];
        assert_eq!(diagnostics["engine"], "poppler-local-text", "{report}");
        assert_eq!(diagnostics["source_page_count"], 3);
        assert_eq!(
            diagnostics["native_pdf_text_pages"],
            json!([
                {"page_number":2,"text":"2. Window test second original page."}
            ])
        );
        assert_eq!(diagnostics["native_pdf_text_omitted_pages"], json!([3]));
        assert_eq!(diagnostics["model_requests"], 0);
        assert_eq!(fs::read_dir(scratch.path()).unwrap().count(), 0);
        let out_of_range = process(raw.as_bytes(), Some(vec![4]), scratch.path());
        assert_eq!(
            out_of_range["diagnostics"]["code"],
            "PDF_INVALID_PAGE_SELECTION"
        );
        assert_eq!(fs::read_dir(scratch.path()).unwrap().count(), 0);
    }
}
