//! Local source evidence for manual image review, not a recognition engine.
//! This endpoint has no settings/credential access, external calls or question writer.
use super::*;
use mathbank_core::files;
use std::{
    io::ErrorKind,
    path::{Path, PathBuf},
    sync::Mutex,
};

const ROUTE: &str = "/api/import/ocr-source";
const MAX_IMAGE_BYTES: u64 = 8 << 20;
const MAX_PIXELS: u64 = 16_000_000;
const MAX_FILES: usize = 64;
const MAX_TOTAL_BYTES: u64 = 128 << 20;
const STORAGE: &str = "native-ocr-sources";
static DECODE: Mutex<()> = Mutex::new(());

fn identifier(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn get_id(path: &str) -> Option<&str> {
    path.strip_prefix(ROUTE)?.strip_prefix('/')
}
pub(super) fn handles(method: &str, path: &str) -> bool {
    let path = path.trim_end_matches('/');
    (method == "POST" && path == ROUTE)
        || (method == "GET" && get_id(path).is_some_and(|id| !id.contains('/')))
}

#[derive(Clone, Copy)]
enum Format {
    Png,
    Jpeg,
}
impl Format {
    fn extension(self) -> &'static str {
        match self {
            Self::Png => "png",
            Self::Jpeg => "jpg",
        }
    }
    fn mime(self) -> &'static str {
        match self {
            Self::Png => "image/png",
            Self::Jpeg => "image/jpeg",
        }
    }
}
fn image_format(source: &[u8]) -> Option<Format> {
    if source.starts_with(b"\xff\xd8\xff") {
        return single_jpeg(source).then_some(Format::Jpeg);
    }
    if !source.starts_with(b"\x89PNG\r\n\x1a\n") {
        return None;
    }
    let mut at = 8;
    while let Some(header) = source.get(at..at + 8) {
        let next = at
            .checked_add(12)?
            .checked_add(u32::from_be_bytes(header[..4].try_into().ok()?) as usize)?;
        if next > source.len() {
            return None;
        }
        match &header[4..] {
            b"acTL" | b"fcTL" | b"fdAT" => return None,
            b"IEND" => return (next == at + 12 && next == source.len()).then_some(Format::Png),
            _ => at = next,
        }
    }
    None
}

// The actual raster decoder follows independently. This walk only prevents
// treating its first successful frame as evidence for a concatenated/MPO file.
fn single_jpeg(source: &[u8]) -> bool {
    let (mut at, mut saw_scan, mut in_scan) = (2, false, false);
    while at < source.len() {
        if in_scan {
            let Some(marker) = source[at..].iter().position(|&byte| byte == 0xff) else {
                return false;
            };
            at += marker;
        } else if source[at] != 0xff {
            return false;
        }
        while source.get(at) == Some(&0xff) {
            at += 1;
        }
        let Some(&marker) = source.get(at) else {
            return false;
        };
        at += 1;
        if in_scan && matches!(marker, 0x00 | 0xd0..=0xd7) {
            continue;
        }
        if marker == 0xd9 {
            return saw_scan && at == source.len();
        }
        if matches!(marker, 0x00 | 0x01 | 0xd0..=0xd8) {
            return false;
        }
        let Some(header) = source.get(at..at + 2) else {
            return false;
        };
        let length = u16::from_be_bytes([header[0], header[1]]) as usize;
        if length < 2 || at + length > source.len() {
            return false;
        }
        if marker == 0xe2 && source[at + 2..at + length].starts_with(b"MPF\0") {
            return false;
        }
        in_scan = marker == 0xda;
        saw_scan |= in_scan;
        at += length;
    }
    false
}

