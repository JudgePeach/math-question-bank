//! Cross-process exclusion shared with mathbank.backup.acquire_runtime_lock.
pub mod migration;
pub mod native_library;
pub mod readonly;
pub mod schema;
pub mod writer;

use mathbank_core::{paths::Project, Error};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
};

#[derive(Debug)]
pub struct RuntimeLock(File);

impl RuntimeLock {
    pub fn acquire(project: &Project) -> Result<Self, Error> {
        let state = project.state();
        match fs::create_dir(&state) {
            Err(e) if e.kind() != io::ErrorKind::AlreadyExists => return Err(e.into()),
            _ => (),
        }
        let meta = state.symlink_metadata()?;
        if !meta.is_dir() || platform::linked(&meta) {
            return Err(Error::InvalidPath);
        }
        let mut options = OpenOptions::new();
        options.read(true).write(true).create(true).truncate(false);
        platform::configure(&mut options);
        let mut file = options.open(project.runtime_lock())?;
        let meta = file.metadata()?;
        if !meta.is_file() || platform::linked(&meta) {
            return Err(Error::InvalidPath);
        }
        platform::acquire(&file)?;
        if file.metadata()?.len() == 0 {
            file.write_all(&[0])?;
            file.sync_all()?;
        }
        Ok(Self(file))
    }
}

impl Drop for RuntimeLock {
    fn drop(&mut self) {
        platform::release(&self.0);
    }
}

#[cfg(unix)]
mod platform {
    use super::*;
    use std::os::unix::fs::OpenOptionsExt;

    pub fn configure(options: &mut OpenOptions) {
        options
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }

    pub fn linked(meta: &fs::Metadata) -> bool {
        meta.is_symlink()
    }

    pub fn acquire(file: &File) -> Result<(), Error> {
        file.try_lock().map_err(|error| match error {
            fs::TryLockError::WouldBlock => Error::Busy,
            fs::TryLockError::Error(e) => e.into(),
        })
    }

    pub fn release(file: &File) {
        let _ = file.unlock();
    }
}

#[cfg(windows)]
mod platform {
    use super::*;
    use std::os::windows::{
        fs::{MetadataExt, OpenOptionsExt},
        io::AsRawHandle,
    };
    use windows_sys::Win32::{
        Foundation::ERROR_LOCK_VIOLATION,
        Storage::FileSystem::{
            LockFileEx, UnlockFileEx, FILE_ATTRIBUTE_REPARSE_POINT, FILE_FLAG_OPEN_REPARSE_POINT,
            FILE_SHARE_READ, FILE_SHARE_WRITE, LOCKFILE_EXCLUSIVE_LOCK, LOCKFILE_FAIL_IMMEDIATELY,
        },
        System::IO::OVERLAPPED,
    };

    pub fn configure(options: &mut OpenOptions) {
        options
            .share_mode(FILE_SHARE_READ | FILE_SHARE_WRITE)
            .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT);
    }

    pub fn linked(meta: &fs::Metadata) -> bool {
        meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
    }

    pub fn acquire(file: &File) -> Result<(), Error> {
        // SAFETY: synchronous File handle lives through the call; zero offset
        // and a length of one match Python's msvcrt.locking(..., LK_NBLCK, 1).
        let result = unsafe {
            LockFileEx(
                file.as_raw_handle(),
                LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                0,
                1,
                0,
                &mut OVERLAPPED::default(),
            )
        };
        if result != 0 {
            return Ok(());
        }
        let error = io::Error::last_os_error();
        if error.raw_os_error() == Some(ERROR_LOCK_VIOLATION as i32) {
            Err(Error::Busy)
        } else {
            Err(error.into())
        }
    }

    pub fn release(file: &File) {
        // SAFETY: same synchronous handle and range as in acquire.
        unsafe {
            UnlockFileEx(file.as_raw_handle(), 0, 1, 0, &mut OVERLAPPED::default());
        }
    }
}

#[test]
fn contention_is_nonblocking_and_preserves_existing_data() {
    let dir = tempfile::tempdir().unwrap();
    let project = Project::open(dir.path()).unwrap();
    fs::create_dir(project.state()).unwrap();
    fs::write(project.runtime_lock(), b"existing").unwrap();
    let first = RuntimeLock::acquire(&project).unwrap();
    assert_eq!(RuntimeLock::acquire(&project).unwrap_err(), Error::Busy);
    drop(first);
    drop(RuntimeLock::acquire(&project).unwrap());
    assert_eq!(fs::read(project.runtime_lock()).unwrap(), b"existing");
}
