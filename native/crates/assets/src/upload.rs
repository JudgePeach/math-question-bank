//! Decode the first raster frame, orient it once, and publish only re-encoded bytes.
use super::Assets;
mod casefold;
pub use casefold::fold as legacy_casefold;
use image::{codecs::jpeg::JpegEncoder, DynamicImage, ImageDecoder, ImageFormat, ImageReader};
use mathbank_core::{config::Policy, files};
use std::{
    collections::HashSet,
    io::{self, Cursor, Write},
    path::PathBuf,
};

#[derive(Debug, thiserror::Error)]
pub enum Failure {
    #[error("图片文件超过大小上限")]
    TooLarge,
    #[error("图片内容为空或格式无效，仅支持 PNG、JPEG、GIF、WebP")]
    Invalid,
    #[error("图片尺寸或安全转码后的体积超过上限")]
    Dimensions,
    #[error("图片安全转码后的体积超过上限")]
    OutputSize,
    #[error("仅支持 PNG、JPEG、GIF 或 WebP 图片")]
    Unsupported,
    #[error("图片数量无效或存在重名配图")]
    Names,
    #[error("图片写入失败，请检查磁盘空间")]
    Storage(#[from] io::Error),
}
pub struct Raster {
    pub bytes: Vec<u8>,
    pub extension: &'static str,
    pub width: u32,
    pub height: u32,
}
/// Share archives retain the exact raster bytes after a full bounded decode.
pub fn validate_raster(raw: &[u8], policy: &Policy) -> Result<(), Failure> {
    decode(
        raw,
        policy.normalized_image_bytes as usize,
        u64::from(policy.image_pixels),
    )
    .map(|_| ())
}
/// Fully decode and orient an image for source inspection without re-encoding or publishing it.
pub fn inspect_dimensions(
    raw: &[u8],
    policy: &Policy,
    max_pixels: u64,
) -> Result<(u32, u32), Failure> {
    let (image, _) = decode(
        raw,
        policy.image_upload_bytes as usize,
        max_pixels.min(u64::from(policy.image_pixels)),
    )?;
    Ok((image.width(), image.height()))
}
fn decode(
    raw: &[u8],
    limit: usize,
    max_pixels: u64,
) -> Result<(DynamicImage, ImageFormat), Failure> {
    if raw.len() > limit {
        return Err(Failure::TooLarge);
    }
    let input = ImageReader::new(Cursor::new(raw))
        .with_guessed_format()
        .map_err(|_| Failure::Invalid)?;
    let format = input.format().ok_or(Failure::Invalid)?;
    if !matches!(
        format,
        ImageFormat::Png | ImageFormat::Jpeg | ImageFormat::Gif | ImageFormat::WebP
    ) {
        return Err(Failure::Unsupported);
    }
    let mut decoder = input.into_decoder().map_err(|_| Failure::Invalid)?;
    let (w, h) = decoder.dimensions();
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > max_pixels {
        return Err(Failure::Dimensions);
    }
    let orientation = decoder.orientation().map_err(|_| Failure::Invalid)?;
    let mut image = DynamicImage::from_decoder(decoder).map_err(|_| Failure::Invalid)?;
    image.apply_orientation(orientation);
    Ok((image, format))
}
pub fn normalize(raw: &[u8], policy: &Policy) -> Result<Raster, Failure> {
    let (image, format) = decode(
        raw,
        policy.image_upload_bytes as usize,
        u64::from(policy.image_pixels),
    )?;
    let (width, height) = (image.width(), image.height());
    let mut output = Cursor::new(Vec::new());
    let extension = if format == ImageFormat::Jpeg && !image.color().has_alpha() {
        JpegEncoder::new_with_quality(&mut output, 95)
            .encode_image(&image.to_rgb8())
            .map_err(|_| Failure::Invalid)?;
        "jpg"
    } else {
        let image = if image.color().has_alpha() {
            DynamicImage::ImageRgba8(image.into_rgba8())
        } else {
            DynamicImage::ImageRgb8(image.into_rgb8())
        };
        image
            .write_to(&mut output, ImageFormat::Png)
            .map_err(|_| Failure::Invalid)?;
        "png"
    };
    let bytes = output.into_inner();
    if bytes.len() > policy.normalized_image_bytes as usize {
        return Err(Failure::OutputSize);
    }
    Ok(Raster {
        bytes,
        extension,
        width,
        height,
    })
}

/// Staged files are private until the entire batch has passed validation.
pub fn save(
    assets: &Assets,
    policy: &Policy,
    files: &[(String, Vec<u8>)],
    temporary: bool,
) -> Result<Vec<(String, String)>, Failure> {
    if !(1..=20).contains(&files.len()) {
        return Err(Failure::Names);
    }
    let directory = if temporary {
        assets.uploads.join("tmp")
    } else {
        assets.uploads.clone()
    };
    files::descend(
        assets.static_dir.parent().ok_or(Failure::Invalid)?,
        &directory,
        true,
    )?;
    let mut names = HashSet::new();
    let mut total = 0;
    let mut staged = vec![];
    for (name, data) in files {
        total += data.len();
        if total > 50 << 20 {
            return Err(Failure::TooLarge);
        }
        let name = name
            .rsplit(['/', '\\'])
            .next()
            .filter(|s| !s.is_empty())
            .unwrap_or("image");
        if name.chars().any(char::is_control) || !names.insert(name.to_lowercase()) {
            return Err(Failure::Names);
        }
        let raster = normalize(data, policy)?;
        staged.push(stage(&directory, name, temporary, raster)?);
    }
    publish(&directory, staged)
}

type Staged = (String, String, PathBuf, tempfile::NamedTempFile);
fn stage(
    directory: &std::path::Path,
    name: &str,
    temporary: bool,
    raster: Raster,
) -> Result<Staged, Failure> {
    let filename = format!("{}.{}", uuid::Uuid::new_v4().simple(), raster.extension);
    let url = format!(
        "/static/uploads/{}{filename}",
        if temporary { "tmp/" } else { "" }
    );
    let mut temp = tempfile::NamedTempFile::new_in(directory)?;
    temp.write_all(&raster.bytes)?;
    temp.as_file().sync_all()?;
    Ok((name.to_owned(), url, directory.join(filename), temp))
}
fn publish(
    directory: &std::path::Path,
    staged: Vec<Staged>,
) -> Result<Vec<(String, String)>, Failure> {
    let mut published = Vec::<PathBuf>::new();
    let mut result = vec![];
    for (name, url, destination, temp) in staged {
        if let Err(e) = temp.persist_noclobber(&destination) {
            for p in published {
                let _ = std::fs::remove_file(p);
            }
            return Err(e.error.into());
        }
        published.push(destination);
        result.push((name, url));
    }
    files::sync_directory(directory)?;
    Ok(result)
}

/// The original public upload API reports validation in source input order.
/// Keep this separate from generic asset staging used by other tools.
#[derive(Debug)]
pub enum LegacyFailure {
    Count,
    Duplicate(String),
    Total,
    PerFile(String),
    Invalid(String, &'static str),
    Storage,
}
pub fn save_legacy(
    assets: &Assets,
    policy: &Policy,
    files: &[(String, Vec<u8>)],
    batch: bool,
) -> Result<Vec<(String, String)>, LegacyFailure> {
    if !(1..=20).contains(&files.len()) || (!batch && files.len() != 1) {
        return Err(LegacyFailure::Count);
    }
    let directory = &assets.uploads;
    files::descend(
        assets.static_dir.parent().ok_or(LegacyFailure::Storage)?,
        directory,
        true,
    )
    .map_err(|_| LegacyFailure::Storage)?;
    let mut seen = HashSet::new();
    let mut total = 0usize;
    let mut staged = vec![];
    for (given, bytes) in files {
        let normalized = if batch {
            given
                .trim()
                .trim_end_matches(['/', '\\'])
                .rsplit(['/', '\\'])
                .next()
                .unwrap_or_default()
        } else {
            given.as_str()
        };
        let name = if normalized.is_empty() && batch {
            "image"
        } else {
            normalized
        };
        // A filename is a report label only, never a host path or stored name.
        if name.chars().any(char::is_control) {
            return Err(LegacyFailure::Invalid(name.into(), "文件名包含无效字符。"));
        }
        if batch && !seen.insert(legacy_casefold(name)) {
            return Err(LegacyFailure::Duplicate(name.into()));
        }
        if bytes.len() > policy.image_upload_bytes as usize {
            return Err(LegacyFailure::PerFile(name.into()));
        }
        total = total.saturating_add(bytes.len());
        if batch && total > 50 << 20 {
            return Err(LegacyFailure::Total);
        }
        let raster = normalize(bytes, policy).map_err(|e| {
            let detail = match e {
                _ if bytes.is_empty() => "图片内容为空。",
                Failure::Dimensions => "图片像素尺寸超过安全上限。",
                Failure::OutputSize => "图片安全转码后的体积超过上限。",
                Failure::Unsupported => "仅支持 PNG、JPEG、GIF 或 WebP 图片。",
                _ => "文件内容不是有效且安全的栅格图片。",
            };
            LegacyFailure::Invalid(name.into(), detail)
        })?;
        staged.push(stage(directory, name, false, raster).map_err(|_| LegacyFailure::Storage)?)
    }
    publish(directory, staged).map_err(|_| LegacyFailure::Storage)
}
