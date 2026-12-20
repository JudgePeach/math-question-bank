# P8 PDF: opt-in native PDF evidence and independent visual review

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

The existing cloud PDF upload remains unchanged. These lab routes use a matched
MuPDF native SDK/library; the Python wheel is a convenient **development SDK and
test oracle**, not a Python call from Rust. Do not enable in a distribution
without resolving native library distribution/licensing and target-platform QA.

- Build with `--features mupdf` and `MATHBANK_MUPDF_SDK` pointing to a directory
  containing `include/mupdf` and `lib`. On Windows the tested SDK is 1.28.2
  (x64 MSVC), links `mupdfcpp64.lib`, with its matching `mupdfcpp64.dll` on
  the process search path. No-feature builds explicitly reject native PDF
  operations rather than inventing results or silently launching Python.
- `POST /api/native/pdf`: JSON with `pdf_base64` and operation `inspect` or
  `split`; optional `page_indices` is a strictly increasing, nonempty list of
  zero-based physical pages (at most 32). A bigger document requires an explicit
  selection. Input ≤16 MiB. `render` takes one `page_index`, a DPI (36–300),
  and optional displayed-page rectangle `bbox=[xmin,ymin,xmax,ymax]` in points,
  **already rotated**, origin at upper left. Output includes point bounds,
  absolute rounded pixel box, width/height, actual PNG, and hashes. Do not apply
  PyMuPDF's rotation matrix twice. Clips outside the page fail.
- Cache: immutable per-page evidence keyed by original PDF SHA-256, physical
  page, schema and linked SDK; a bounded integrity-checked packet is atomically
  written under private app state. Inspect/split can reuse evidence, never a
  previously inferred mathematical proof. A damaged packet is an explicit
  failure for that physical page; the remaining pages survive. No paths from
  the HTTP payload are followed. Output includes all selected-page successes
  and failures, including unassigned native lines and uncertain question
  boundaries. Numbered drafts bind exact ranges from native lines. They are
  **drafts**; source numbers, content, options, tables and formulas still need
  human confirmation. No DB import happens automatically.
- `POST /api/native/pdf-review`: **opt-in external operation**, not used by the
  local split/crop controls. Both independent operations require
  `approve_model_request:true`, `page_index`, and `pdf_base64`.
  `operation:"transcribe"` sends one original page image to the server-selected
  OCR provider, returning a draft plus a stable `transcription_id`. No follow-up
  network call is initiated. `operation:"verify"` needs a separate approval
  and the exact `transcription_id`; compares that page with the draft and
  actual server-rendered crops. A changed provider or source invalidates the ID.
  Each action has its own server-bound receipt; before any request the intent
  is durably recorded. A recorded ambiguous/failed request is not charged again
  on retry or restart. A negative model check, source-number conflict or
  unresolved figure withholds automatic crop output. Positive model checks
  are **not ground truth** or permission to auto-import.
- Read-only receipt assembly uses \`POST /api/native/pdf-review\` with
  \`operation:"status"\`, \`pdf_base64\`, and an explicit, strictly increasing
  zero-based \`page_indices\` array of 1–32 physical pages. Do not supply a
  model-approval field. Status creates no files, acquires no journal locks,
  requires no saved API key, and has no transport callback. It binds lookups to
  the current saved OCR profile; changing model/endpoint/protocol changes the
  receipt view, while removing the API key leaves it unchanged. Existing
  per-page receipts are revalidated against the exact document, rerendered
  page and crops. A failed or unknown verification does not remove a valid
  transcript. \`pages\` contains a row even for a missing receipt, a recorded
  invalid response, an unknown external outcome, or a corrupt/local failure.
  \`questions\` preserves source page and original model order with page, image,
  transcript and action receipts; \`unassigned_fragments\` preserves text whose
  placement is unknown. Duplicate printed numbers remain distinct fragments.
  \`boundaries\` and inclusive zero-based \`omitted_page_ranges\` report unresolved
  joins and out-of-scope pages. Status never infers a join, auto-replays a
  call, marks a visual verdict mathematically verified, or imports a draft.
  Approved crop entries contain hashes and geometry, not PNG bytes.
- Limits: two active native PDF jobs/process, 192 MiB MuPDF tracked allocations
  per context, bounded page/line/glyph counts, ≤8M pixels per render. Visual
  review supports one physical page and at most four candidate crops. The
  engine does not yet reproduce the full cloud PDF task/retry protocol, joint
  cross-page vision layout, inspector math reconstruction, asset ownership,
  archive interoperability, or geometric re-cropping. No existing pipeline
  should be switched on this evidence. The native allocation ceiling is
  not an OS-level CPU timeout or a process sandbox.

On the isolated Windows validation machine:

```powershell
$pkg=python -c "import pymupdf,pathlib; print(pathlib.Path(pymupdf.__file__).parent)"
$env:MATHBANK_MUPDF_SDK="$pkg/mupdf-devel"
$env:PATH="$pkg;$env:PATH"
cargo test --offline --locked --manifest-path native/Cargo.toml -p mathbank-document --features mupdf --test p8_pdf --test p8_pdf_status
cargo test --offline --locked --manifest-path native/Cargo.toml -p mathbank-api --features mupdf --test p8_pdf_routes
python -B native/validation/p8_pdf_fidelity.py
```

The cross-engine check makes a fresh seven-page synthetic source, measures text
and all displayed line boxes against PyMuPDF, crops the **full oracle raster**
and compares raw RGB for twelve crops/pages, including all four orthogonal rotations and a
shifted CropBox. It inspects a cross-page answer, CJK glyphs, vector diagrams,
a scan, a displaced exponent, a rejected oversized page, recovery after the
failure, repeated selections and hashes. The multi-page test proves receipt
assembly leaves the cache byte-for-byte unchanged, preserves repeated numbers,
and survives a corrupt verification alongside good later pages. The API test
uses the desktop IPC request boundary, an isolated project, a generated paper
and a loopback-only mock provider. It also tests status lookup after deleting
the fake API key. No real key, network provider or user data is needed.
