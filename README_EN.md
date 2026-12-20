# MathBank - Localized Math Question Bank & Exam Layout Workbench

[中文](README.md) | [English](README_EN.md)

> **Native Windows x64 trial on this branch:** The desktop EXE uses Rust and the system WebView2 runtime. It does not start a Python service. Double-clicking it in a fresh folder creates a separate, empty trial library; use `--library <absolute path>` to reopen a registered trial library. It does not take over or migrate the existing production library. See [native packaging and verification](native/packaging/README.md), [current feature limits](native/validation/p10_status.md), and [platform acceptance gates](native/validation/p11_platform_gate.md). P11 has only been rehearsed with synthetic data.
>
> **Historical P4/P5 desktop trials:** These notes describe earlier builds, not startup instructions for the current native Windows EXE. P4 used `python -B -m native.validation.desktop` to prepare isolated trial libraries against the frozen Python reference.
>
> The trial supports entry, search, editing, paper assembly, Markdown import and LaTeX export. It writes through an isolated Python process over pipes, with a 64 MiB limit per request or response and no listening HTTP port. Trial data stays in `.system_generated/native-validation/` and is never automatically merged into the regular library. Continue to use 3.1.1 below for daily work. Mac hardware validation is pending. There is no native release yet.
>
> To try the Rust writer, run `python -B -m native.validation.desktop --native-writer`. In the new `p5-…` library Rust handles questions, curricula, duplicate checks, settings and saved papers. The Python compatibility process has read-only database access. Reopen each trial library with its original name.
>
> To test backups on an isolated copy, run `cargo build --locked --manifest-path native/Cargo.toml -p mathbank-cli`. Create a new archive with `native\target\debug\mathbank.exe backup <absolute-lab-directory> <absolute-new-file.zip>` and verify it with `native\target\debug\mathbank.exe verify-backup <archive.zip>`. A missing image stops creation unless you explicitly pass `--allow-missing` to record it in a v3 archive. Use `python -B -m native.validation.desktop --restore <archive.zip>` to open a Schema 16 backup in a new trial library. The original directory stays intact. Keep credentials, browser drafts and source documents separately.
>
> Run `share-export <absolute-lab-directory> <absolute-new-file.zip> [question IDs…]` with the same executable. It preserves the selected order or exports all questions up to 50,000 when no IDs are supplied. Check the result with `share-inspect <archive.zip>`. Use `share-import <absolute-p5-directory> <absolute-archive.zip>` to back up the trial library and append new copies. Repeating a package requires `--confirm-repeat <archive SHA-256>`. Saved papers stay out of sharing archives. In the P5 trial, Settings also supports filtering, importing and exporting questions. Use the CLI when the upload request exceeds 64 MiB. If an interrupted import has unknown status, check the new questions before retrying. External storage maintenance is limited to stopped trial libraries and awaits physical macOS testing. Run `derive <absolute-p5-directory>` to regenerate JSON, the teaching Markdown and both attribution files in data_backup.

> **Native read-only search (isolated copies):** Run `cargo build --locked --release --manifest-path native/Cargo.toml -p mathbank-cli` from the repository root. On Windows, use `native\target\release\mathbank.exe search "D:\MathBank-Lab" -q "函数" -n 3` to read a copy containing a schema 16 `math_question_bank.db`. Add `--format json` for candidate summaries. See the [Agent guide](docs/AI_DATABASE_GUIDE.md).
>
> **Optional duplicate detection acceleration for isolated source copies only:** From the repository root run `cargo build --locked --manifest-path native/Cargo.toml -p mathbank-python-bridge --features extension --release`. Set `MATHBANK_RUST_DUPLICATES=1` in the terminal before starting the Python service (PowerShell: `$env:MATHBANK_RUST_DUPLICATES='1'`). This defaults to off. Set it to `0` and restart to return to Python. Both implementations use fingerprint v3, with no index rebuild. Windows comparison tests have passed; native macOS checks are pending.

