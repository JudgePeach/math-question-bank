# MathBank · A local math question bank and exam paper editor

> [!TIP]
> **MathBank website and user guide · Recommended for first-time users**　<https://mathbank.pages.dev/>
>
> Open the illustrated guide to install MathBank, then try importing the three sample questions and building a quiz.

MathBank helps secondary school math teachers turn past papers into a searchable question bank. Choose questions by chapter, topic and difficulty, arrange them on A4 pages, leave space for answers and export to PDF, Word or LaTeX.

Your library stays on your computer. **You can enter questions, search and assemble papers without an API key or a LaTeX installation.**

[中文](README.md) · [Get started](#get-started) · [Video demo](https://github.com/user-attachments/assets/46834cbd-3499-4c06-9d8e-c81bdc10a0a7) · [Import and search](#import-and-search) · [Build and export papers](#build-and-export-papers) · [Backups and upgrades](#backups-and-upgrades) · [Run from source](#run-from-source) · [Backend module guide](#backend-module-guide)

## Get started

For a first installation, download the [V3.1.1 release](https://github.com/JudgePeach/math-question-bank/releases/tag/V3.1.1) ZIP for your system, **extract the entire archive**, then double-click the launcher. If you already have a library, follow [Backups and upgrades](#backups-and-upgrades) first.

| Download | Requirements | Launcher |
| --- | --- | --- |
| [Windows 10/11 x64](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-Windows-x64.zip) | Python and the VC++ runtime are included. | `启动题库系统.bat` |
| [macOS](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-macOS.zip) | For V3.1.1, use [Python 3.14](https://www.python.org/downloads/macos/) or keep an existing 3.10–3.14 installation. Stay online for initial setup and repairs. | `启动题库系统.command` |

> **Mac can’t verify the developer on first launch?** If the launcher came from the official download above and hasn’t been modified, go to **System Settings → Privacy & Security**. Scroll down to the message about `启动题库系统.command`, click **Open Anyway**, then click **Open** to confirm. [Apple’s instructions](https://support.apple.com/en-us/102445)

The launcher opens your browser. Look for **题库就绪** (library ready). [Troubleshoot startup](https://mathbank.pages.dev/troubleshooting#launch-failed)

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

The screenshot shows MathBank V3.1.1 with the Deep Sea Blue theme (深海蓝) and sample questions. [View the dashboard](docs/images/screenshot1.png)

## Import and search

Try the [three-question Word sample](https://mathbank.pages.dev/start#sample) in **导入中心** (import center) to see how a paper becomes a set of searchable questions.

**Automatic question splitting, screenshot recognition and AI solutions send relevant text or images to the selected provider and may incur charges.**

Enter your API key under **系统设置 → API 接口设置**. Select **试卷智能拆解模型** for papers and **默认公式识图模型** for screenshots. Choose a model that accepts images for OCR and redrawing from a reference image.

| Source | How to import |
| --- | --- |
| Screenshot | Paste it into the question editor. Check the formulas and figure placement. Enable TikZ if you want to redraw a diagram. |
| Word `.docx` | Import directly without Word or MathType. Check complex equations, tables and question numbers against the original. |
| PDF | Start with 1–3 pages containing complete questions. Use **智能图文提取** for illustrated papers. With **文字优先** or **全页识图**, add figures manually. |
| LaTeX or Markdown | Import a `.tex` or `.md` file. Keep figure filenames consistent with the TeX source. Check where each Markdown question starts and ends. |

Before saving, check each **question, answer choice, figure and solution**. Retry missing PDF pages in the current tab. Save reviewed questions before refreshing or restarting. After a disconnection, check the original task before resubmitting.

[API setup](https://mathbank.pages.dev/api) · [Model selection](https://mathbank.pages.dev/models) · [Import and review guide](https://mathbank.pages.dev/import)

<details>
<summary>Optional providers, costs and data sharing</summary>

- Options include [DeepSeek](https://platform.deepseek.com/), [SiliconFlow](https://cloud.siliconflow.cn/i/hkgjSWrg) and [Alibaba Cloud Model Studio](https://bailian.console.aliyun.com/). Test a few questions to check output and usage.
- If you enable [MinerU](https://mineru.net/apiManage/docs) for PDF recognition or figure detection, eligible tasks send the **original PDF** to MinerU. Check that you can share the file first.
- [RightCodes](https://www.rightapi.ai/register?aff=f7656b31) and [PackyAPI](https://www.packyapi.com/register?aff=5yyF) are referral links for third-party relays. Review their fees, privacy terms and model sourcing. MathBank cannot guarantee service quality or data protection.

</details>

### Find saved questions

- **By number** — Enter `#123` for the question currently numbered 123. Display numbers can change as the library grows or questions are removed.
- **By keyword** — Combine rules under **筛选 → 添加条件**. For example, include questions containing “range” and exclude sources containing “mock exam”.
- **By teaching sequence** — Choose a chapter and filter by the main topic. MathBank tracks chapter placement separately for six Chinese textbook series (PEP A, PEP B, Jiangsu, Shanghai, Beijing Normal University and Hunan). Main and supporting topics carry across series.

## Build and export papers

Choose questions manually in **智能组卷**, or use **AI 选题** to recommend questions from **your existing library**. Try “Choose three questions on the range of a quadratic function, from easy to hard. The class has not studied derivatives.” Check the questions and solutions, drag to reorder and adjust the answer space.

| Goal | What to use |
| --- | --- |
| Edit in Word | **Word 导出** creates a student paper and a teacher copy with solutions. Editable equations use Pandoc. If prompted, install it on first export. Check for **公式待核对** (equation needs review). |
| Print a paper or answer sheet | Check pagination and figures in **PDF 预览** before downloading. The **19题高考卷** template can also generate an A3 answer sheet. |
| Keep the typesetting files | **LaTeX 打包** puts the source, figures and compiled PDFs in one ZIP. |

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

**Mac users running the source version** can double-click `启动题库系统.command` without installing Python or uv. The launcher reuses a working `venv`. If it needs to create one, it first looks for a cached interpreter under `.system_generated/runtime/`. Otherwise it downloads [standalone CPython 3.15.3](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) for Apple silicon or Intel (about 25 MB) and verifies the download before extracting it. The system Python stays unchanged. Keep both folders when updating. New or changed dependencies may require internet access.

**The V3.1.1 ZIP** still requires Python. If you already use [uv](https://docs.astral.sh/uv/concepts/python-versions/) and the newly extracted folder has no `venv`, run `uv venv --python 3.14 --seed venv` there, then double-click the launcher.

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

[GitHub main at `e3e839d`](https://github.com/JudgePeach/math-question-bank/tree/e3e839dd1dca0622dee470e208c3593d4dcc9e05) adds a batch queue for Word and PDF files, a preview of the effects of deleting a question, and browser printing for papers (**按卷面打印**) and solutions (**打印答案**). These additions came after the V3.1.1 packages. Browser printing can save a PDF without LaTeX.

The current source defaults to Deep Sea Blue on first use and keeps existing color and dark mode preferences. In the bank, drafts, or Paper Studio, separate search terms with spaces. For example, `等比 通项` matches a question with one term in the stem and the other in the solution.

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
- **Upload limits and timeouts** — See [.env.example](.env.example). A PDF can be up to 30 MiB and 80 pages by default. AI request timeouts default to 15 minutes for general tasks and 30 minutes for documents. Restart after changing settings.
- **Relays A and B** — Choose Chat Completions or Responses. Automatic detection uses Responses only when the URL ends in `/responses`. [Contribution by Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

</details>

<details>
<summary>Search from the terminal and give AI assistants read-only access</summary>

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
| Startup and settings | [Desktop launcher](scripts/local_launcher.py) · [Foreground server](scripts/serve.py) · [Host and port](mathbank/server_config.py) · [Settings and version](mathbank/settings_api.py) |
| Questions and curriculum | [Data model](mathbank/database.py) · [Textbook outlines](mathbank/curriculums.py) · [Topics](mathbank/knowledge_points.py) · [Keywords and numbers](mathbank/question_search.py) · [Filters](mathbank/question_queries.py) · [Deletion preview and confirmation](mathbank/question_delete_api.py) |
| Paper import | [Task storage](mathbank/document_task_store.py) · [PDF extraction](mathbank/pdf_inspector_helper.py) · [Word extraction](mathbank/docx_helper.py) · [Equation conversion](mathbank/omml_helper.py) · [Question splitting](mathbank/paper_parse.py) |
| Models and integrations | [Providers and models](mathbank/ai_providers.py) · [Responses adapter](mathbank/ai_responses.py) · [Figure review](mathbank/ocr_figure_review.py) · [Read-only API](mathbank/agent_api.py) · [Library queries](mathbank/agent_reads.py) |
| Paper assembly and export | [Saved papers](mathbank/paper_api.py) · [AI selection](mathbank/paper_selection_ai.py) · [Layout and answer space](mathbank/paper_layout.py) · [PDF and LaTeX](mathbank/paper_helper.py) · [Word](mathbank/word_export_helper.py) |
| Data management | [Backup and restore](mathbank/backup.py) · [Migrations](mathbank/db_migrations.py) · [Sharing](mathbank/library_transfer.py) · [External storage](mathbank/tiered_storage.py) |

## Community and license

[Troubleshooting](https://mathbank.pages.dev/troubleshooting) · [Report an issue](https://github.com/JudgePeach/math-question-bank/issues) · [GNU AGPLv3](LICENSE)

### MathBank QQ group

Scan the QR code with the QQ mobile app or search for group **`1107557945`** to join.

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/images/qq-user-group.jpg">
    <img src="docs/images/qq-user-group.jpg" alt="QR code for MathBank QQ group 1107557945" width="320">
  </a>
</p>
