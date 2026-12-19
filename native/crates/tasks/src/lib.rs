use mathbank_core::config::Policy;

pub struct TaskLimits {
    pub document_slots: u32,
    pub page_slots: u32,
    pub verification_slots: u32,
}

impl From<&Policy> for TaskLimits {
    fn from(policy: &Policy) -> Self {
        Self {
            document_slots: policy.document_workers + policy.document_queue,
            page_slots: policy.pdf_ocr_workers,
            verification_slots: policy.pdf_ocr_workers.min(4),
        }
    }
}
pub mod journal;