📖 **User Guide**: [MathBank Help Site](https://mathbank.pages.dev/)

> **Project Tags**: Math Question Bank | High School Math | Lesson Prep & Teaching Research | A4 Layout Simulation | Intelligent Exam Generation | Gaokao-Level Export | Formula OCR | DeepSeek AI | EdTech

**MathBank** is a lightweight, semi-automated math question bank and exam paper layout workbench running entirely on your local computer, tailored specifically for secondary school mathematics teachers.

It provides second-level real-time previews of LaTeX formulas and geometric figures, deeply integrated with one-click exam paper creation, A4 simulation canvas layout, Gaokao-level PDF / Word exam export, AI problem solving, and one-click formula OCR recognition. No frontend build step is required: the Windows 10/11 x64 portable package bundles Python and its matching app-local VC++ Runtime so it runs right after extraction; the macOS package automatically detects Python 3.10+ on your Mac and prepares an isolated `venv`.

The vermilion screenshots illustrate the older interface, not the current native workbench. A new profile on this branch defaults to Deep Sea Blue and keeps any valid saved color preference. The official V3.1.1 portable archives retain the interface from that release.

![MathBank Home Dashboard (Vermilion Theme)](docs/images/screenshot1.png)

![MathBank Question Bank and Solution Preview (Vermilion Theme)](docs/images/screenshot2.png)

---

## ✨ Key Highlights

With just basic LaTeX math formula syntax, MathBank empowers frontline math teachers to efficiently solve exam generation and lesson preparation challenges:

- 🧑‍🏫 **Connect your question bank to an AI lesson-preparation tool.** The read-only Agent endpoints and CLI let a local AI tool discover curricula, question types, and knowledge points, then filter candidates and retrieve full questions, solutions, teacher reviews, and images. CLI results can be looked up by their question numbers in the web app. Check the original questions and images before teaching. [Integration guide](https://github.com/JudgePeach/math-question-bank/blob/main/docs/AI_DATABASE_GUIDE.md)
- 🎨 **1:1 A4 Simulation Exam Layout**: Provides an intuitive exam paper canvas just like Word, complete with sealing line, title, and notice box. Supports drag-and-drop sorting, solution blank-space adjustment (0–30 cm), and one-click switching to an A3 answer sheet or the Gaokao 19-question preset.
- ⚡ **Second-Level Formula Rendering & Exam-Level Export**: Built-in professional math formula typesetting engine with real-time web preview. Choice options adapt to 4, 2, or 1 columns according to their rendered widths; long text wraps naturally while only indivisible wide formulas scroll horizontally. Sub-questions preserve leading punctuation, and web previews natively support `\iu` / `\upi` (upright i) and `\eu` / `\upe` (upright e). Supports one-click export of high-definition PDFs, editable-formula Word documents, and complete LaTeX source packages.
- 🤖 **AI Exam Selection & Solving Assistance**: Selects existing questions from your bank according to scope, knowledge points, question types, and difficulty progression, with optional style references from complete Gaokao papers in your bank and automatic matching of bundled curriculum-standard excerpts. Single-question AI tools can also generate detailed solutions and teaching reflections.
- 🔢 **Continuous Display Numbers & Stable IDs**: Displayed question numbers update continuously as questions are added, deleted, or reordered, while stable database IDs continue to identify questions in papers, cross-references, and Agent reads. Full backups preserve the independent order; imported sharing packages receive numbers according to the receiving bank's order.
- 📚 **Six Curriculum Outlines & Primary/Supporting Knowledge Points**: Includes **PEP A (人教A版)**, **PEP B (人教B版)**, **Jiangsu (苏教版)**, **Shanghai (沪教版)**, **Beijing Normal University (北师大版)**, and **Hunan (湘教版)**. Textbook placement and examined knowledge points (distinguishing primary targets from supporting methods) are stored separately: each curriculum keeps its own placement and restores it when selected again, while knowledge points and their evidence remain shared across editions.
- 📄 **Multi-Format Exam Parsing**: Drag and drop **Word (.docx)**, **PDF (.pdf)**, **LaTeX (.tex)**, or **Markdown (.md)** files to split questions:
  * **Three PDF Strategies**: The default **Smart Text & Image Extraction (智能图文提取（推荐）)** extracts text, formulas, and figures and checks figure ownership. **Text First (文字优先)** prioritizes native text and formulas with OCR when needed, while **Full-Page Recognition (全页识图)** recognizes pages via VLM; the latter two require manual figure insertion.
  * **PDF workflow test branch**: If paper splitting encounters a retryable failure after OCR, choose **重试拆题** (Retry splitting) to continue the same task. You can edit question cards while the app checks source pages, then import the cards after review.
  * **Dependency-Free Word Import**: Structurally converts Office OMML and parses MathType structures from OLE `Equation Native` streams without requiring Office or MathType, keeping preview images for formulas that need manual review.
  * **Review Notice**: Markdown support remains experimental; automatic extraction and model review can add waiting time, so always check stems, formulas, figures, and answers against the original before importing.

---

## 🤖 AI Agent / Harness Workflows

MathBank features multiple automated, fault-tolerant, and self-healing AI workflows to ensure high reliability across exam parsing, geometry redrawing, and concurrent solving:

### 1. PDF Parsing Harness
```mermaid
flowchart LR
    PDF[PDF Input] --> Strategy{PDF Strategy}
    Strategy -->|"Smart Text and Image Extraction"| Smart[Extract text, formulas and figures<br/>Check figure ownership]
    Strategy -->|"Text First"| Native[Native extraction with OCR as needed<br/>Insert figures manually]
    Strategy -->|"Full-Page Recognition"| VLM[Recognize text and formulas per page<br/>Insert figures manually]
    Smart --> Split[Structured Question Parsing]
    Native --> Split
    VLM --> Split
    Split --> Review[Check against the original and import]
```

### 2. Single-Question OCR, Reviewed Crops & Optional TikZ

This flow applies to single-question screenshots. PDF and Word batch imports use their own extraction and review workflows.

```mermaid
flowchart LR
    Img[Single-question screenshot] --> OCR[Text and figure positions]
    OCR --> Crop[Crop proposed figures]
    Crop --> Review{Actual crop verified}
    Review -->|"Needs correction"| Repair[Bounded correction and recheck]
    Repair -->|"Verified"| Mode{TikZ enabled}
    Repair -->|"Still uncertain"| Manual[Pending slot and manual crop]
    Review -->|"Uncertain or unavailable"| Manual
    Review -->|"Verified"| Mode
    Mode -->|"No"| Original[Use verified source crop]
    Mode -->|"Yes"| TikZ[Generate TikZ code]
    TikZ --> Engine[Local XeLaTeX compilation]
    Engine -->|"Failed"| Original
    Engine -->|"Compiled"| Preview{Rendered preview verified}
    Preview -->|"Failed or unavailable"| Original
    Preview -->|"Verified"| Output[TikZ preview and vector source]
```

### 3. Paper Ingestion & Concurrent Solving Harness
```mermaid
flowchart LR
    Doc[Document Parsing] --> Seg[Question Segmentation]
    Seg --> Classify[Curriculum Tagging & Classification]
    Classify --> Validate[Structured JSON Fault-Tolerant Validation]
    Validate --> Solve[Async Concurrent AI Solving Engine]
```

---

## 📝 Prerequisites & Export Dependencies

- **Local LaTeX Environment (Optional)**: If you only perform question entry, formula preview, searching, AI solving, and LaTeX source package export, **no LaTeX installation is required**. A local `xelatex` / `pdflatex` toolchain is required ONLY if you need **TikZ geometry diagram compilation** or **one-click HD PDF export**:
  * **macOS users**: Recommend installing [**MacTeX Official Website**](https://www.tug.org/mactex/) (~5GB; Tsinghua University mirror recommended in China).
  * **Windows users**: Recommend installing [**TeX Live Official Website**](https://www.tug.org/texlive/) (~5GB ISO; Tsinghua University mirror recommended; MiKTeX is also supported).
- **📄 Dependency-Free Word (.docx) Import**: No Microsoft Word or MathType installation is needed. The system converts standard OMML formulas and uses `olefile` + MTEF v5 record trees to parse MathType structures (numbers like `32` and Latin letters like `p` are not misidentified by legacy character rules), while recursively preserving hyperlinks, tracked revisions, Symbol characters, tables, and original images. The parser report details counts for structural conversion, embedded LaTeX, limited compatibility, and manual review needed.
- **📝 Editable Word Formula Export (Automatic Pandoc Setup)**: Word export reuses an existing system Pandoc when available. If none is detected on first export, after user confirmation MathBank automatically downloads and installs Pandoc from the official GitHub Release (with a SourceForge fallback) into its local runtime directory, verifies the pinned SHA-256 digest, and continues the export without requiring administrator privileges or manual `PATH` changes.

---

## 🔍 Import, Classification & Paper Building Details

### 1. Single-Question OCR & Import Resilience
- **Mixed Word and PDF queue (current source)**. Expand **批量导入 Word 与 PDF** in the import workspace. Set page ranges and strategies individually for PDFs. The queue parses papers in order for review and manual saving. Word entries can reconnect after a refresh. PDF entries and partial results stay in the current page.
- **Reviewed Diagrams at Original Positions**: Single-question OCR locates multiple diagrams across the stem, choices, and table cells. With TikZ disabled, verified source crops stay at their original positions without needing local LaTeX; with TikZ enabled, failed compilation or preview verification falls back to a verified source crop, or leaves a pending slot for manual cropping.
- **Edit Protection During Recognition**: If you edit a question while OCR is running, your current text is kept and the OCR result waits for you to click **Load recognition result (载入识别结果)**. Late replies or manual crops from an outdated question state are rejected.
- **Partial-Failure Retention & Reconnection**:
  * **PDF Partial Results**: When some PDF pages fail recognition, independently complete questions are retained while missing pages and cross-page fragments await explicit completion in the current page (reusing successful pages, not persisted across refreshes or restarts; if all selected pages fail, an error is reported directly).
  * **PDF Parsing Tolerance (V3.0.3)**: Usable page text is retained when auxiliary figure fields are malformed, with a prompt to check the original page and add missing figures. If some question entries are invalid, valid cards are retained and the result explicitly reports partial success and the rejected count. Explicitly truncated responses and results with no valid questions still fail.
  * **Batch Import & Word Review**: Batch import saves eligible questions first and keeps the remaining cards with per-question reasons. A malformed Word review batch does not stop later independent batches; verified Word bodies are not regenerated from scratch due to minor metadata errors (source-ID conflicts still stop processing).
  * **Network Reconnection**: Temporary disconnects trigger backoff polling of the original task without re-uploading files or resending model requests.

### 2. Curriculum Classification, Knowledge Points & Search
- **Knowledge-Point Additions & Evidence Checks**: In AI classification results, you can click **Apply knowledge points only (只应用知识点)** to keep the current textbook placement and question type while preserving existing labels. The prompt checks each sub-question (flagging partial coverage when multiple targets are requested), requires actual solution steps for supporting points rather than a final answer alone, and marks step transcriptions from solution images as not independently verified.
- **Classification Quality Profiles & Single-Question Precise Review**: Classification quality defaults to **Quick (快速)** and can be switched to **Precise (精细)** in Settings. During a Quick preview, click **本题精细复核** to re-analyze only the current question with the Precise profile (failed or cancelled waits keep the Quick suggestions; for relay B's `gemini-3.8-flash-high`, the model alias is preserved and only the output budget is increased).
- **Combine keyword filters** (current source): In the local bank, drafts, or Paper Studio, open **筛选** (Filters) and select **添加条件** (Add condition). Each rule can include or exclude literal text in the stem, solution, teacher review, source, tags, or all text fields. Results must satisfy every inclusion and match no exclusion. Remove individual rules from the collapsed summary. Filters open in a popover below the toolbar in all three views. In Paper Studio, manual and AI selection use the same rules and keep the questions already on the paper.
- **Exact Question-Number Search & Image Path Filtering**: Enter `#123` to find displayed question 123 exactly; plain numbers match both displayed numbers and text. Searches exclude image file paths in stems, solutions, and teacher reviews while keeping image descriptions searchable. Teacher-review images are preserved across saves, drafts, and full backups.
- **Preview deletion impact (current source)**. Click the delete icon in the question list to see affected saved papers, printed question numbers, points, paper totals before and after deletion, and how many other questions reference the item. If the impact changes before you confirm, MathBank refreshes the preview and asks again.

### 3. AI Paper Selection & PDF Diagnostics
- **Chinese text in LaTeX/PDF export (current source)**. Export separates a fill-in macro from adjacent Chinese text and renders fullwidth parentheses and Chinese punctuation inside formulas. Stored question text retains its original form.
- **Build a paper with the keyboard** (current source). Press Tab to reach a question’s move-up or move-down button, then press Enter to move it within its question type. Focus follows the question. On a narrow screen, focus **选题** (Select Questions) or **卷面预览** (Paper Preview) and use the Left and Right arrow keys to switch tabs.
- **Jump to a question list page** (current source): In the paper workspace, enter a page number at the bottom of the All Questions or Selected Questions list, then press Enter or click **跳转** (Go). The field appears when the list has more than one page.
- **AI Selection with Gaokao References & Curriculum Standards**: In **AI 选题** (1–30 questions; explicit counts in your prompt take priority), selection respects your current filters, excludes questions already in the draft, optionally references recent complete Gaokao papers in your bank for style and difficulty progression, and automatically attaches matched excerpts from the bundled curriculum standards with clause and page citations.
- **On-Demand Full Reading for Finalists**: Initial screening retains sub-question outlines, and long or illustrated finalists can receive one additional full-stem read with the same model. Missing images, budget overflow, or unavailable AI fall back to clearly labeled local selection rules for teacher review.
- **PDF Same-Page Layout & Missing-Glyph Diagnostics**: The web A4 view is a simulation; open **PDF 预览** to inspect the compiled PDF. Ordinary illustrated questions that fit on a single page keep the stem and figures together, while long questions may span pages. The export copy adapts prose `△` and `∠`; other missing font glyphs stop delivery and report the character and question location. Local diagnostics work without an API key, and the configured paper-parsing model can add suggestions for other compilation errors without rewriting stored questions.
- **Print the A4 layout (source branch)**. Choose **按卷面打印** to print the editable paper or save it as a PDF in the browser. **打印答案** prints the answer key and solutions. Written questions support saved, line-based answer space. Page breaks use rendered text, math, and image bounds. Large figures below a long stem can continue as intact images on later pages. **PDF 预览** opens the compiled XeLaTeX version for comparison.

<details>
<summary>⚙️ <strong>Advanced Settings: Processing Timeouts & Common Capacities (Click to expand)</strong></summary>

- **Longer Processing Waits**: General AI requests default to 15 minutes; document OCR, splitting, and source review default to 30 minutes; local PDF compilation per pass, Word conversion, and native Word rendering allow 5 minutes each. You can set `MATHBANK_AI_REQUEST_TIMEOUT_SECONDS` and `MATHBANK_DOCUMENT_AI_TIMEOUT_SECONDS` in `.env` (`60`–`7200` seconds) and restart. Timed-out requests with unknown remote state are not automatically resent.
- **Configurable Capacities**: File sizes (default PDF 30 MiB / 80 pages), image pixels, document queue, and classification image limits are configured via the bounded `MATHBANK_*` settings in `.env.example` (restart required). `PDF_OCR_CONCURRENCY` (`1`–`12`) controls the ordinary PDF concurrency gate shared with auxiliary review, while independent archive, rendering, and evidence safeguards remain in place.
</details>

---

## 🚀 Quick Start

**Version and downloads**. As of December 10, 2026, the source version is **3.1.1**. The latest official GitHub portable download is [**V3.1.1**](https://github.com/JudgePeach/math-question-bank/releases/tag/V3.1.1), published on **November 23, 2026** (China Standard Time). It fixes where screenshots are inserted when pasted into the solution editor and improves TikZ spatial projection, point-label placement, and 3D redrawing.

### 📦 Option 1: Download Portable Package (Recommended for Teachers)

If you are unfamiliar with command line or Python environments, open the [**V3.1.1 release page**](https://github.com/JudgePeach/math-question-bank/releases/tag/V3.1.1), choose the ZIP asset for your platform under Assets, and **extract the complete archive**:

* **Windows Users**: Use Windows 10/11 x64 and download [`MathBank-Windows-x64.zip`](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-Windows-x64.zip) (includes complete Python 3.10 and app-local VC++ runtimes; no separate installation required), extract it, and double-click **`启动题库系统.bat`**.
* **macOS Users**: Download [`MathBank-macOS.zip`](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-macOS.zip). **The macOS package does not include Python, so confirm that Python 3.10 or newer is installed on your Mac before launching MathBank.** Keep network access enabled when the launcher first creates or repairs the isolated `venv`, then double-click **`启动题库系统.command`**.

Both launchers check Python and required packages, and open an already-running MathBank service directly without restarting it. Port conflicts and startup failures display the specific error and service log.

---

### 💻 Option 2: Run from Source

1. **Clone Repository**:
   ```bash
   git clone https://github.com/JudgePeach/math-question-bank.git
   cd math-question-bank
   ```

2. **Install Dependencies** (Python 3.10+ required):
   ```bash
   python -m pip install -r requirements.txt
   ```
   For development or tests, use `python -m pip install -r requirements-dev.txt`. Versions are locked; run the tests and `python -m pip check` when upgrading them.

3. **Launch Service**:
   * **Mac Users**: Double-click **`启动题库系统.command`**
   * **Windows Users**: Double-click **`启动题库系统.bat`**
   * **CLI Start**: Run `python -m uvicorn main:app --reload`, open browser at `http://127.0.0.1:8000`

   **V3.0.3 launchers**: The launchers default to port 8000 and reuse a running service from this project directory. If an older service remains after an update, they open it or ask you to close it normally from its original page before restarting. If another application occupies the port, the launcher suggests an available port and switches and remembers it only after an explicit `y`; later launches prefer that address. `MATHBANK_PORT` can select a fixed port; direct Uvicorn commands still require `--port`. Browser drafts, the question basket, and unsaved paper information are stored separately for each address. Changing ports does not migrate them; the originals remain in the original browser and address. Save your work before switching.

   **LAN binding (source build)**. The server listens on `127.0.0.1` by default. On a trusted LAN, set `MATHBANK_HOST` in `.env` to the server's LAN IP, or use `0.0.0.0` to listen on all IPv4 interfaces. Set `MATHBANK_PORT` if you need a fixed port. Stop the running service normally and restart, then open `http://SERVER_LAN_IP:PORT` from other devices. Anyone with access can read and modify the question bank. Use an authenticated reverse proxy on shared networks. Drafts remain under their original browser addresses. The batch queue needs HTTPS or a loopback address. The source build can also run in the foreground with `python -m scripts.serve`. [PR #28 · Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

> [!TIP]
> **PDF & Word Smart Parsing Recommendations**:
> 1. **PDF Strategy Selection**: For illustrated papers, keep the default **Smart Text & Image Extraction (智能图文提取（推荐）)** and first try 1–3 pages containing complete questions. Check figure ownership, crops, and cross-page content. **Text First (文字优先)** and **Full-Page Recognition (全页识图)** remain available but require manual figure insertion. Model recognition and automatic review do not replace checking the original.
> 2. **Exam Content Recommendation (Avoid Token Limit Exceeded)**: For both **PDF** and **Word (.docx)** imports, to avoid exceeding single-request LLM context window limits on long exams, strongly prioritize exams with **questions only (no lengthy detailed solutions)**.

---

## 🔑 API Configuration & LLM Selection Guide

The current source build can select Chat Completions or Responses for relay A or B in System Settings. Automatic detection selects Responses for a complete `/responses` URL. Existing model choices and credentials are reused. [PR #28 · Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

The source build can use a MinerU precision API token from **System Settings → API** to prioritize PDF figure locations. Smart PDF import offers per-file choices for MinerU OCR, figure localization and whole-page OCR resolution, plus the API and model used for question splitting. The default is the existing native and visual extraction path. The optional 300 DPI input applies to whole-page model OCR; figure checks still use the 150 DPI page and crops come from the original PDF. Eligible tasks send the original PDF to MinerU when enabled. See the local source build for availability. [MinerU website](https://mineru.net/) · [Precision API documentation](https://mineru.net/apiManage/docs)

Whether running from source or portable packages, AI tasks rely on external APIs. After launching, click the **Settings (Gear Icon)** button in the top right corner of the web interface to save API keys and configure the provider and model separately for solving, paper parsing, classification, OCR, and drawing:

### 1. 🤖 Text Task Models (Solving / Parsing / Classification)
MathBank integrates with [DeepSeek Official Open Platform](https://platform.deepseek.com/), [SiliconFlow](https://cloud.siliconflow.cn/i/hkgjSWrg), [Aliyun Bailian](https://bailian.console.aliyun.com/), and custom relays. DeepSeek official presets include `deepseek-flash` and `deepseek-v4-pro` (use V4 Pro for text tasks, and choose a vision-capable model below for image OCR).

### 2. 📷 Default Formula OCR Model (Must Support Image Input)
* **Use an image-capable model**: OCR reads screenshots and page images; text-only models cannot perform image recognition.
* **DeepSeek official OCR**: In **Settings**, choose **DeepSeek → `deepseek-flash`** to reuse your DeepSeek official API key (`deepseek-v4-pro` is not an OCR preset).
* **SiliconFlow & Aliyun Bailian**: SiliconFlow presets include `Qwen/Qwen3.8-27B`, `deepseek-ai/DeepSeek-V4.1-Flash`, and `Qwen/Qwen3-VL-8B-Instruct`; Bailian presets use `qwen3.7-flash` for routine OCR, paper parsing, and classification, and `qwen3.7-plus` for solving and drawing. Choose models currently offered by your platform; pricing and trial credits follow each platform's published terms.
* **Custom / Relay Models**: Confirm that both the model and endpoint support image inputs for OCR, and test on a small sample first.

### 3. 🎨 TikZ Geometry Diagram Redrawing Model (`PREFER_DRAW_MODEL`)
* Choose the drawing model separately; redrawing from a reference image requires vision support on that endpoint.
* The current source checkout can compute common planar constructions locally. It can also check supplied conditions in three dimensions before projecting a single box, convex prism, or convex pyramid and drawing hidden edges. Source on main after the V3.1.0 portable release uses edge visibility, left-to-right point order, and key horizontal or vertical segments in the reference to select a view. It can fit a single projection for the whole solid using vertex positions from the reference. AI redrawing can move standalone single-letter point labels away from strokes after compilation. Manual compilation flags detected overlaps. Use the preview to check labels, connections, and the problem conditions.
* Spatial right-angle marks follow the projection. When the problem explicitly identifies a named circumcircle, the preview checks whether the identifiable vector circle goes through the stated vertices. Inspect the preview when the circle could not be checked.
* Test with a few representative geometry diagrams first. Single-question OCR includes automatic preview verification and source-crop fallback when TikZ is enabled.

> [!WARNING]
> **Disclaimer Regarding Third-Party API Relay Services**
> 
> The two third-party API relay links provided below are listed **solely because the developer uses them personally in daily workflow, and no guarantees or warranties are made regarding their service stability, model authenticity (watered-down/replaced models), or data privacy/security**. Third-party aggregators may pose data leak, privacy, or model substitution risks. Use with caution:
> * **Multimodal Aggregator A**: [RightCodes Registration Link](https://www.rightapi.ai/register?aff=f7656b31). Check its current supported models, capabilities, and pricing.
> * **Multimodal Aggregator B**: [PackyAPI Registration Link](https://www.packyapi.com/register?aff=5yyF). Check its current supported models, capabilities, and pricing.

> [!IMPORTANT]
> **Regarding TikZ Auto Geometry Redrawing & Local LaTeX Environment Dependency**
> 
> The AI intelligent TikZ geometry redrawing and PDF exam compilation/rendering features rely on your **locally installed LaTeX typesetting environment** (such as **MacTeX** on macOS, **TeX Live** or **MiKTeX** on Windows).
> Make sure `pdflatex` and `xelatex` commands can be invoked from your terminal (added to system `PATH`). If not installed locally, AI-generated TikZ code and LaTeX source code are still saved and exported intact, and only background PDF compilation is restricted.

---

## 🔄 Version Upgrade & Data Backup

### Upgrade Methods

- **✨ In-App One-Click Update Check & Portable Direct Link**: Go to top-right 【Settings】$\rightarrow$【Version Updates】to compare against GitHub Releases, view release notes, and download portable packages directly, or ignore updates.
- **Method A: Git Upgrade (Recommended for Source Users)**
  Save your edits, create a verified full backup, and shut MathBank down safely before pulling:
  ```bash
  git pull
  ```
  Databases (`*.db`), API keys (`.env`), custom configurations (`data_backup/`), and illustrations (`static/uploads/`) are Git-ignored. Database migrations run automatically on startup when needed; verify the displayed version in Settings after restarting.

  Credits and processing records for personal import batches stay in the local `.system_generated/content_sources.local.json`, excluded from Git and application packages. Public resources retain general upstream credits and licenses. Local backups, library shares, and paper exports still include the local credits to preserve provenance.

- **Method B: Portable Package Overwrite Upgrade**
  1. **Create a verified full backup** first (see **Full Backup and Restore** below).
  2. **Shut down safely** using the power button in the top-right of the web page, and wait until the page confirms the service has stopped. Never overwrite files while the backend is running.
  3. **Extract to a temporary folder**: Extract the new ZIP into a **separate temporary directory**, not directly into the existing installation.
  4. **Windows**: Rename the existing installation's `python` folder to an unused backup name such as `python-before-upgrade`. Copy the entire contents of the extracted folder into the existing installation and replace matching files. Keep the old runtime until the new launcher works.
  5. **macOS: copy in two passes using Finder**. Press `Command + Shift + .` to show hidden files in the newly extracted folder, then follow these steps.
     - **First pass**: Copy everything except `static` from the extracted folder into the existing MathBank folder. Replace matching application files.
     - **Second pass**: Open both `static` folders. Copy everything except `uploads` from the new `static` into the existing `static` and replace matching application files. **Leave the existing `static/uploads` untouched.** Keep the existing `static` folder in place.
     - **Terminal fallback**: Run `/usr/bin/ditto "newly extracted folder" "existing MathBank folder"` with the actual paths. You can drag the folders into Terminal to insert the paths. Put the newly extracted folder first.
  6. **Relaunch**: Double-click the new launcher, open the same address in the same browser, and check the version and a few saved questions. If the old version is still running, stop it via the webpage power button and launch again.

  Overlay upgrades preserve root databases and their WAL/SHM files, `.env`, `data_backup/`, `static/uploads/`, `.system_generated/`, and `venv/`. Never delete the existing installation directory.

### Current Source Pillow Policy & Optional macOS Migration

**3.1.0 retains the V3.0.3 Python compatibility policy.** The Windows portable environment keeps Python 3.10. Source installations and macOS project environments on Python 3.11 or newer use Pillow 13.0.0, and Python 3.10 keeps 12.3.0. **The known image decoder security issues in 12.3.0 remain.** Source/macOS launchers update dependencies when the list changes. Install the updated requirements yourself before starting directly from the command line.

The macOS launcher reuses an existing working `venv`; installing a newer Python does not replace it. Without a `venv`, the launcher may still find a `python3` command pointing to the older interpreter first. Python 3.10 users can continue running MathBank. To use Pillow 13, you may **optionally** migrate after checking that the new Python supports your macOS version; this is not required for this update:

1. Save your edits, create a full backup, and stop the service with the webpage power button. Keep the original project directory, `.env`, `data_backup/`, `static/uploads/`, and `.system_generated/`, and continue using the same browser and URL, including its port. Full backups exclude `.env` and browser drafts.
2. Rename the project's existing `venv` to an unused backup name, such as `venv-before-python-upgrade`. Keep that backup.
3. In Terminal, enter the original project directory and create its replacement `venv` using the **explicit path to the new interpreter**. Both paths below are examples; replace them with your actual project and installed Python paths rather than using an ambiguous `python3` command:
   ```bash
   cd "/path/to/MathBank"
   "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" -m venv venv
   ```
4. With network access available, double-click `启动题库系统.command` in the original directory. Wait for dependency installation and service readiness, then check the actual versions from that directory:
   ```bash
   ./venv/bin/python -c 'import sys, PIL; print(sys.version); print(PIL.__version__)'
   ```
   Expect your selected Python 3.11 or newer and Pillow 13.0.0. Check questions, images, and the original browser drafts before deciding whether to remove the old environment backup.

If migration fails, stop the service, retain the new environment for diagnosis, and restore the backed-up `venv` to its original name. Changing the Python environment alone does not change the database schema. If you also revert application versions, follow the database rollback rules below.

### Database Upgrades & Rollback

Supported released versions can be upgraded directly without installing intermediate versions. When the database schema needs migration, the program first creates and verifies a database snapshot in `data_backup/schema_snapshots/`. That automatic snapshot contains **only the database**; create a full backup separately before upgrading to preserve referenced illustrations and custom metadata.

**Rollback**: Completely stop the service, then restore the pre-upgrade full backup and use the corresponding older application (replacing program files alone does not downgrade a migrated database). Save any post-upgrade edits separately before rolling back, and keep `.env` safe since full backups exclude API secrets. Upgrading does not automatically reclassify historical questions.

> [!IMPORTANT]
> **Data Backup Recommendation**
> 
> A verified full backup is the preferred safeguard before upgrading. For an additional manual copy, preserve these files/directories:
> - `*.db` (Local Question Database and WAL/SHM files)
> - `.env` (API Key Config)
> - `data_backup/` (Backups, Custom Dimensions & Curriculum Outlines)
> - `static/uploads/` (Uploaded Illustrations & Geometry Figures)

---

## 🛠️ CLI Search, Backup & Library Sharing

### 1. Fast Terminal Search & Agent Read-Only Access (`scripts/search_questions.py`)

The question-number and combined-filter examples below apply to the current repository source.

Quickly search the question bank from the terminal (e.g., search "导数"):
```bash
python3 -m scripts.search_questions -q "导数"
```
Use `-q` for keywords, `-t` and `-d` for type and difficulty, and `-a` for solutions and teacher reviews. Add `--include` and `--exclude` to combine keyword conditions. This example finds questions with “三角函数” in the stem and excludes sources containing “模拟”.

```bash
python3 -m scripts.search_questions --include 'content=三角函数' --exclude 'source=模拟' -n 5
```

AI assistants can look up knowledge-point codes before paging through candidates.

```bash
python3 -m scripts.search_questions --capabilities --format json
python3 -m scripts.search_questions --catalog --knowledge-query "单调性" --format json -n 10
python3 -m scripts.search_questions --knowledge-point 1136 --format json -n 10
```
Markdown headings show the web app's `#question-number`. JSON exposes the same number as `seq_num`. Use the returned numbers to fetch full questions and image manifests.

```bash
python3 -m scripts.search_questions --seq-nums 123,456 --profile teaching --format json
python3 -m scripts.search_questions --seq-nums 123,456 --assets --format json
```
Queries use read-only snapshots. Search defaults to 20 candidate summaries per JSON page and 50 questions per Markdown page. Use `-n -1` for all matches. Existing scripts can keep using the internal JSON `id`, `--ids`, and `-r`. The read-only `/api/agent/` endpoints are available while the service is running. [Full options and examples](https://github.com/JudgePeach/math-question-bank/blob/main/docs/AI_DATABASE_GUIDE.md)

### 2. Data Cleaning & Release Scripts
- **Fill-in-the-blank Underline Upgrade**: `python3 -m scripts.migrate_fillin` (Standardizes old underlines to `\fillin` macro)
- **Multiple-Choice Empty Parentheses Cleanup**: `python3 -m scripts.migrate_choice_parentheses` (Cleans trailing empty parentheses in stems to avoid overlap with `\paren`)
- **Build Cross-Platform Release (Source Repository Only)**: Confirm the version in `mathbank/__init__.py`, then run `python3 -m scripts.build_release` (excluded from portable packages). The builder verifies pinned SHA-256 values for official Python/NuGet runtimes, the Release allowlist, runtime layout, and a source smoke check, emitting an in-archive `RELEASE-MANIFEST.json` and an external `.zip.sha256` file.

### 3. Full Backup and Restore

```bash
# Create a verified backup of the database, uploads, and custom metadata
python3 -m scripts.backup

# When legacy question images are missing: record missing files in the manifest and warn
python3 -m scripts.backup --allow-missing-images

# Verify only; this does not modify current data
python3 -m scripts.restore data_backup/snapshots/mathbank-backup-TIMESTAMP.zip

# Restore for real (replaces current data): completely stop MathBank first
python3 -m scripts.restore data_backup/snapshots/mathbank-backup-TIMESTAMP.zip --apply --yes
```

Full backups include a per-file SHA-256 manifest and exclude `.env`, local tokens, and API secrets. The server and restore tool share a cross-platform runtime lock, so restore refuses to run while the service is active. `questions_backup.json` is a compatibility JSON export for search/sync, not a disaster-recovery backup.

### 4. Question Bank Sharing & Batch Import

In **Settings → Question Bank Sharing (题库分享)**, you can package selected questions into a ZIP archive for colleagues or batch-import a shared ZIP without re-running OCR or configuring SQLite:

- **Filter & Export**: Filter by source, keyword, textbook volume/chapter/section, and confirmed primary knowledge points (match any or match all). Selections persist across pages and filter changes. Background packaging bundles the selected stems, solutions, teacher reviews, classifications, knowledge points, TikZ code, and required original images into a ZIP.
- **Additive Import & Automatic Backup**: Switch to **Import Sharing Package (导入分享包)** to import a MathBank sharing ZIP. **Imports are strictly additive: every question receives a new ID, images are safely renamed, and in-package question associations are preserved. Existing questions are preserved, and the importer skips per-question duplicate checks.**
- **Repeat ZIP Warning (current working copy)**: MathBank checks the uploaded ZIP's exact bytes against successful import records, including renamed copies. Tick the confirmation checkbox to import the ZIP you just uploaded and append every question. The temporary upload expires after 10 minutes, and you can cancel before confirming. Full backups preserve the import records committed with the database.
- **Background Progress & Reconnection**: After validation, MathBank automatically creates a full backup before writing in bounded batches within a single commit. Closing Settings or refreshing reconnects to the same task without re-uploading.
- **Missing-Image Backup Tolerance**: If existing questions in your bank reference missing image files, the pre-import automatic backup preserves the database text and image references, records the missing files in a v3 manifest with a warning, and continues importing (permission, disk-space, or database integrity failures still block import).
- **Limits**: Sharing ZIPs and question payloads are capped at 512 MiB each (1 GiB uncompressed total); split larger banks by source. Sharing packages exclude API keys, system settings, and saved papers, and do not replace a full backup.

---

### 5. Optional External Asset Storage (Current Source, macOS)

Storage remains local by default. The opt-in tier identifies an external volume by UUID; the main database, application, task metadata, runtime locks and automatic backups remain internal. Existing assets form a local baseline. New permanent question images, project/task source documents and independently retained PDF/Word/TeX uploads are written locally first, then copied and SHA-256 verified in the background. Active temporary crops remain local.

Stop the service normally, then run from the project directory:

```bash
python3 -m scripts.tiered_storage enable --volume-uuid "YOUR-VOLUME-UUID" --directory "BusinessData/MathBank"
python3 -m scripts.tiered_storage status
```

Restart to apply. Maintenance checks every minute and copies files stable for two minutes. Local caches are removed only after verified external publication and one hour of inactivity; reads verify and hydrate the cache. Volume renames are supported through UUID discovery; a different same-name disk is rejected. New files stage locally while disconnected and migrate after reconnection. External-only assets require their volume to read. An inline header notice reports disconnection. Failed migration preserves local originals; always eject disks normally.

Full question-bank backups hydrate referenced images and fail clearly if required external bytes are unavailable. Independent source-document archives are outside the existing question-bank ZIP scope. Preserve the local `.system_generated/tiered_storage/` index, `.system_generated/received_documents/` records and the external business directory together. External `receipts/` record logical paths, sizes, hashes and retention events for manual recovery; do not edit or move `objects/`.

Before disabling or rolling back code, stop the service, connect the correct disk and run `python3 -m scripts.tiered_storage disable`. It restores and verifies local files first and refuses to disable if any required file cannot be recovered. Use `restore-local` to hydrate without disabling, or `resume` to re-enable the existing catalog without rebuilding its baseline. Do not delete configuration or index files directly. This source capability does not imply that released downloads have been updated.

## 📂 Source Repository & Portable Package Contents

Mixed document parsing is coordinated by document-import-queue.js. [document-import-queue.js](static/js/document-import-queue.js)

The tree below describes the **source repository** and its runtime data locations. Portable ZIPs contain the allowlisted application and normal user components, excluding internal batch tools, `tests/`, `docs/`, and `scripts/build_release.py`.

```text
.
├── data_backup/                # Real-time backup & AI read-only library (Git ignored)
│   ├── archive/                # Historical migrations & database archives
│   ├── snapshots/              # Verified full-recovery archives
│   ├── schema_snapshots/       # Standalone pre-migration snapshots and SHA-256
│   ├── questions_backup.json   # Question JSON sync export (not a full backup)
│   └── questions_library.md    # AI-exclusive read-only question bank (solutions filtered)
├── docs/                       # Project documentation & README preview images
│   ├── AI_DATABASE_GUIDE.md    # AI question bank search guide
│   └── images/                 # Product interface preview screenshots
├── mathbank/                   # Backend domain package
│   ├── database.py             # SQLite data models & Session
│   ├── db_migrations.py        # Versioned, backup-first SQLite migrations
│   ├── backup.py               # Full backup, verification, restore & rollback
│   ├── asset_security.py       # Upload validation & local asset boundary
│   ├── task_manager.py         # Bounded tasks, cancellation & asset lifecycle
│   ├── health.py               # Startup readiness & database health
│   ├── paper_helper.py         # LaTeX/PDF compilation, layout & LRU cache
│   ├── paper_api.py            # Saved papers and export inputs
│   ├── paper_layout.py         # Shared typography and answer space
│   ├── sync_helper.py          # JSON sync export & AI library sanitizer
│   ├── paths.py                # Single source of truth for project paths
│   ├── curriculums.py          # Preset loader for 6 curriculum outlines
│   ├── prompts.py              # Prompt builder for OCR/solve/parse/TikZ/paper
│   ├── ai_providers.py         # AI provider & model parameter parsers
│   ├── ai_http.py              # AI HTTP requests & authentication
│   ├── ai_json.py              # AI structured JSON fault-tolerant parser
│   ├── ocr_illustrations.py    # Single-question figure slots & crop materialization
│   ├── ocr_figure_review.py    # Actual crop & TikZ-preview verification
│   ├── ocr_raster_layout.py    # Bounded pixel-layout evidence & box corrections
│   ├── latex_diagnostics.py    # XeLaTeX error diagnosis & AI solver
│   ├── content_locks.py        # Word formula inline visible locking & verification
│   ├── omml_helper.py          # Office OMML structured formula converter
│   ├── mtef_helper.py          # MathType OLE/MTEF v5 parser & diagnostics
│   ├── docx_helper.py          # Word text/table/image extractor & report
│   ├── pdf_inspector_helper.py # PDF Inspector vector text extraction
│   └── resources/curriculums/  # Shared JSON outlines for A/B/S/H/N/X editions
├── scripts/                    # Maintenance, migration, search & release tools
│   ├── search_questions.py
│   ├── backup.py
│   ├── restore.py
│   ├── migrate_fillin.py
│   ├── migrate_choice_parentheses.py
│   └── build_release.py        # Source-only builder; excluded from portable ZIPs
├── static/                     # Frontend static assets
│   ├── index.html              # Main dashboard frontend SPA
│   ├── css/                    # Offline styles for Tailwind, FontAwesome, KaTeX
│   ├── uploads/                # Unreferenced images enter recoverable retention
│   └── js/                     # Cascading frontend JS modules
│       ├── api.js              # API interaction & Token interceptor
│       ├── editor.js           # Question bank and draft controls, editing & KaTeX preview
│       ├── ocr.js              # Formula OCR recognition & interaction
│       ├── import.js           # Exam paper parsing & import
│       ├── paper.js            # Exam paper workbench & live preview
│       └── workspace.js        # Workspace navigation & dashboard startup
├── templates/                  # LaTeX templates & exam-zh macro package library
├── tests/                      # Pytest automated testing & artifacts
├── main.py                     # FastAPI service entry point & routing
├── math_question_bank.db       # Local SQLite database (retained for backward compatibility)
├── 启动题库系统.bat            # Windows one-click start script
├── 启动题库系统.command        # macOS one-click start script
├── README.md                   # Chinese documentation
├── README_EN.md                # English documentation
├── requirements.txt            # Python dependencies
├── requirements-dev.txt        # Development & testing dependencies
└── .env.example                # Environment variable configuration template
```

### Backend module index

Saved-paper routes and export inputs are handled by paper_api.py. Shared typography and answer-space settings are in paper_layout.py. [paper_api.py](mathbank/paper_api.py) · [paper_layout.py](mathbank/paper_layout.py)

Deletion previews, confirmation checks, and the delete transaction are handled by question_delete_api.py. [question_delete_api.py](mathbank/question_delete_api.py)

System settings, including relay protocols, local version information and update checks, are served by settings_api.py. The Responses adapter handles requests and results in ai_responses.py. [settings_api.py](mathbank/settings_api.py) · [ai_responses.py](mathbank/ai_responses.py)

The desktop and foreground launchers share bind address and port settings from server_config.py. The desktop launcher checks readiness and reuses running services. [server_config.py](mathbank/server_config.py) · [local_launcher.py](scripts/local_launcher.py) · [serve.py](scripts/serve.py)

---

## 📄 Open Source License

This project is open-source under the [GNU AGPLv3](LICENSE) license.

---

## 💬 QQ User Group

Welcome to join the MathBank QQ user group: `1107557945`.

<p align="center">
  <img src="docs/images/qq-user-group.jpg" alt="MathBank QQ User Group QR Code" width="420">
</p>
