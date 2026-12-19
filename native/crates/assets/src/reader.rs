//! Agent access never restores retained uploads or refreshes a cache lease.
use super::Assets;
use image::{ImageFormat, ImageReader};
use serde_json::{json, Value};
use std::fs::{File, Metadata, OpenOptions};
use std::io::{self, BufReader};
use std::path::PathBuf;
pub(crate) mod external;

fn linked(meta: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        meta.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    meta.is_symlink()
}

pub fn component(s: &str) -> bool {
    let stem = s.split('.').next().unwrap_or("").to_ascii_uppercase();
    s.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
        && s.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c))
        && !s.ends_with('.')
        && !matches!(stem.as_str(), "CON" | "AUX" | "PRN" | "NUL")
        && !(stem.len() == 4
            && (stem.starts_with("LPT") || stem.starts_with("COM"))
            && stem.as_bytes()[3].is_ascii_digit())
}

pub fn resolve(assets: &Assets, reference: &str) -> Option<(PathBuf, String, ImageFormat)> {
    let path = reference.trim().replace('\\', "/");
    let path = path.trim_start_matches('/');
    let name = if path.contains('/') {
        path.strip_prefix("static/uploads/")?
    } else {
        path
    };
    if !name.split('/').all(component) {
        return None;
    }
    let format = match name.rsplit_once('.')?.1.to_ascii_lowercase().as_str() {
        "png" => ImageFormat::Png,
        "jpg" | "jpeg" => ImageFormat::Jpeg,
        "webp" => ImageFormat::WebP,
        "gif" => ImageFormat::Gif,
        _ => return None,
    };
    let mut current = assets.static_dir.clone();
    for part in std::iter::once("")
        .chain(std::iter::once("uploads"))
        .chain(name.split('/'))
    {
        if !part.is_empty() {
            current.push(part);
        }
        match current.symlink_metadata() {
            Ok(meta) if linked(&meta) => return None,
            Ok(meta) if current == assets.uploads.join(name) && !meta.is_file() => return None,
            Ok(meta) if current != assets.uploads.join(name) && !meta.is_dir() => return None,
            Err(e) if e.kind() != io::ErrorKind::NotFound => return None,
            _ => (),
        }
    }
    Some((current, format!("/static/uploads/{name}"), format))
}

pub(crate) fn open_file(path: PathBuf) -> io::Result<File> {
    let mut options = OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(0x00200000); // FILE_FLAG_OPEN_REPARSE_POINT
    }
    let file = options.open(path)?;
    let meta = file.metadata()?;
    if !meta.is_file() || linked(&meta) {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(file)
}

/// Validate and sign the very same opened file, without following a final link.
pub fn signature(assets: &Assets, reference: &str, max_pixels: u64) -> Option<(String, String)> {
    use image::ImageDecoder;
    let (path, url, format) = resolve(assets, reference)?;
    let file = match open_file(path) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => {
            super::lifecycle::export_file(assets, &url).ok()?
        }
        Err(_) => return None,
    };
    let reader = ImageReader::new(BufReader::new(file))
        .with_guessed_format()
        .ok()?;
    if reader.format() != Some(format) {
        return None;
    }
    let mut decoder = reader.into_decoder().ok()?;
    let (width, height) = decoder.dimensions();
    if u64::from(width) * u64::from(height) > max_pixels {
        return None;
    }
    let orientation = decoder.orientation().ok()?;
    let mut image = image::DynamicImage::from_decoder(decoder).ok()?;
    image.apply_orientation(orientation);
    let rgba = image.into_rgba8();
    Some((
        url,
        super::pixel_signature(rgba.width(), rgba.height(), rgba.as_raw())?,
    ))
}

pub fn describe(assets: &Assets, reference: &str, roles: &Value) -> Value {
    let mut result = json!({"url":null,"roles":roles,"exists":false,"status":"invalid_reference",
        "width":null,"height":null,"media_type":null,"size_bytes":null});
    let Some((path, url, format)) = resolve(assets, reference) else {
        return result;
    };
    result["url"] = url.into();
    let file = match open_file(path.clone()) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => match external::read(assets, &path) {
            Ok(Some(file)) => file,
            Ok(None) => {
                result["status"] = "missing".into();
                return result;
            }
            Err(()) => {
                result["status"] = "external_unavailable".into();
                return result;
            }
        },
        Err(_) => {
            result["status"] = "unreadable".into();
            return result;
        }
    };
    result["exists"] = true.into();
    result["size_bytes"] = file.metadata().ok().map(|m| m.len()).into();
    result["media_type"] = format.to_mime_type().into();
    result["status"] = "invalid_image".into();
    if let Ok(reader) = ImageReader::new(BufReader::new(file)).with_guessed_format() {
        let actual = reader.format();
        if let (Some(actual), Ok((width, height))) = (actual, reader.into_dimensions()) {
            if u64::from(width) * u64::from(height) <= 178_956_970 {
                result["width"] = width.into();
                result["height"] = height.into();
                result["media_type"] = actual.to_mime_type().into();
                result["status"] = "available".into();
            }
        }
    }
    result
}

#[test]
fn rejects_unsafe_references_and_never_hydrates() {
    use std::fs;
    let temp = tempfile::tempdir().unwrap();
    let root = crate::Project::open(temp.path()).unwrap();
    let assets = Assets::from(&root);
    for name in [
        "../x.png",
        "/static/uploads/../x.jpg",
        "https://test/x.png",
        "a.svg",
        "C:\\file.png",
        "NUL.png",
    ] {
        assert!(resolve(&assets, name).is_none());
    }
    assert_eq!(
        describe(&assets, "gone.png", &json!([]))["status"],
        "missing"
    );
    assert!(!assets.uploads.exists());
    fs::create_dir_all(&assets.uploads).unwrap();
    let photo = assets.uploads.join("image.png");
    image::RgbImage::new(37, 19).save(&photo).unwrap();
    let meta = describe(&assets, "static/uploads/image.png", &json!(["review"]));
    assert_eq!(meta["width"], 37);
    assert_eq!(meta["height"], 19);
    assert_eq!(meta["status"], "available");
    fs::write(photo, b"invalid").unwrap();
    assert_eq!(
        describe(&assets, "image.png", &json!([]))["status"],
        "invalid_image"
    );
}
