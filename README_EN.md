# MathBank · Local Math Question Bank and Exam Workbench

[中文](README.md) | [English](README_EN.md)

MathBank helps secondary-school math teachers collect, review, classify and find questions on their own computer, then assemble and export exams and answer sheets. Keep original answers, teaching notes, sources, curriculum locations and illustrations with each question.

**Current `main` uses Rust and Tauri. The Python launchers are gone, and the native app does not claim or migrate old libraries automatically.** These are isolated candidates, not a signed release, full cross-platform qualification or a drop-in replacement for every legacy workflow. See [Historical Python material](#historical-python-material) for the old documentation and tools.

## Quick start

### Run an existing native candidate

- **Windows x64:** Put a verified candidate in a separate new folder and open `portable/MathBank.exe`. Windows needs system WebView2; the app does not install system components. With no arguments, it only uses `MathBank-data` next to the executable. It creates that directory if absent and does not search for old libraries.
- **macOS:** If you have built and checked `MathBank.app` for your Mac architecture, open it in Finder in an approved test environment. With no arguments, it uses `~/Library/Application Support/local.mathbank.desktop-p10`. Apple Silicon and Intel builds are separate. Do not bypass signing or Gatekeeper checks, and do not take a build path as proof of a release or real-device qualification.

For a first check, choose an **absolute path that does not yet exist**. Later, use `--library` to reopen the same registered test library. Close the previous instance first; do not share a library with another writer.

```powershell
# Windows: replace the example path with your verified executable
$Exe = 'C:\MathBank-Candidate\portable\MathBank.exe'
$Lab = Join-Path $env:TEMP ('MathBank-Lab-' + [guid]::NewGuid().ToString('N'))
& $Exe --new-library $Lab
# After closing that window:
& $Exe --library $Lab
```

```sh
# macOS: replace the example path with your verified .app
APP="/absolute/path/to/MathBank.app"
LAB="$HOME/MathBank-Lab-$(date +%Y%m%d%H%M%S)"
"$APP/Contents/MacOS/MathBank" --new-library "$LAB"
# After closing that window:
"$APP/Contents/MacOS/MathBank" --library "$LAB"
```

Do not point `--library` at a production library, overwrite the old installation, or add markers by hand. If the window does not open, check the path, architecture and system WebView. Use `--check` with an isolated path to see startup checks without opening a window. Do not switch to a historical launcher for the same library.

### Build from current source

Run from the repository root. Prepare a native Rust toolchain and the platform's build dependencies (MSVC/SDK on Windows, Xcode tools on macOS). The desktop uses system WebView2 or WebKit. Python and pip are not needed. Node.js is only for packaging and some development checks, not the desktop runtime.

```text
cargo build --locked --release --manifest-path native/Cargo.toml -p mathbank-desktop --bin mathbank-desktop -p mathbank-cli --bin mathbank
```

On Windows, run `native\target\release\mathbank-desktop.exe`; on macOS, use `native/target/release/mathbank-desktop`. Use the explicit isolated-library options above rather than turning a build folder into a production library. For a separate candidate with a manifest, start from a clean source tree on the target platform:

```text
node native/packaging/candidate.mjs build --target x86_64-pc-windows-msvc
node native/packaging/candidate.mjs verify "<independent output candidate directory>"
```

On the corresponding Mac, use `aarch64-apple-darwin` (Apple Silicon) or `x86_64-apple-darwin` (Intel). See [Candidate packaging](native/packaging/README.md) and [Platform qualification](native/validation/p11_platform_gate.md) for output, manifests and validation boundaries. Manifest verification is not signature or runtime verification.

For a local installer, use a clean checkout with the offline dependencies prepared. On Windows x64, run `node native/packaging/installer.mjs windows` with Inno Setup 6 installed. On a Mac, run `node native/packaging/installer.mjs dmg` to build for the host CPU. Both commands create a new directory under `Release_Output`. These unsigned builds are for local validation only.

## Everyday work

Fresh settings default to Ocean Blue; existing color and light/dark preferences stay in place. The home entry opens the question bank without clearing existing filters.
Question-bank and exam selection searches match all words across fields. Use `#number` to look up the exact displayed question number.
The [legacy upstream home](docs/images/screenshot1.png) and [question bank](docs/images/screenshot2.png) show sample questions. They illustrate the design, not a build or platform acceptance result for this branch.

1. In **Question bank**, add a question and check its math, pictures, source and curriculum location. Display numbers follow the current order; relations, saved exams and Agent reads use stable IDs.
2. In **Import**, prepare review materials from supported Markdown, TeX and Word files. Word review covers text, formulas and images where their source and association can be checked. When that evidence is insufficient, keep the source or preview for review. Processing a queue does not insert questions; only explicit import does. A missing response is checked by its existing request ID, not resent automatically.
3. In **Exam builder**, choose questions, adjust layout and points, then check the A4 or separate A3 answer-sheet preview. Verify actual PDF and DOCX output independently. PDF generally needs local XeLaTeX; editable Word formulas generally need local Pandoc. Missing components are reported rather than installed by the app.
4. In **Settings → Library sharing**, select, preview and import selected questions. A share ZIP is not a full backup and does not include saved exams. Importing the same package again needs separate confirmation. Check sources, images and permissions before sharing.

Solving, single-image OCR, manual TikZ drawing, text classification and exam export use the native engine by default. The exam builder selects questions locally. For model review, choose **模型复核** under **选题方式**. Only after confirmation does the app send the selection criteria and candidate text to the configured model. Charges may apply. Cancelling sends nothing and adds no questions.

The base portable candidate does not bundle MuPDF or Poppler. Retaining a PDF source, reading previously verified historical material and splitting a PDF into questions are different operations. Optional local tools only enable their stated subset; not all scanned pages, old jobs or formulas can be recovered. The local OCR image review displays and checks the image without recognizing text or redrawing it. Use model-assisted operations only through a supported, configured entry; unknown results are not resent. See [Scope and evidence](native/validation/p10_status.md).

## Optional local web server, CLI and backups

The desktop does not launch a web server. Axum is optional and listens only on loopback. To use the CLI built above, close the desktop before serving the same test library. These Windows examples reuse `$Lab`:

```powershell
$Cli = '.\native\target\release\mathbank.exe'
& $Cli search $Lab -q 'functions' -n 3 --format json
& $Cli serve $Lab --port 8000
# Open http://127.0.0.1:8000/ on the same computer. Search does not need the server.
```

On macOS, use `native/target/release/mathbank`. The read-only Agent API can supply candidate questions, their original text and available illustrations to preparation tools. Do not expose the test service to the public Internet. See the [Native CLI](native/crates/cli/README.md) for query options.

- Keep the original application, library, browser profile and an independent backup. Do not unpack over the old installation or open its directory with the native app. See the [Upgrade notice](覆盖升级说明.txt).
- The CLI provides `backup <absolute test-library path> <absolute new ZIP path>` and `verify-backup <ZIP path>`. Check the ZIP before restoring to a separate copy. `restore-copy <absolute separate container path> <absolute ZIP path>` produces a recovery subdirectory, not automatic native registration or cutover.
- A library backup is not a complete working environment. Keep configuration, secrets, browser drafts and selected questions, original documents, legacy project drafts and external asset directories separately. Never put secrets in share archives or commit them. Before rolling back, preserve any data added by the newer app. The [synthetic copy and rollback rehearsal](native/validation/p11_copy_rehearsal.md) is not authorization to migrate real data.

## Historical Python material

The old Python/FastAPI launchers, dependency instructions, tutorials and tests do not run in current `main`. For historical reproduction, create a separate worktree **without production library data**:

```text
git worktree add --detach ../mathbank-python-history 9ffe3ee54430db0b7055ddc6a61da27410180cff
```

Read the historical README and run historical commands only in that directory. Do not copy the Python runtime, lockfiles, scripts or tests back into current `main`. Some reports separately pin the P0 comparison revision or other evidence commits; those references do not add a Python dependency to the current app. See [Current and historical validation entry points](native/validation/README.md).

[GNU AGPLv3 license](LICENSE).

## QQ user group

Group ID: `1107557945`. See the [group QR code](docs/images/qq-user-group.jpg).
