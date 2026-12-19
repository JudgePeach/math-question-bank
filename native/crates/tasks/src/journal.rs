//! Durable, non-replayable dispatch receipts. The lab writer holds the
//! project instance lock. Never hold this mutex while a provider is running.
use mathbank_core::files;
use serde_json::{json, Value};
use std::{
    collections::{HashMap, VecDeque},
    io,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
};
use uuid::Uuid;

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error("任务记录不可用")]
    Storage,
    #[error("同一任务编号与原请求不符")]
    Conflict,
    #[error("此请求已发送，不会自动重试；请查询原任务")]
    Already,
    #[error("任务并发已满，请稍后重试")]
    Busy,
    #[error("未找到任务")]
    Missing,
    #[error("任务已在发送前取消")]
    Cancelled,
}
struct Active {
    group: &'static str,
    stop: Arc<AtomicBool>,
}
pub struct Journal {
    dir: PathBuf,
    live: Mutex<HashMap<Uuid, Active>>,
    pre: Mutex<VecDeque<(Uuid, std::time::Instant)>>,
}
pub struct Ticket {
    pub id: Uuid,
    pub cancelled: Arc<AtomicBool>,
    journal: Arc<Journal>,
    on_drop: Outcome,
}
impl Journal {
    pub fn open(root: &Path, dir: PathBuf) -> Result<Arc<Self>, Error> {
        files::descend(root, &dir, true).map_err(|_| Error::Storage)?;
        Ok(Arc::new(Self {
            dir,
            live: Default::default(),
            pre: Default::default(),
        }))
    }
    fn path(&self, id: Uuid) -> PathBuf {
        self.dir.join(format!("{id}.json"))
    }
    fn load(&self, id: Uuid) -> Result<Value, Error> {
        let raw = files::read(&self.path(id), 4096).map_err(|e| {
            if e.kind() == io::ErrorKind::NotFound {
                Error::Missing
            } else {
                Error::Storage
            }
        })?;
        let rec: Value = serde_json::from_slice(&raw).map_err(|_| Error::Storage)?;
        if rec["task_id"] != id.to_string()
            || !rec["fingerprint"].is_string()
            || !rec["status"].is_string()
        {
            return Err(Error::Storage);
        }
        Ok(rec)
    }
    fn store(&self, id: Uuid, rec: &Value, replace: bool) -> Result<(), Error> {
        files::atomic(&self.path(id), rec.to_string().as_bytes(), replace)
            .map_err(|_| Error::Storage)
    }
    pub fn begin(
        self: &Arc<Self>,
        id: Uuid,
        signature: &str,
        group: &'static str,
        cap: usize,
    ) -> Result<Ticket, Error> {
        let mut live = self.live.lock().map_err(|_| Error::Storage)?;
        match self.load(id) {
            Ok(r) => {
                return Err(if r["fingerprint"] != signature {
                    Error::Conflict
                } else {
                    Error::Already
                })
            }
            Err(Error::Missing) => (),
            Err(e) => return Err(e),
        }
        let mut pre = self.pre.lock().map_err(|_| Error::Storage)?;
        pre.retain(|(_, t)| t.elapsed().as_secs() < 60);
        if pre.iter().any(|(k, _)| *k == id) {
            let rec = json!({"task_id":id.to_string(),"fingerprint":signature,"group":group,"status":"cancelled","sent":false});
            self.store(id, &rec, false)?;
            pre.retain(|(k, _)| *k != id);
            return Err(Error::Cancelled);
        }
        drop(pre);
        // Single-question and document page OCR share the same physical
        // image-provider lane, rather than each taking the entire pool.
        fn lane(group: &str) -> &str {
            if matches!(group, "pdf_review" | "ocr") {
                "ocr"
            } else {
                group
            }
        }
        if live
            .values()
            .filter(|v| lane(v.group) == lane(group))
            .count()
            >= cap
        {
            return Err(Error::Busy);
        }
        let rec = json!({"task_id":id.to_string(),"fingerprint":signature,"group":group,"status":"running"});
        self.store(id, &rec, false)?;
        let stop = Arc::new(AtomicBool::new(false));
        live.insert(
            id,
            Active {
                group,
                stop: stop.clone(),
            },
        );
        Ok(Ticket {
            id,
            cancelled: stop,
            journal: self.clone(),
            on_drop: Outcome::Unknown,
        })
    }
    pub fn inspect(&self, id: Uuid, cancel: bool) -> Result<Value, Error> {
        let live = self.live.lock().map_err(|_| Error::Storage)?;
        let mut r = match self.load(id) {
            Ok(r) => r,
            Err(Error::Missing) => {
                let mut pre = self.pre.lock().map_err(|_| Error::Storage)?;
                pre.retain(|(_, t)| t.elapsed().as_secs() < 60);
                if cancel {
                    pre.retain(|(k, _)| *k != id);
                    if pre.len() >= 64 {
                        pre.pop_front();
                    }
                    pre.push_back((id, std::time::Instant::now()));
                }
                return if pre.iter().any(|(k, _)| *k == id) {
                    Ok(json!({"task_id":id.to_string(),"status":"cancelled","sent":false}))
                } else {
                    Err(Error::Missing)
                };
            }
            Err(e) => return Err(e),
        };
        if r["status"] == "running" {
            if let Some(a) = live.get(&id) {
                if cancel {
                    a.stop.store(true, Ordering::Release)
                }
                if a.stop.load(Ordering::Acquire) {
                    r["status"] = "cancelling".into()
                }
            } else {
                r["status"] = "unknown".into();
                self.store(id, &r, true)?;
            }
        }
        r.as_object_mut()
            .ok_or(Error::Storage)?
            .remove("fingerprint");
        Ok(r)
    }
}
#[derive(Copy, Clone)]
pub enum Outcome {
    Succeeded,
    Rejected,
    Cancelled,
    Unknown,
}
impl Ticket {
    /// Validation/materialization failures after a known response are not an ambiguous transport failure.
    pub fn response_received(&mut self) {
        self.on_drop = Outcome::Rejected;
    }
    pub fn finish(mut self, out: Outcome) -> Result<(), Error> {
        self.record(out)
    }
    fn record(&mut self, out: Outcome) -> Result<(), Error> {
        let mut live = self.journal.live.lock().map_err(|_| Error::Storage)?;
        if live.remove(&self.id).is_none() {
            return Ok(());
        }
        let mut r = self.journal.load(self.id)?;
        r["status"] = match out {
            Outcome::Succeeded => "succeeded",
            Outcome::Rejected => "failed",
            Outcome::Cancelled => "cancelled",
            Outcome::Unknown => "unknown",
        }
        .into();
        self.journal.store(self.id, &r, true)
    }
}
impl Drop for Ticket {
    fn drop(&mut self) {
        let _ = self.record(self.on_drop);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn concurrent_ids_cancellation_and_recovery() {
        let temp = tempfile::tempdir().unwrap();
        let dir = temp.path().join("receipts");
        let j = Journal::open(temp.path(), dir.clone()).unwrap();
        let a = Uuid::new_v4();
        let b = Uuid::new_v4();
        let first = j.begin(a, "abc", "ocr", 1).unwrap();
        assert!(matches!(j.begin(a, "abc", "ocr", 1), Err(Error::Already)));
        assert!(matches!(j.begin(a, "xyz", "ocr", 1), Err(Error::Conflict)));
        assert!(matches!(j.begin(b, "abc", "ocr", 1), Err(Error::Busy)));
        assert!(matches!(
            j.begin(b, "abc", "pdf_review", 1),
            Err(Error::Busy)
        ));
        let other = j.begin(b, "abc", "solve", 1).unwrap();
        assert_eq!(j.inspect(a, true).unwrap()["status"], "cancelling");
        assert!(first.cancelled.load(Ordering::Acquire));
        assert!(!other.cancelled.load(Ordering::Acquire));
        first.finish(Outcome::Cancelled).unwrap();
        drop(other);
        assert_eq!(j.inspect(b, false).unwrap()["status"], "unknown");
        let id = Uuid::new_v4();
        let abandoned = j.begin(id, "xyz", "ocr", 1).unwrap();
        std::mem::forget(abandoned); // simulate losing the process, not running Drop
        let reopened = Journal::open(temp.path(), dir).unwrap();
        assert_eq!(reopened.inspect(id, false).unwrap()["status"], "unknown");
        assert!(matches!(
            reopened.begin(id, "xyz", "ocr", 1),
            Err(Error::Already)
        ));
        assert_eq!(reopened.inspect(a, false).unwrap()["status"], "cancelled");
    }
}
