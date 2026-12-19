//! The C side retains ownership of all MuPDF objects and traps every exception.
use std::{
    ffi::{c_char, c_void, CStr},
    marker::PhantomData,
    ptr::{self, NonNull},
};

#[repr(C)]
struct Output {
    bytes: *const u8,
    len: usize,
    bounds: [f32; 4],
    bbox: [f32; 4],
    pixels: [i32; 4],
    warnings: i32,
}
unsafe extern "C" {
    fn mb_pdf_open(bytes: *const u8, len: usize, count: *mut i32) -> *mut c_void;
    fn mb_pdf_close(h: *mut c_void);
    fn mb_pdf_version() -> *const c_char;
    fn mb_pdf_page(h: *mut c_void, index: i32, dpi: i32, clip: *const f32, out: *mut Output)
        -> i32;
}
pub(super) struct Document<'a> {
    h: NonNull<c_void>,
    pub count: u32,
    _source: PhantomData<&'a [u8]>,
}
pub(super) struct PageOutput {
    pub data: Vec<u8>,
    pub bounds: [f32; 4],
    pub bbox: [f32; 4],
    pub pixels: [i32; 4],
    pub warnings: bool,
}
pub(super) fn version() -> &'static str {
    // SDK version is a static, NUL-terminated ASCII literal from fitz/version.h.
    unsafe { CStr::from_ptr(mb_pdf_version()) }
        .to_str()
        .expect("MuPDF SDK version")
}
impl<'a> Document<'a> {
    pub fn open(bytes: &'a [u8]) -> Result<Self, String> {
        let mut count = 0;
        // h borrows bytes until close; PhantomData enforces this lifetime.
        let h = NonNull::new(unsafe { mb_pdf_open(bytes.as_ptr(), bytes.len(), &mut count) })
            .ok_or_else(|| {
                if count == -2 {
                    "PDF_PASSWORD_REQUIRED"
                } else {
                    "PDF_OPEN_OR_PAGE_LIMIT"
                }
                .to_string()
            })?;
        Ok(Self {
            h,
            count: count as u32,
            _source: PhantomData,
        })
    }
    pub fn page(
        &mut self,
        index: u32,
        dpi: u16,
        clip: Option<[f32; 4]>,
    ) -> Result<PageOutput, String> {
        if index >= self.count {
            return Err("PDF_PAGE_OUT_OF_RANGE".into());
        }
        let mut o = Output {
            bytes: ptr::null(),
            len: 0,
            bounds: [0.; 4],
            bbox: [0.; 4],
            pixels: [0; 4],
            warnings: 0,
        };
        // On success C owns o.bytes until next page() or drop; copy before returning.
        let rc = unsafe {
            mb_pdf_page(
                self.h.as_ptr(),
                index as i32,
                dpi as i32,
                clip.as_ref().map_or(ptr::null(), |c| c.as_ptr()),
                &mut o,
            )
        };
        if rc != 0 || o.bytes.is_null() || !(1..=(12 << 20)).contains(&o.len) {
            return Err(match rc {
                2 => "PDF_CROP_OUTSIDE_PAGE",
                3 => "PDF_RASTER_LIMIT",
                _ => "PDF_PAGE_EXTRACTION_FAILED",
            }
            .into());
        }
        Ok(PageOutput {
            data: unsafe { std::slice::from_raw_parts(o.bytes, o.len) }.to_vec(),
            bounds: o.bounds,
            bbox: o.bbox,
            pixels: o.pixels,
            warnings: o.warnings != 0,
        })
    }
}
impl Drop for Document<'_> {
    fn drop(&mut self) {
        unsafe { mb_pdf_close(self.h.as_ptr()) }
    }
}