fn private_reply(value: Value) -> Response {
    let mut reply = Response::json(200, value);
    reply
        .headers
        .push(("cache-control".into(), "private, no-store".into()));
    reply
}
fn directory(library: &Library) -> PathBuf {
    library.project.state().join(STORAGE)
}
fn failure() -> Problem {
    error(503, "本地原图保留区暂不可用；未改写原件。")
}
fn missing() -> Problem {
    error(404, "未找到已保留的原图。")
}
fn mismatch() -> Problem {
    error(409, "本地原图保留区存在不一致的数据；未覆盖原件。")
}
fn retained_path(directory: &Path, id: &str) -> PathBuf {
    directory.join(format!("{id}.raster"))
}
fn reserve(directory: &Path, length: u64) -> Result<()> {
    let mut count = 0;
    let mut total = length;
    for entry in std::fs::read_dir(directory).map_err(|_| failure())? {
        let metadata = entry
            .map_err(|_| failure())?
            .path()
            .symlink_metadata()
            .map_err(|_| failure())?;
        if !metadata.is_file() || files::linked(&metadata) {
            return Err(failure());
        }
        count += 1;
        total = total.saturating_add(metadata.len());
        if count >= MAX_FILES || total > MAX_TOTAL_BYTES {
            return Err(error(
                409,
                "本地原图保留区已达上限；没有删除或覆盖已有原件。",
            ));
        }
    }
    Ok(())
}
fn retain(library: &Library, id: &str, bytes: &[u8]) -> Result<()> {
    let directory = directory(library);
    files::descend(library.project.root(), &directory, true).map_err(|_| failure())?;
    let path = retained_path(&directory, id);
    match files::read(&path, MAX_IMAGE_BYTES) {
        Ok(old) if old == bytes => return Ok(()),
        Ok(_) => return Err(mismatch()),
        Err(io) if io.kind() == ErrorKind::NotFound => {}
        Err(_) => return Err(mismatch()),
    }
    reserve(&directory, bytes.len() as u64)?;
    match files::atomic(&path, bytes, false) {
        Ok(()) => Ok(()),
        Err(io) if io.kind() == ErrorKind::AlreadyExists => {
            if files::read(&path, MAX_IMAGE_BYTES).ok().as_deref() == Some(bytes) {
                Ok(())
            } else {
                Err(mismatch())
            }
        }
        Err(_) => Err(failure()),
    }
}
fn download(library: &Library, id: &str) -> Result<Response> {
    let directory = directory(library);
    let read_error = |io: std::io::Error| {
        if io.kind() == ErrorKind::NotFound {
            missing()
        } else {
            failure()
        }
    };
    files::descend(library.project.root(), &directory, false).map_err(read_error)?;
    let body = files::read(&retained_path(&directory, id), MAX_IMAGE_BYTES).map_err(read_error)?;
    if super::hash(&body) != id {
        return Err(mismatch());
    }
    let format = image_format(&body).ok_or_else(mismatch)?;
    Ok(Response {
        status: 200,
        content_type: format.mime(),
        headers: vec![
            ("cache-control".into(), "private, no-store".into()),
            ("x-content-type-options".into(), "nosniff".into()),
            (
                "content-disposition".into(),
                format!("attachment; filename=\"original.{}\"", format.extension()),
            ),
        ],
        body,
    })
}

pub(super) fn respond(
    library: &Library,
    method: &str,
    path: &str,
    mut form: Form,
) -> Result<Response> {
    if method == "GET" {
        let id = get_id(path)
            .filter(|id| identifier(id))
            .ok_or_else(missing)?;
        if !form.files.is_empty()
            || !(form.data.is_null() || form.data.as_object().is_some_and(|d| d.is_empty()))
        {
            return Err(invalid());
        }
        return download(library, id);
    }
    let fields = form.data.as_object().ok_or_else(invalid)?;
    if fields
        .keys()
        .any(|key| !matches!(key.as_str(), "retain_original" | "expected_source_sha256"))
        || form.files.len() != 1
        || form.files[0].0 != "file"
    {
        return Err(error(
            422,
            "原图核对只接受一张图片，不接受识字、模型或重绘选项。",
        ));
    }
    let requested = match fields.get("retain_original") {
        None => false,
        Some(v) if v == false || v == "false" => false,
        Some(v) if v == true || v == "true" => true,
        _ => return Err(invalid()),
    };
    let expected = fields
        .get("expected_source_sha256")
        .map(|value| {
            value
                .as_str()
                .filter(|id| identifier(id))
                .ok_or_else(invalid)
        })
        .transpose()?;
    if requested != expected.is_some() {
        return Err(error(422, "保留前请先核对同一张原图并提供摘要。"));
    }
    let (_, _, bytes) = form.files.pop().unwrap();
    if bytes.len() as u64 > MAX_IMAGE_BYTES.min(u64::from(library.policy.image_upload_bytes)) {
        return Err(error(413, "原图超过本地核对上限。"));
    }
    let hash = super::hash(&bytes);
    if expected.is_some_and(|expected| hash != expected) {
        return Err(error(409, "所选原图已经变化；请重新核对，未保留文件。"));
    }
    let _permit = DECODE
        .try_lock()
        .map_err(|_| error(429, "有一张原图正在本机核对，请稍后再试。"))?;
    let format = image_format(&bytes)
        .ok_or_else(|| error(422, "本地核对仅支持静态 PNG 和单幅 JPEG；未保留文件。"))?;
    let (width, height) = upload::inspect_dimensions(&bytes, &library.policy, MAX_PIXELS)
        .map_err(|_| error(422, "图片无法安全解码或尺寸超限；未保留文件。"))?;
    if requested {
        retain(library, &hash, &bytes)?;
    }
    Ok(private_reply(json!({
        "status":"review_required","purpose":"ocr_source_preflight",
        "recognized":false,"model_requests":0,
        "format":format.extension(),"width":width,"height":height,
        "source_sha256":hash,"source_bytes":bytes.len(),"original_retained":requested,
        "source_url":requested.then(|| format!("{ROUTE}/{hash}")),
        "warnings":["本地只核验和显示原图，不识别正文/公式、不判断图片归属、不裁切重绘；请对照原件人工核对。"]
    })))
}
