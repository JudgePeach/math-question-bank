# MathBank · A local math question bank and exam paper editor

> [!TIP]
> **MathBank website and user guide · Recommended for first-time users**　<https://mathbank.pages.dev/>
>
>

MathBank helps secondary school math teachers turn past papers into a searchable question bank. Choose questions by chapter, topic and difficulty, arrange them on A4 pages, leave space for answers and export to PDF, Word or LaTeX.

Your library stays on your computer. **You can enter questions, search and assemble papers without an API key or a LaTeX installation.**

[中文](README.md) · [Get started](#get-started) · [Video demo](https://github.com/user-attachments/assets/46834cbd-3499-4c06-9d8e-c81bdc10a0a7) · [API providers and relays](#api-providers-and-relays) · [Import and search](#import-and-search) · [Build and export papers](#build-and-export-papers) · [Backups and upgrades](#backups-and-upgrades) · [Run from source](#run-from-source) · [Backend module guide](#backend-module-guide)

**MathBank 4.0.0** Connect a local MCP client under **系统设置 → AI 助手接入**. Try asking for a quadratic function question with a graph, its question number and source. For phone access, open **系统设置 → 手机连接**, choose the local network or private network, pair the phone, then grant access. See the [MCP guide](docs/AI_DATABASE_GUIDE.md#local-mcp) and [phone setup](mobile-link/首次连接与日常使用.md) in Chinese.

## Get started

For a first installation, download the [latest release](https://github.com/JudgePeach/math-question-bank/releases/latest) ZIP for your system, **extract the entire archive**, then double-click the launcher. If you already have a library, follow [Backups and upgrades](#backups-and-upgrades) first.

| Download | Requirements | Launcher |
| --- | --- | --- |
| [Windows 10/11 x64](https://github.com/JudgePeach/math-question-bank/releases/latest/download/MathBank-Windows-x64.zip) | Python and the VC++ runtime are included. | `启动题库系统.bat` |
| [macOS](https://github.com/JudgePeach/math-question-bank/releases/latest/download/MathBank-macOS.zip) | The launcher sets up Python using online downloads or local packages. | `启动题库系统.command` |

> **Mac can’t verify the developer on first launch?** If the launcher came from the official download above and hasn’t been modified, go to **System Settings → Privacy & Security**. Scroll down to the message about `启动题库系统.command`, click **Open Anyway**, then click **Open** to confirm. [Apple’s instructions](https://support.apple.com/en-us/102445)

The launcher opens your browser. Look for **题库就绪** (library ready). [Troubleshoot startup](https://mathbank.pages.dev/troubleshooting#launch-failed)

**Slow downloads on Mac?** Press Return at **按回车手动选源** and enter a number, or wait five seconds for automatic setup. The launcher offers separate choices for Python and its packages. It reuses a working setup. The Windows portable package already includes both.

<details>
<summary>Download sources, custom mirrors and offline setup</summary>

- **Python** checks for a local archive, then tries GitHub, npmmirror and Nanjing University. For a custom HTTPS mirror, enter the standalone Python download base. The launcher appends `/build-date/filename`.
- **Python packages** use local wheels first when present. Automatic mode respects an existing pip index or offline configuration. Otherwise it tries PyPI, Alibaba Cloud and Nanjing University in order. The menu also includes Huawei Cloud, Shanghai Jiao Tong University, Tsinghua University and a custom HTTPS index URL, typically ending in `/simple/`. A manual choice applies only to that run and leaves global pip settings unchanged. The terminal shows progress and speed for large downloads and offers another choice after failure.
- **Terminal users** can set `MATHBANK_PYTHON_SOURCE` (`auto`, `github`, `npmmirror`, `nju`, `offline`) and `MATHBANK_PYPI_SOURCE` (`auto`, `pypi`, `aliyun`, `huawei`, `sjtu`, `nju`, `tuna`, `offline`) before launching. Both variables also accept the respective HTTPS addresses above. Omit credentials and query strings.

For offline setup, create a folder named `离线安装包` next to the launcher. Keep the [standalone Python archive](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) and matching `.whl` files there with their original names, without extracting them. Choose `cpython-3.15.3+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz` for Apple silicon or replace `aarch64` with `x86_64` for Intel. For a working project Python, only the matching wheels are needed.

On an online Mac with matching architecture, Python and macOS versions, run this command from a working installation of the same MathBank version. Copy the prepared folder to the offline Mac and choose **离线安装包** at both prompts for local-only installation.

```bash
./venv/bin/python -m pip download --only-binary=:all: --require-hashes -r mathbank/resources/macos-wheels.txt -c requirements.txt -d 离线安装包
```

</details>

### Make a short quiz on functions

Open **题库管理 → 新建题目** (question bank → new question). Choose a textbook volume, chapter and **解答题** (written response). Paste the two examples into the matching fields, check the equation preview and click **保存** (save).

| Field | Text to paste |
| --- | --- |
| Question (题干) | `Find the range of $f(x)=x^2-2x+3$ on $[0,3]$.` |
| Solution (答案与解析) | `Since $f(x)=(x-1)^2+2$, the minimum is $f(1)=2$ and the maximum is $f(3)=6$. The range is $[2,6]$.` |

1. Open **智能组卷 → 试卷信息** (paper builder → paper settings), select **日常小练** (short quiz) and enter a title.
2. Search for `range`. Click **加入试卷** (add to paper) next to the question and set its score.
3. Adjust the answer space in the A4 preview and click **保存试卷** (save paper). Reopen it later under **试卷记录** (saved papers).

![The selected function range question on the left, with its solution and teaching notes on the right](docs/images/screenshot2.png)

The screenshot shows a sample library with the Deep Sea Blue theme (深海蓝) and sample questions. [View the dashboard](docs/images/screenshot1.png)

## API providers and relays

**Automatic question splitting, screenshot recognition and AI solutions send relevant text or images to the selected provider and may incur charges.** If you already have an API key, you can use it without signing up again.

| Service type | Provider links | What to enter under **系统设置 → API 接口设置** |
| --- | --- | --- |
| Model providers | [SiliconFlow (referral)](https://cloud.siliconflow.cn/i/hkgjSWrg) · [DeepSeek](https://platform.deepseek.com/) · [Alibaba Cloud Model Studio](https://bailian.console.aliyun.com/) · [Atlas Cloud](https://www.atlascloud.ai/?utm_source=github&utm_medium=link&utm_campaign=math-question-bank) | Enter the key in the provider’s API Key field. You can leave the relay fields blank. |
| Third-party relays | [RightCodes (referral)](https://www.rightapi.ai/register?aff=f7656b31) · [PackyAPI (referral)](https://www.packyapi.net/register?aff=5yyF) | Choose **中转站 A** or **中转站 B**. Enter the relay’s key and Base URL, then select the API protocol it specifies. |
| PDF recognition and figure detection | [MinerU documentation](https://mineru.net/apiManage/docs) | Enter the MinerU API Token. Once enabled, eligible tasks upload the **original PDF**. Make sure you can share it first. |

The author may receive a reward if you sign up through a referral link. Before using a relay, check its pricing, privacy terms and model sources. Test a few sample questions with a small budget. MathBank cannot guarantee third-party service availability or data protection.

[API setup](https://mathbank.pages.dev/api) · [Model selection](https://mathbank.pages.dev/models)

## Import and search

Try the [three-question Word sample](https://mathbank.pages.dev/start#sample) in **导入中心** (import center) to see how a paper becomes a set of searchable questions.

Under **系统设置 → API 接口设置**, select **试卷智能拆解模型** for papers and **默认公式识图模型** for screenshots. Choose a model that accepts images for OCR and redrawing from a reference image.

| Source | How to import |
| --- | --- |
| Screenshot | Paste it into the question editor. Check the formulas and figure placement. Enable TikZ if you want to redraw a diagram. |
| Word `.docx` | Import directly without Word or MathType. Check complex equations, tables and question numbers against the original. |
| PDF | Start with 1–3 pages containing complete questions. Use **智能图文提取** for illustrated papers. With **文字优先** or **全页识图**, add figures manually. |
| LaTeX or Markdown | Import a `.tex` or `.md` file. Keep figure filenames consistent with the TeX source. Check where each Markdown question starts and ends. |

Before saving, check each **question, answer choice, figure and solution**. Retry missing PDF pages in the current tab. Save reviewed questions before refreshing or restarting. After a disconnection, check the original task before resubmitting.

Word imports and the PDF **智能图文提取** mode enable **自动核对疑点** by default. MathBank keeps questions and printed solutions that it can match to the source. AI checks flagged equations against the original pages, reviews suspect PDF crops and can complete missing textbook placements. A separate visual check must pass before a correction replaces the question text. Expand **提取说明与原文对照** for remaining issues. These checks may incur additional model calls. You still decide which questions to save.

**Word picture choices.** Import the original `.docx` without ungrouping its pictures. MathBank orders four grouped pictures with separate A–D labels by their positions on the page. For a single composite picture, it looks for clear gaps and checks the labels, including letters printed below or to the left of each panel. If panels share axes, touch or have ambiguous ordering, check the full picture and **提取说明与原文对照** against the original. Splitting runs locally without additional model requests.

**PDF picture choices.** Select **智能图文提取**. When a single anchored figure contains four options, MathBank checks the A–D labels and clear gaps, then crops each panel from the original page. Shared axes, joined diagrams or conflicting labels need a check against the original. Text-first and forced OCR modes still use manual figure placement. Splitting runs locally. Repeated point names in the body followed by empty option labels can trigger the existing regional or page OCR step.

**Insert SVG directly.** Select a file under **题目配图 / 插图** for the question or **图片答案** for the solution. You can also drop or paste a file into either editor, or paste a complete `<svg>…</svg>` drawing. After **已插入 SVG** appears, the `.png` path carries the vector drawing. Word embeds an SVG with a PNG preview. PDF keeps vector paths. If the clipboard contains only a screenshot, use the original SVG file. Use simple drawings up to 768 KiB. For complex artwork, convert text, styles and effects to paths and remove scripts, external links and embedded bitmaps.

**Vector figures.** Import Word directly, or use **智能图文提取** or manual cropping from the original PDF. MathBank can preserve simple SVG, WMF and EMF line drawings and selected grouped Word shapes. Browser previews and Word, PDF and LaTeX exports can use the vector drawing alongside a PNG fallback. Common figures need no extra software. An existing LibreOffice installation can help with more complex Word drawings. Scans stay raster images. Check dashed lines, point labels, subscripts and crop boundaries before saving. Replace missing figures from the original.

For a teacher edition, select both question and solution pages. When reading consecutive pages from the start, MathBank checks section counts against the numbered questions and answer key. It can classify matched transcripts without regenerating long solutions. Review choices that span pages, multiple blanks and alternative solutions. Expand **提取说明与原文对照** to see elapsed times for recognition, splitting and classification, and page review. On some text-based PDFs, MathBank checks the original glyphs, fraction bars and table cells and lists the pages it corrected. Inspect complex formulas, scans and uncertain figure positions against the original. The web importer can extract independent PDF drawings and keep each figure with its question or solution. With **自动核对疑点** enabled, it checks the actual crops against the pages for labels and placement. This can incur additional vision requests. Check question numbers and figure order when solutions span pages.

For assistant intake, select the original PDF in MathBank. The updated tool can return up to 12 consecutive pages per call, subject to a combined 4 MiB image limit. A batch referencing a PDF material ID may contain up to 25 questions within the 128 KiB message limit. Ask the assistant to preview each crop and check labels, subscripts and dashed lines before submitting for review or saving. MathBank keeps a validated vector drawing with its PNG preview. Clients that support SVG can also request an individual drawing. Reconnect the assistant after updating to start a new MCP process.

[Import and review guide](https://mathbank.pages.dev/import)

### Find saved questions

- **By number** — Enter `#123` for the question currently numbered 123. Display numbers can change as the library grows or questions are removed.
- **By keyword** — Combine rules under **筛选 → 添加条件**. For example, include questions containing “range” and exclude sources containing “mock exam”.
- **By teaching sequence** — Choose a chapter and filter by the main topic. MathBank tracks chapter placement separately for six Chinese textbook series (PEP A, PEP B, Jiangsu, Shanghai, Beijing Normal University and Hunan). Main and supporting topics carry across series.

## Build and export papers

**Classroom presentation.** Click **讲题** in question details or **整卷讲题** in Paper Studio. **全屏** shows the current lesson. Mark the question with the pen, then choose **答案分栏** to reveal the solution. Leaving full screen preserves the current question, answer visibility and annotations. Closing the lesson clears the temporary ink.

Choose questions manually in **智能组卷**, or use **AI 选题** to recommend questions from **your existing library**. Try “Choose three questions on the range of a quadratic function, from easy to hard. The class has not studied derivatives.” Check the questions and solutions, drag to reorder and adjust the answer space.

**Start the next question on a new page.** In **编辑卷面** (edit layout), hover over the preceding question and click **插入分页** (insert page break). The break comes after that question’s figures and answer space. It follows the question when you reorder it and is saved with the paper. Click **取消分页** to restore automatic pagination. For written questions, click **留白行数** and press Enter to add a blank line or Backspace to remove one.

| Goal | What to use |
| --- | --- |
| Edit in Word | **Word 导出** creates a student paper and a teacher copy with solutions. Editable equations use Pandoc. If prompted, install it on first export. Check for **公式待核对** (equation needs review). |
| Print a paper or answer sheet | Check pagination and figures in **PDF 预览** before downloading. The **19题高考卷** template can also generate an A3 answer sheet. |
| Keep the typesetting files | **LaTeX 打包** puts the source, figures and compiled PDFs in one ZIP. |

**Slow Word component download?** Choose GitHub or GH-Proxy (a third party) in the Pandoc dialog. Automatic mode checks local packages, then tries GitHub, SourceForge and GH-Proxy. Use **停止并换源** to stop a download and restart with another source. For offline installation, place the [official ZIP](https://github.com/jgm/pandoc/releases/tag/3.10.2) with the exact name shown in the dialog in `离线安装包` next to the launcher. Word export resumes after verification. **本次兼容导出** skips installation for this export and may produce equations that cannot be edited.

For a school mirror, set `MATHBANK_PANDOC_MIRROR` in the project's `.env` to an HTTPS base URL without credentials or a query string. Restart and choose **自定义镜像**. The installer appends `/version/filename`.

Under **智能组卷 → 试卷信息 → 答案导出方式**, choose **单独答案** for numbered solutions alone or **题目＋答案** (the default) for each question followed by its solution. Use **打印答案** to print or save a PDF in your browser, or **答案 PDF** to preview and download the XeLaTeX version. Your browser remembers the choice across papers, including when you reopen a saved paper. The same layout applies to teacher copies in Word and LaTeX packages. Student papers and blank answer sheets stay unchanged.

Web previews and new exam and solution PDFs use **STIX Two Math** by default. The web app bundles offline fonts and keeps KaTeX layout for stretchy delimiters and other special symbols. XeLaTeX uses the TeX distribution’s `stix2-otf` package. Line breaks can differ between the browser and the PDF.

**Word layout.** The title is 18 pt, the subject 14 pt, section headings 11 pt, and the subtitle and body 10.5 pt. Chinese uses Songti SC or SimSun. English text and numbers use Times New Roman. Word equations use STIX Two Math when detected on the exporting computer, with Cambria Math as the fallback. Written questions start with the number and points on a separate line, followed by a two-character first-line indent. Figures keep their proportions and use the paper’s size limits. Check page breaks before printing on a different computer, where fonts may be substituted.

**PDF preview, LaTeX packaging and TikZ compilation** require `xelatex` on your computer. Install [TeX Live](https://www.tug.org/texlive/) on Windows or [MacTeX](https://www.tug.org/mactex/) on macOS.

<details>
<summary>Share questions with a colleague</summary>

Filter and select questions under **系统设置 → 题库分享**, then export a ZIP. The recipient opens **导入分享包** to append the questions, figures, solutions and classifications to their library.

**Sharing imports skip individual duplicate checks.** MathBank recognizes an identical ZIP even after renaming. Confirming a repeat import adds every question again. Sharing ZIPs omit saved papers, settings and keys. Use a full backup to move the entire library.

</details>

## Backups and upgrades

**Create a full backup before upgrading or moving to a new computer.** Full backups exclude browser drafts, `.env` and API keys. Save your questions and papers first and keep a separate copy of your private settings.

### Create and restore a full backup

Open a terminal in the folder containing the launcher. Run the command for your installation. If you use external storage on macOS, [reconnect the drive and restore local copies](https://mathbank.pages.dev/backup#external-storage-local-backup) first.

| Installation | Backup command |
| --- | --- |
| Windows portable package (PowerShell) | `.\python\python.exe -m scripts.backup` |
| macOS after first launch | `./venv/bin/python -m scripts.backup` |
| Source with an active virtual environment | `python -m scripts.backup` |

When you see **完整备份已创建并验证** (backup created and verified), copy the corresponding ZIP from `data_backup/snapshots/` to a separate location. It contains the database, referenced images and custom metadata. The `questions_backup.json` sync export cannot restore a library on its own.

**Automatic backups keep up to 10 recovery points** within 30 days. The most recent seven calendar days get one incremental point each. Older weeks get up to three points in total, with verified standalone ZIPs taking priority. Manual full ZIPs, separate archives and database migration snapshots are managed independently.

The first scheduled capture or batch write of the day establishes the daily point. Imports from shared ZIPs and assistant submissions reuse that point, as do corrections and reversals. Saving an individual question does not trigger a backup. **Restoring the library rolls back all changes since that day's first backup.** Create a manual full backup before a specific operation if you need to preserve that exact state.

Incremental backups reuse unchanged SQLite pages, images and image index fragments. Weekly ZIPs are rebuilt from older daily points. Cleanup pauses if verification fails. A disconnected registered drive is checked when it returns. Keep the entire `data_backup/incremental/` directory together. A manifest alone cannot restore the library. This version reads both legacy and page-based recovery points.

<details>
<summary>Restore a backup, move to another computer or revert to an earlier version</summary>

Replace `python` with the interpreter for your installation from the backup table. Substitute the actual ZIP path. This command only verifies the backup.

```bash
python -m scripts.restore "data_backup/snapshots/mathbank-backup-TIMESTAMP.zip"
```

**Applying a restore replaces the current data.** Save any recent changes you want to keep, back up the destination library and shut down the service. Once verification succeeds, append `--apply --yes` to the same command to restore.

To revert, use the full backup taken before the upgrade with the matching version of MathBank. Snapshots made before database migrations contain only the database. They omit figures and custom metadata. [Migration and recovery guide](https://mathbank.pages.dev/backup#restore)

</details>

<details>
<summary>macOS · Back up a library that uses external storage</summary>

[External storage](https://mathbank.pages.dev/backup#external-storage-local) can move new figures and source documents to a separate drive. The database stays on the computer.

Connect the original drive and separately back up its files, the index in `.system_generated/tiered_storage/` and the original document records in `.system_generated/received_documents/`. Before disabling external storage or reverting MathBank, stop the service, connect the drive and run `./venv/bin/python -m scripts.tiered_storage disable`. Wait until all files have been restored locally and verified.

</details>

### Update a portable installation

Check **系统设置 → 版本更新** for releases. **After backing up, select 关闭题库 in the app and wait for the service to stop.** Extract the new ZIP into a separate folder. Keep the original installation and follow the steps for your system.

<details>
<summary>Windows · Set the old Python runtime aside before copying files</summary>

1. In the original folder, rename `python` to an unused name such as `python-before-upgrade`.
2. Copy everything inside the extracted folder into the original installation, replacing matching files. Keep the old runtime until you have verified the upgrade.

</details>

<details>
<summary>macOS · Copy in two passes with Finder to preserve uploaded images</summary>

Press `Command + Shift + .` in the new folder to show hidden files.

1. Copy everything except `static` from the new folder into the original installation.
2. Open both `static` folders. Copy everything except `uploads` from the new `static` into the original `static`. **Keep the original `static/uploads/` intact. Never replace the entire `static` folder.**

Alternatively, merge with `/usr/bin/ditto "new extracted folder" "original installation"`, using the new path first.

</details>

Relaunch from the original folder. In the same browser at the same address and port, check the version, your drafts and a question with a figure. The browser stores drafts and the question basket by address.

<details>
<summary>Python and Pillow versions and optional migration on macOS</summary>

**Mac users** can double-click `启动题库系统.command` without installing Python or uv. The launcher reuses a working `venv`. If it needs to create one, it first looks for a cached interpreter under `.system_generated/runtime/`. Otherwise it downloads [standalone CPython 3.15.3](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) for Apple silicon or Intel (about 25 MB) and verifies the download before extracting it. The system Python stays unchanged. Keep both folders when updating. New or changed dependencies may require internet access.

The Windows package includes Python 3.10. The [dependency list](requirements.txt) pins Pillow 12.3.0 on Python 3.10. That version has known image decoding vulnerabilities. Python 3.11 and later use Pillow 13.0.0.

The macOS launcher reuses an existing `venv`. To switch interpreters, confirm that the newer Python supports your Mac, save changes, create a full backup and stop the service. Keep the original folder, settings, images and `.system_generated/` in place.

1. Rename `venv` to an unused name such as `venv-before-python-upgrade`.
2. Create the new environment in the original folder. Replace the example path with the full path to the new interpreter.

```bash
"/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" -m venv venv
```

Double-click `启动题库系统.command` while online. When the service is ready, check both versions from the original folder.

```bash
./venv/bin/python -c 'import sys, PIL; print(sys.version, PIL.__version__)'
```

Confirm the intended Python version and Pillow 13.0.0, then check questions, images and drafts at the original browser address. If migration fails, stop the service, set the new environment aside for diagnosis and rename the old one back to `venv`. Reverting the environment leaves the database version unchanged.

</details>

## Run from source

MathBank defaults to Deep Sea Blue on first use and keeps existing color and dark mode preferences. In the bank, drafts, or Paper Studio, separate search terms with spaces. For example, `等比 通项` matches a question with one term in the stem and the other in the solution.

Click **编辑知识点** in question details or **选择知识点** on an import card to check the stem, change primary and supporting roles, inspect evidence, or undo a removal. On small screens, open **已选**. Click **完成**, then save the question or import the card.

Install Git, run the following commands, then double-click the launcher for your system. Stay online for initial setup. On macOS the launcher sets up Python automatically. Windows source installations and manual setup require standard CPython 3.10–3.15.

```bash
git clone https://github.com/JudgePeach/math-question-bank.git
cd math-question-bank
```

<details>
<summary>Start from the terminal, update the source and configure the server</summary>

In the project root, create a virtual environment and activate it. If you already have one, just activate it.

- In Windows Command Prompt, run `python -m venv venv`, then `venv\Scripts\activate.bat`.
- On macOS, run `source venv/bin/activate` to use the environment created by the launcher. To create one manually, run `python3 -m venv venv` first with a supported Python.

Install dependencies and start the server with the commands below. Open the default address <http://127.0.0.1:8000> in your browser.

```bash
python -m pip install -r requirements.txt
python -m scripts.serve
```

- **Updates** — Make a full backup and stop the service. Save your changes, run `git pull --ff-only`, reinstall dependencies and restart. For tests, use `requirements-dev.txt`.
- **Network access** — The default is loopback. Set `MATHBANK_HOST` and `MATHBANK_PORT` in `.env` to change the address. Anyone who can reach the service can read and edit the library. Use authentication on shared networks. The batch queue requires HTTPS or loopback.
- **Phone connections**. On macOS or Windows x64 open **系统设置 → 手机连接 → 开启手机连接**. This is off by default. Quit the former standalone Mac helper with ⌘Q first. Keep the same desktop account, project directory, phone app data and transport to reuse existing grants. A different computer needs pairing. A different project path needs a new grant.
  - On the same LAN, select a local address, click **局域网直连** and scan with MathBank Link for Android. For remote access choose **跨网连接** and join the same Tailscale network. On iPhone use the official Tailscale client and Safari. Leave the desktop server on loopback. Compare all six digits, approve the device and set **题库权限**. New devices start with sample access only. OCR needs separate permission and confirmation and may send images to a paid provider.
  - When macOS asks whether to allow incoming connections for `MathBankPrivateNode`, verify that you enabled the phone service and recognize the installation. Updating the desktop worker may trigger a new prompt. See [firewall and pairing guidance](mobile-link/首次连接与日常使用.md#mac-防火墙提示).
  - Phone previews show up to four lines. Tap **展开题目** for the full question, choices and figures, then **显示答案** to reveal the solution. Tapping the stem or **详情** opens the detail view with the solution visible. Under **组合筛选 → 添加条件**, combine up to eight include or exclude rules for all text, stems, solutions, teacher comments, sources or tags.
  - Once connected, Android Link 0.2.3 offers **连接设置 → 后台保持连接**. This is off by default. Allow notifications to keep the connection available when switching apps. Removing the task or disconnecting stops the service. Tap the route label to learn about direct and relayed connections.
  - Link 0.2.5 uses the larger inner display for list and detail, question and solution, two-question comparison, handwriting and live entry previews. On Android, tap **上下分栏** if a horizontal half-fold does not trigger the tabletop layout. Handwriting stays in memory for the current session. See the [foldable guide](mobile-link/试用说明.md#折叠屏内屏与悬停).
  - In Link 0.2.6, tap **关于** (About) at the top right to check the version and search for components, attributions and full license texts. Android supports this offline before pairing. The phone website lists only its own web dependencies.
  - Resume staged selections under **试卷记录 → 接续手机选题**. Keep the computer awake. Closing settings leaves the connection active. Check **随这份题库自动开启** to resume when MathBank starts. **关闭手机连接** also clears automatic startup and retains the pairings and grants.
  - Android is a separate app. For this source revision, [build the worker](mobile-link/README.md) before enabling it. See the [connection guide in Chinese](mobile-link/首次连接与日常使用.md).
- **Upload limits and timeouts** — See [.env.example](.env.example). A PDF can be up to 30 MiB and 80 pages by default. AI request timeouts default to 15 minutes for general tasks and 30 minutes for documents. Restart after changing settings.
- **Relays A and B** — Choose Chat Completions or Responses. Automatic detection uses Responses only when the URL ends in `/responses`. [Contribution by Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

</details>

<details>
<summary>Use AI assistants for search, paper assembly, intake and export, or search from the terminal</summary>

On the computer running MathBank, quit WorkBuddy, Antigravity, Codex, Claude Desktop or Claude Code. Open **系统设置 → AI 助手接入**, choose the client, click **一键配置**, then reopen the client. For Doubao Work, create a custom STDIO connector and copy the command and each argument into separate fields. Other local stdio clients can use the JSON snippet.

The setup page builds paths from the running Python interpreter and the current MathBank folder. After moving MathBank or switching computers, start it from the new location and update the saved client settings. If Windows has multiple Claude Desktop profiles, check the active file in the client and merge the entry manually.

**检测本机服务** checks the local service, tools, prompts and library access without writing questions. The 22 MCP tools and five prompt templates are available by default. Select a template in clients that support prompts, or pick a scenario and click **复制提问** on the setup page. Reconnect after upgrading so the client starts the updated process. If it still lists 15 or 19 tools, restart the assistant. Connect only trusted clients. To disconnect, click **移除配置** and restart the client. Remove manual connections in the client.

- **Plan a follow-up quiz**. Try “Use the question types and scores from my latest functions quiz. Avoid its questions and linked variants. Find replacements with answers, report sources and shortages, then stage the complete set for editing.” Open **试卷记录**, click **刷新记录**, choose a set under **助手选题** and click **载入选题**. An existing cart keeps its title and scores and receives only new questions. **保存试卷** creates a formal record and updates usage counts.
- **Review the current cart**. In **智能组卷 → 助手复核**, click **生成复核任务** and send the text from **复制复核任务** to your assistant. It can review the paper order, paper-specific wording, scores, difficulty, topics and duplicate clues. Each snapshot has an independent ID, valid for 24 hours and revocable at any time. Sharing does not save a formal paper.
- **Correct existing questions**. Try “Verify the answers to #12 and #34, then propose supported corrections without adding questions.” Under **系统设置 → AI 助手接入 → 原题校订**, compare the original and proposed values, select questions and click **应用所选**. Choose **撤回所选** to undo applied edits if the records have not changed since. Both actions share the daily library recovery point. Saved papers that reference the originals can be affected.
- **View stems and figures together**. Ask for three solid geometry questions with figures, omitting answers and reviews. One MCP call can return multiple question texts with actual images. The CLI still supports read-only batch searches, statistics and JSONL streaming.
- **Intake**. Send the material to the assistant and ask it to check duplicates and import, or to submit drafts only. Alternatively, open **导入中心 → AI 助手录入**, select a file and send the copied task to your assistant. Keep the local MathBank service running for preflight and final creation. Cards with malformed choices, missing fill-in markers, mismatched figure numbers, incomplete classifications or potential duplicates remain pending. Other cards can be imported immediately. Ask the assistant to resubmit only the corrected cards, or use **取回校对** to edit them yourself. Assistants can propose edits for teacher review. They cannot directly modify or delete existing questions.
- **Account usage**. The host assistant processes images, separates questions, solves and classifies them. Its sign-in method and plan determine usage and charges. This workflow does not call MathBank’s paid model APIs. The regular **开始解析** and in-app AI actions still use the configured providers. Cloud assistants may send selected materials, paper information, questions and images to their providers.
- **Export**. Try “Find three monotonicity questions in MathBank and export student and teacher Word copies.” Word, PDF, TeX and full archives are supported. The default is a student copy. Download files from **系统设置 → AI 助手接入 → 导出文件**. [MCP guide in Chinese](docs/AI_DATABASE_GUIDE.md#local-mcp)

The first command returns up to five questions containing “range” with solutions. The second reads details by the numbers shown in the app. Substitute numbers from your library.

```bash
python -m scripts.search_questions -q "range" -n 5 -a
python -m scripts.search_questions --seq-nums 12,34 --profile teaching --format json
```

The CLI reads the library directly. While the server is running, AI assistants can also query questions, topics and figures through the read-only `/api/agent/` endpoints. [Integration guide and examples](https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/AI_DATABASE_GUIDE.md)

</details>

## Backend module guide

[main.py](main.py) is the application entry point. The links below point to implementations in [mathbank/](mathbank/) and the launcher scripts. See [AGENTS.md](https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/AGENTS.md) for development conventions.

| Area | Source files by responsibility |
| --- | --- |
| Startup and settings | [Desktop launcher](scripts/local_launcher.py) · [Package sources and mirror validation](mathbank/download_sources.py) · [Mac wheel hashes](mathbank/resources/macos-wheels.txt) · [Foreground server](scripts/serve.py) · [Host and port](mathbank/server_config.py) · [Settings and version](mathbank/settings_api.py) |
| Workbench and AI | [Home](mathbank/workbench_api.py) · [Service lifecycle](mathbank/server_control.py) · [Settings](mathbank/settings_api.py) · [OCR](mathbank/ocr_api.py) · [Drawing](mathbank/tikz_api.py) · [Solutions and classification](mathbank/ai_question_api.py) |
| Question lifecycle | [Retrieval](mathbank/question_read_api.py) · [Batch reads](mathbank/question_reads.py) · [Numbering](mathbank/question_ranks.py) · [Duplicate checks](mathbank/question_duplicate_api.py) · [Duplicate index](mathbank/question_duplicate_service.py) · [Editing](mathbank/question_write_api.py) · [Image staging](mathbank/question_write_assets.py) · [Delete preview and commit](mathbank/question_delete_api.py) · [Curriculum](mathbank/curriculum_api.py) |
| Document processing | [Tasks](mathbank/document_task_api.py) · [Scheduling](mathbank/document_project_runtime.py) · [PDF ingestion](mathbank/document_pdf_worker.py) · [Word ingestion](mathbank/document_docx_worker.py) · [Text and queue](mathbank/document_text_api.py) · [TeX projects](mathbank/tex_project.py) · [Cropping](mathbank/document_crop_api.py) · [Figure anchors](mathbank/document_questions.py) |
| Paper selection | [Selection routes](mathbank/paper_selection_api.py) · [Blueprint](mathbank/paper_blueprint.py) · [Topic matching](mathbank/paper_topic_intent.py) · [Variants](mathbank/paper_variants.py) · [Variant evidence](mathbank/paper_variant_evidence.py) |
| Export and maintenance | [Export routes](mathbank/paper_export_api.py) · [Pandoc download and verification](mathbank/runtime_components.py) · [Prerequisites](mathbank/paper_prerequisites.py) · [PDF preview](mathbank/paper_pdf_preview.py) · [Sharing and receipts](mathbank/library_transfer_api.py) · [Maintenance](mathbank/library_maintenance.py) |
| Mobile access | [Local settings](mathbank/mobile_settings_api.py) · [Worker lifecycle and private pipes](mathbank/mobile_runtime.py) · [Component checks](mathbank/mobile_components.py) · [Receipts and drafts](mathbank/mobile_link.py) · [Bounded library operations](mathbank/mobile_library.py) · [Transport and Android client](mobile-link/README.md) · [Worker build](scripts/build_mobile_link.py) |
| Questions and curriculum | [Data model](mathbank/database.py) · [Editor image uploads](mathbank/workbench_api.py) · [Textbook outlines](mathbank/curriculums.py) · [Topics](mathbank/knowledge_points.py) · [Keywords and numbers](mathbank/question_search.py) · [Chinese and formula search index](mathbank/question_search_index.py) · [Filters](mathbank/question_queries.py) · [Deletion preview and confirmation](mathbank/question_delete_api.py) |
| Paper import | [Task storage](mathbank/document_task_store.py) · [PDF extraction](mathbank/pdf_inspector_helper.py) · [Teacher edition numbering and answer keys](mathbank/pdf_exam_structure.py) · [Shared document integrity checks](mathbank/import_integrity.py) · [PDF recheck planning](mathbank/pdf_review_plan.py) · [Check compact keys against numbered solutions](mathbank/pdf_answer_pairs.py) · [Printed glyph checks](mathbank/pdf_transcript_alignment.py) · [Fraction layout and signs](mathbank/pdf_fraction_alignment.py) · [Table cells](mathbank/pdf_table_evidence.py) · [Printed step scores](mathbank/pdf_score_evidence.py) · [Classification evidence](mathbank/pdf_metadata_transport.py) · [Word extraction](mathbank/docx_helper.py) · [Picture panel detection](mathbank/picture_choices.py) · [PDF picture choices](mathbank/pdf_picture_choices.py) · [Word picture choices](mathbank/docx_picture_choices.py) · [Word drawings](mathbank/docx_vectors.py) · [WMF/EMF lines](mathbank/word_metafile.py) · [Vector assets and export](mathbank/vector_figures.py) · [Equation conversion](mathbank/omml_helper.py) · [Question splitting](mathbank/paper_parse.py) · [Inline Word glyphs](mathbank/docx_inline_symbols.py) · [Equation checks](mathbank/import_formula_review.py) · [PDF crop review](mathbank/pdf_import_figures.py) · [Textbook placement](mathbank/document_classification.py) |
| Models and integrations | [Providers and models](mathbank/ai_providers.py) · [Responses adapter](mathbank/ai_responses.py) · [Figure review](mathbank/ocr_figure_review.py) · [Read-only API](mathbank/agent_api.py) · [Library queries](mathbank/agent_reads.py) |
| Local MCP | [Entry point](scripts/mathbank_mcp.py) · [stdio protocol](mathbank/mcp_server.py) · [Tool dispatch](mathbank/mcp_tools.py) · [Prompt templates](mathbank/mcp_prompts.py) · [Client configuration](mathbank/mcp_config.py) · [Setup and checks](mathbank/mcp_setup_api.py) |
| Assistant paper assembly | [History and quota matching](mathbank/mcp_papers.py) · [Selection checks and drafts](mathbank/mcp_paper_drafts.py) · [Paper usage filters](mathbank/agent_selection.py) |
| Assistant review and corrections | [Cart snapshots](mathbank/mcp_cart.py) · [Proposals and receipts](mathbank/mcp_corrections.py) · [Local teacher approval and undo](mathbank/mcp_review_api.py) |
| Assistant intake and export | [Material and crops](mathbank/mcp_materials.py) · [Proposals](mathbank/mcp_intake.py) · [Card format checks](mathbank/mcp_question_format.py) · [Workspace files](mathbank/mcp_workspace.py) · [Browser handoff](mathbank/mcp_workspace_api.py) · [Local import client](mathbank/mcp_commit_client.py) · [Preflight and transaction](mathbank/mcp_import_api.py) · [Paper generation](mathbank/mcp_export.py) |
| Paper assembly and export | [Saved papers](mathbank/paper_api.py) · [Printed numbering](mathbank/question_types.py) · [AI selection](mathbank/paper_selection_ai.py) · [Paper validation and spacing](mathbank/paper_layout.py) · [PDF and LaTeX](mathbank/paper_helper.py) · [Web math font build](scripts/build_math_fonts.py) · [Word](mathbank/word_export_helper.py) |
| Data management | [Backup and restore](mathbank/backup.py) · [Automatic backups](mathbank/automatic_backup.py) · [Incremental backups](mathbank/incremental_backup.py) · [SQLite pages and image index](mathbank/incremental_format.py) · [Retention](mathbank/backup_retention.py) · [Migrations](mathbank/db_migrations.py) · [Sharing](mathbank/library_transfer.py) · [External storage](mathbank/tiered_storage.py) |

## Community and license

[Troubleshooting](https://mathbank.pages.dev/troubleshooting) · [Report an issue](https://github.com/JudgePeach/math-question-bank/issues) · [GNU AGPLv3](LICENSE)

See the [third-party notices index](static/lib/THIRD-PARTY-NOTICES.txt), [TeX sources](templates/exam-zh/THIRD-PARTY-SOURCES.txt) and [separate content provenance](mathbank/resources/content_sources.json). Keep upstream notices and provide corresponding source as applicable when distributing builds. The [Tailscale service terms](https://tailscale.com/terms) apply separately to hosted connections.

### MathBank QQ group

Scan the QR code with the QQ mobile app or search for group **`1107557945`** to join.

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/images/qq-user-group.jpg">
    <img src="docs/images/qq-user-group.jpg" alt="QR code for MathBank QQ group 1107557945" width="320">
  </a>
</p>

### Support MathBank

If MathBank saves you time preparing lessons, you can scan the code below with WeChat to support the project. Thank you!

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/main/docs/images/wechat-appreciation.jpg">
    <img src="docs/images/wechat-appreciation.jpg" alt="WeChat appreciation code for JudgePeach" width="360">
  </a>
</p>
