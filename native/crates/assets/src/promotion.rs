//! A failed request may retire only a copy it created itself.
use super::{reader, Assets};
use sha2::{Digest, Sha256};
use std::{fs, io, path::PathBuf};
#[derive(Default)]
pub struct Promotions {
    created: Vec<(PathBuf, Vec<u8>)>,
}
fn checksum(path: PathBuf) -> io::Result<Vec<u8>> {
    let mut hash = Sha256::new();
    io::copy(&mut reader::open_file(path)?, &mut hash)?;
    Ok(hash.finalize().to_vec())
}
impl Promotions {
    pub fn promote(&mut self, assets: &Assets, reference: &str) -> io::Result<String> {
        let (path, url, _) =
            reader::resolve(assets, reference).ok_or(io::ErrorKind::InvalidInput)?;
        let Some(name) = url.strip_prefix("/static/uploads/tmp/") else {
            return Ok(url);
        };
        if name.contains('/') {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        let (destination, canonical, _) =
            reader::resolve(assets, name).ok_or(io::ErrorKind::InvalidInput)?;
        let mut source = reader::open_file(path)?;
        let mut temp = tempfile::NamedTempFile::new_in(&assets.uploads)?;
        io::copy(&mut source, temp.as_file_mut())?;
        temp.as_file().sync_all()?;
        let expected = checksum(temp.path().to_owned())?;
        match temp.persist_noclobber(&destination) {
            Ok(_) => self.created.push((destination, expected)),
            Err(e)
                if e.error.kind() == io::ErrorKind::AlreadyExists
                    && checksum(destination.clone())? == expected => {}
            Err(e) => return Err(e.error),
        }
        Ok(canonical)
    }
    pub fn commit(&mut self) {
        self.created.clear()
    }
}
impl Drop for Promotions {
    fn drop(&mut self) {
        for (path, digest) in self.created.drain(..) {
            if checksum(path.clone()).is_ok_and(|v| v == digest) {
                let _ = fs::remove_file(path);
            }
        }
    }
}
