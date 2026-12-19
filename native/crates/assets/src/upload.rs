//! Decode the first raster frame, orient it once, and publish only re-encoded bytes.
use super::Assets;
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
    decode(raw, policy, policy.normalized_image_bytes as usize).map(|_| ())
}
fn decode(
    raw: &[u8],
    policy: &Policy,
    limit: usize,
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
        return Err(Failure::Invalid);
    }
    let mut decoder = input.into_decoder().map_err(|_| Failure::Invalid)?;
    let (w, h) = decoder.dimensions();
    if w == 0 || h == 0 || u64::from(w) * u64::from(h) > policy.image_pixels.into() {
        return Err(Failure::Dimensions);
    }
    let orientation = decoder.orientation().map_err(|_| Failure::Invalid)?;
    let mut image = DynamicImage::from_decoder(decoder).map_err(|_| Failure::Invalid)?;
    image.apply_orientation(orientation);
    Ok((image, format))
}
pub fn normalize(raw: &[u8], policy: &Policy) -> Result<Raster, Failure> {
    let (image, format) = decode(raw, policy, policy.image_upload_bytes as usize)?;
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
        return Err(Failure::Dimensions);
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
        let filename = format!("{}.{}", uuid::Uuid::new_v4().simple(), raster.extension);
        let url = format!(
            "/static/uploads/{}{filename}",
            if temporary { "tmp/" } else { "" }
        );
        let mut temp = tempfile::NamedTempFile::new_in(&directory)?;
        temp.write_all(&raster.bytes)?;
        temp.as_file().sync_all()?;
        staged.push((name.to_owned(), url, directory.join(filename), temp));
    }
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
    files::sync_directory(&directory)?;
    Ok(result)
}
