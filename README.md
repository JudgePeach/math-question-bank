# MathBank · 本地数学题库与组卷排版

> [!TIP]
> **题库介绍与使用指南（建议打开观看）**　<https://mathbank.pages.dev/>
>
> 跟着图文教程安装题库，再用网站提供的三题样卷练习导入和组卷。

MathBank 帮助中学数学教师把历年试卷整理成自己的题库。你可以按章节、知识点和难度选题，在 A4 卷面上调整题序和留白，再导出 PDF、Word 或 LaTeX。

题库保存在自己的电脑上。**手动录题、查题和组卷无需 API 密钥，也无需安装 LaTeX。**

[English](README_EN.md) · [下载与启动](#下载与启动) · [演示视频](https://github.com/user-attachments/assets/46834cbd-3499-4c06-9d8e-c81bdc10a0a7) · [导入与查题](#导入与查题) · [选题与导出](#选题与导出) · [备份与升级](#备份与升级) · [源码运行](#源码运行) · [后端模块索引](#后端模块索引)

## 下载与启动

首次使用请下载 [V3.1.1 正式版](https://github.com/JudgePeach/math-question-bank/releases/tag/V3.1.1) 对应的 ZIP，**完整解压**后双击启动器。已有题库请先看[备份与升级](#备份与升级)。

| 系统与下载 | 启动前准备 | 双击运行 |
| --- | --- | --- |
| [Windows 10/11 x64](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-Windows-x64.zip) | 已内置 Python 和 VC++ 运行库 | `启动题库系统.bat` |
| [macOS](https://github.com/JudgePeach/math-question-bank/releases/download/V3.1.1/MathBank-macOS.zip) | V3.1.1 推荐 [Python 3.14](https://www.python.org/downloads/macos/)，已有 3.10–3.14 可继续用。首次启动或修复环境时需联网 | `启动题库系统.command` |

> **Mac 首次打开时提示无法验证开发者？** 确认启动器来自上方的官方安装包且未经修改后，进入「系统设置 → 隐私与安全」（部分版本叫「隐私与安全性」）。向下找到 `启动题库系统.command`，点「仍要打开」，按提示确认打开。[查看 Apple 说明](https://support.apple.com/zh-cn/102445)

启动器会自动打开浏览器。看到「题库就绪」即可开始。[启动问题排查](https://mathbank.pages.dev/troubleshooting#launch-failed)

### 试着组一份函数小练

打开「题库管理 → 新建题目」，选择学段、章节和「解答题」。分别粘贴下面两行，检查公式预览后点「保存」。

| 输入框 | 可复制的示例 |
| --- | --- |
| 题干 | `已知函数 $f(x)=x^2-2x+3$，求它在区间 $[0,3]$ 上的值域。` |
| 答案与解析 | `由 $f(x)=(x-1)^2+2$，知最小值为 $f(1)=2$，最大值为 $f(3)=6$，故值域为 $[2,6]$。` |

1. 在「智能组卷 → 试卷信息」把模板设为「日常小练」，填写试卷标题。
2. 搜索 `值域`，在刚保存的题目旁点「加入试卷」，设置分值。
3. 在 A4 预览中调整答题留白，点「保存试卷」。下次可从「试卷记录」打开并继续编辑。

![题库管理中，左侧选中函数值域题，右侧显示题干、解析和教学思考](docs/images/screenshot2.png)

截图来自 MathBank V3.1.1，使用「深海蓝」配色和示例题目。[查看工作台首页](docs/images/screenshot1.png)

## 导入与查题

想把整份试卷拆成可检索的题目，可以先在「导入中心」试用[含三道题的 Word 样卷](https://mathbank.pages.dev/start#sample)。

**自动拆题、截图识别和 AI 解题会把相关题文或图片发给所选服务，可能产生费用。**

在「系统设置 → API 接口设置」填写密钥，为整卷导入选择「试卷智能拆解模型」，为截图选择「默认公式识图模型」。识图和带图重绘需要支持图片输入的模型。

| 材料 | 建议做法 |
| --- | --- |
| 单题截图 | 在题目编辑页粘贴截图，核对公式和插图位置。需要重绘几何图时再开 TikZ。 |
| Word `.docx` | 直接导入，无需安装 Word 或 MathType。对照原卷检查复杂公式、表格和题号。 |
| PDF | 先选含完整题目的 1–3 页。带图试卷用「智能图文提取」，选「文字优先」或「全页识图」时需手动补图。 |
| LaTeX 或 Markdown | 导入 `.tex` 或 `.md`。TeX 配图请保留源码引用的文件名。Markdown 拆题后尤其要检查题目边界。 |

入库前逐题核对**题干、选项、配图和答案**。PDF 缺页可在当前页面补做，刷新或重启前请先保存已核对的题目。断线后先查询原任务，避免重复提交。

[配置 API](https://mathbank.pages.dev/api) · [按任务选模型](https://mathbank.pages.dev/models) · [导入与校对详解](https://mathbank.pages.dev/import)

<details>
<summary>可选服务、费用与数据范围</summary>

- 可使用 [DeepSeek](https://platform.deepseek.com/)、[硅基流动](https://cloud.siliconflow.cn/i/hkgjSWrg) 或[阿里云百炼](https://bailian.console.aliyun.com/)等服务。先用少量样题检查结果和用量。
- 选择 [MinerU](https://mineru.net/apiManage/docs) 做 PDF 识别或配图定位时，符合条件的任务会提交**原 PDF 文件**。请先确认文件适合外发。
- [RightCodes](https://www.rightapi.ai/register?aff=f7656b31) 和 [PackyAPI](https://www.packyapi.com/register?aff=5yyF) 为第三方中转站邀请链接。使用前请自行评估计费、隐私和模型来源，项目不保证其服务质量或数据安全。

</details>

### 找回已入库的题

- **按题号查找**时，输入 `#123` 可定位当前第 123 题。增删题目后显示题号可能变化。
- **按关键词筛选**时，在「筛选 → 添加条件」中指定搜索范围。例如题干包含「值域」，同时排除来源含「模拟」的题。
- **按教学进度选题**时，先选教材章节，再筛主要考点。人教 A 版、人教 B 版、苏教版、沪教版、北师大版和湘教版各自保留章节定位，主辅知识点跨教材共用。

## 选题与导出

在「智能组卷」中手动选题，或让「AI 选题」从**已有题库**中推荐。例如输入「选 3 道二次函数值域题，由易到难，学生尚未学习导数」。核对题目和解法后，拖动调整顺序，给解答题留出作答空间。

| 用途 | 操作与依赖 |
| --- | --- |
| 继续在 Word 中修改 | 点「Word 导出」，获得学生版和含解析的教师版。可编辑公式需要 Pandoc，首次导出时可按提示安装。导出后检查「公式待核对」标记。 |
| 打印试卷或答题卡 | 用「PDF 预览」核对实际分页与配图，再下载打印。「19题高考卷」模板还可生成 A3 答题卡。 |
| 保留排版源码 | 「LaTeX 打包」将源码、配图和编译好的 PDF 放在同一个 ZIP 中。 |

**PDF 预览、LaTeX 打包和 TikZ 编译**都需要本机能运行 `xelatex`。Windows 可安装 [TeX Live](https://www.tug.org/texlive/)，macOS 可安装 [MacTeX](https://www.tug.org/mactex/)。

<details>
<summary>如何把题目和配图分享给同事</summary>

在「系统设置 → 题库分享」筛选并勾选题目，导出 ZIP。接收方从「导入分享包」选择该文件，题目、配图、解析和分类会追加到现有题库。

**分享导入跳过逐题查重。** 同一份 ZIP 改名后仍会提示重复，确认再次导入会把包内题目再新增一遍。分享包不含已保存的试卷、系统设置或密钥，无法替代完整备份。

</details>

## 备份与升级

**升级或换电脑前，请先创建完整备份。** 浏览器草稿、`.env` 和 API 密钥不在完整备份中。请先保存题目和试卷，另行保管个人配置。

### 创建与恢复完整备份

在启动器所在的文件夹打开终端，运行与系统对应的命令。已启用外置存储的 Mac 请先[连接原盘并恢复本机副本](https://mathbank.pages.dev/backup#external-storage-local-backup)。

| 环境 | 备份命令 |
| --- | --- |
| Windows 便携包（PowerShell） | `.\python\python.exe -m scripts.backup` |
| macOS（已启动过一次） | `./venv/bin/python -m scripts.backup` |
| 源码（已激活虚拟环境） | `python -m scripts.backup` |

看到「完整备份已创建并验证」后，将 `data_backup/snapshots/` 中对应的 ZIP 另存一份。它包含数据库、题目引用的图片和自定义元数据。`questions_backup.json` 仅供同步，无法单独恢复题库。

<details>
<summary>恢复备份、换机或退回旧版</summary>

下面的命令只做校验。请将 `python` 换成上表中 `-m` 前的部分，并填入实际 ZIP 路径。

```bash
python -m scripts.restore "data_backup/snapshots/mathbank-backup-时间戳.zip"
```

**实际恢复会覆盖当前数据。** 先保存近期修改，备份目标题库并正常关闭服务。确认校验通过后，在同一条命令末尾追加 `--apply --yes` 执行恢复。

退回旧版时，使用升级前的完整备份和对应版本的程序。数据库迁移前的自动快照只含数据库，缺少配图和自定义元数据。[换机与恢复说明](https://mathbank.pages.dev/backup#restore)

</details>

<details>
<summary>macOS · 使用外置资料盘时如何备份</summary>

[外置存储](https://mathbank.pages.dev/backup#external-storage-local)可将新增配图和原文档转存到外盘，主数据库留在电脑上。

备份时请连接原盘，另存外置资料、`.system_generated/tiered_storage/` 索引和 `.system_generated/received_documents/` 原件记录。停用或回退程序前，先关闭题库并连接原盘，执行 `./venv/bin/python -m scripts.tiered_storage disable`，等待资料恢复到本机并通过校验。

</details>

### 更新便携包

在「系统设置 → 版本更新」检查新版。备份完成后，**在网页上点「关闭题库」，等服务停止**。把新版 ZIP 解压到新文件夹，保留原目录，再按系统展开对应步骤。

<details>
<summary>Windows · 先备份旧的 Python 环境，再复制新版文件</summary>

1. 将原目录的 `python` 文件夹改为未占用的名称，如 `python-before-upgrade`。
2. 把新版文件夹内的全部内容复制到原目录，覆盖同名文件。确认升级成功后再清理旧运行环境。

</details>

<details>
<summary>macOS · 用 Finder 分两次复制，保留原有图片</summary>

在新版目录按 `Command + Shift + .` 显示隐藏文件。

1. 把新版目录里除 `static` 以外的内容复制到原题库目录。
2. 打开两边的 `static` 文件夹，把新版 `static` 中除 `uploads` 以外的内容复制到原来的 `static` 里。**保留原有的 `static/uploads/`，不要替换整个 `static` 文件夹。**

也可以在终端用 `/usr/bin/ditto "新版解压目录" "原题库目录"` 合并，注意新版路径在前。

</details>

从原目录重新启动，用原浏览器和原网址（含端口）核对版本、草稿及一道带图题。浏览器草稿和选题篮按访问地址保存。

<details>
<summary>Python 与 Pillow 版本，以及 macOS 可选迁移</summary>

**从源码启动 Mac 版**，双击 `启动题库系统.command` 即可，无需先安装 Python 或 uv。启动器优先复用可用的 `venv`。需要新建时，先查找 `.system_generated/runtime/` 内的专用解释器。若本地没有可用副本，再根据 Apple 芯片或 Intel 下载约 25 MB 的[独立 Python 3.15.3](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215)，校验通过后解压。系统 Python 保持原样。更新时请保留这两个目录。首次安装或依赖变化时可能需要联网。

**V3.1.1 下载包**仍需准备 Python。如果已安装 [uv](https://docs.astral.sh/uv/concepts/python-versions/)，且新解压的题库目录没有 `venv`，可在该目录执行 `uv venv --python 3.14 --seed venv`，再双击启动器。

Windows 便携包内置 Python 3.10。按[依赖清单](requirements.txt)，Python 3.10 使用 Pillow 12.3.0，仍有已知的图片解码安全问题。Python 3.11 及以上使用 Pillow 13.0.0。

macOS 启动器优先复用现有 `venv`。如需切换 Python，先确认新版支持当前系统，保存编辑、完成备份并正常关闭题库。保留原目录、配置、图片和 `.system_generated/`。

1. 将 `venv` 改成未占用的备份名，如 `venv-before-python-upgrade`。
2. 在原目录用新解释器的完整路径创建环境。请把下面的示例路径换成实际安装路径。

```bash
"/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" -m venv venv
```

联网双击 `启动题库系统.command`，就绪后在原目录检查 Python 和 Pillow 版本。

```bash
./venv/bin/python -c 'import sys, PIL; print(sys.version, PIL.__version__)'
```

确认 Python 为所选版本、Pillow 为 13.0.0，再用原浏览器和原网址核对题目、图片和草稿。迁移失败时先关闭题库，另存新环境供排查，将旧环境恢复为 `venv`。回退 Python 环境不会回退数据库。

</details>

## 源码运行

[GitHub 主分支（`e3e839d`）](https://github.com/JudgePeach/math-question-bank/tree/e3e839dd1dca0622dee470e208c3593d4dcc9e05) 比 V3.1.1 便携包多了 Word 与 PDF 批量导入、删题影响预览，以及「按卷面打印」和「打印答案」。浏览器打印可直接另存为 PDF，无需 LaTeX。

当前源码首次打开时默认使用深海蓝，已选主题和明暗偏好会保留。题库、草稿箱和组卷搜索框支持空格组合关键词，例如 `等比 通项`，两个词可以分别出现在题干和解析里。

在题目详情点「编辑知识点」，或在导入题卡点「选择知识点」，可以对照题干修改主辅、查看依据和撤销移除。窄屏点「已选」切换到标注清单。点「完成」收起面板后，再保存题目或导入题卡。

准备 Git，运行以下命令后双击对应系统的启动器。首次安装请保持联网。Mac 启动器自动准备 Python。Windows 源码安装或手动创建环境时，请使用标准版 Python 3.10–3.15。

```bash
git clone https://github.com/JudgePeach/math-question-bank.git
cd math-question-bank
```

<details>
<summary>命令行启动、更新与配置</summary>

在项目根目录创建并激活虚拟环境。已有环境只需激活。

- Windows 命令提示符中先运行 `python -m venv venv`，再运行 `venv\Scripts\activate.bat`。
- macOS 用启动器创建过环境后，执行 `source venv/bin/activate` 即可。手动创建时，先用兼容的 Python 执行 `python3 -m venv venv`。

安装依赖并启动服务后，在浏览器打开默认地址 <http://127.0.0.1:8000>。

```bash
python -m pip install -r requirements.txt
python -m scripts.serve
```

- **更新源码**前先做完整备份并停服。保留自己的修改，执行 `git pull --ff-only`，重新安装依赖后启动。运行测试时改用 `requirements-dev.txt`。
- **监听地址**默认仅限本机。可在 `.env` 设置 `MATHBANK_HOST` 和 `MATHBANK_PORT`。局域网内能访问服务的人都可以读写题库，共享网络应配置身份验证。批量导入队列需使用 HTTPS 或本机回环地址。
- **上传限制与超时**可参照 [.env.example](.env.example) 调整。默认 PDF 上限为 30 MiB、80 页，普通 AI 请求等待 15 分钟，文档请求等待 30 分钟。修改后重启生效。
- **中转站 A/B** 支持 Chat Completions 和 Responses。「按地址识别」仅在地址以 `/responses` 结尾时选择 Responses。[相关贡献 · Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

</details>

<details>
<summary>命令行查题与 AI 助手只读接入</summary>

第一条命令最多返回 5 道包含「值域」的题及其解析。第二条按网页题号读取详情。请换成实际题号。

```bash
python -m scripts.search_questions -q "值域" -n 5 -a
python -m scripts.search_questions --seq-nums 12,34 --profile teaching --format json
```

命令行可直接读库。服务运行时，AI 助手也可通过 `/api/agent/` 只读查询题目、知识点和配图。[接入指南与参数示例](https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/AI_DATABASE_GUIDE.md)

</details>

## 后端模块索引

[main.py](main.py) 是应用入口。按功能查找 [mathbank/](mathbank/) 中的实现，开发约定见 [AGENTS.md](https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/AGENTS.md)。

| 功能 | 源码入口 |
| --- | --- |
| 启动与设置 | [桌面启动器](scripts/local_launcher.py) · [前台服务](scripts/serve.py) · [监听配置](mathbank/server_config.py) · [系统设置与版本](mathbank/settings_api.py) |
| 题库与教材 | [数据模型](mathbank/database.py) · [教材目录](mathbank/curriculums.py) · [知识点](mathbank/knowledge_points.py) · [关键词与题号](mathbank/question_search.py) · [组合筛选](mathbank/question_queries.py) · [删除预览与确认](mathbank/question_delete_api.py) |
| 试卷导入 | [文档任务](mathbank/document_task_store.py) · [PDF 提取](mathbank/pdf_inspector_helper.py) · [Word 提取](mathbank/docx_helper.py) · [公式转换](mathbank/omml_helper.py) · [拆题](mathbank/paper_parse.py) |
| 模型与接入 | [供应商与模型](mathbank/ai_providers.py) · [Responses 适配](mathbank/ai_responses.py) · [配图核验](mathbank/ocr_figure_review.py) · [只读接口](mathbank/agent_api.py) · [题库读取](mathbank/agent_reads.py) |
| 组卷与导出 | [试卷记录](mathbank/paper_api.py) · [AI 选题](mathbank/paper_selection_ai.py) · [卷面与留白](mathbank/paper_layout.py) · [PDF 与 LaTeX](mathbank/paper_helper.py) · [Word](mathbank/word_export_helper.py) |
| 数据维护 | [备份与恢复](mathbank/backup.py) · [结构迁移](mathbank/db_migrations.py) · [题库分享](mathbank/library_transfer.py) · [外置存储](mathbank/tiered_storage.py) |

## 交流与许可

[常见问题](https://mathbank.pages.dev/troubleshooting) · [反馈问题](https://github.com/JudgePeach/math-question-bank/issues) · [GNU AGPLv3](LICENSE)

### MathBank QQ 交流群

用手机 QQ 扫描下方二维码，或搜索群号 **`1107557945`** 加入交流群。

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/images/qq-user-group.jpg">
    <img src="docs/images/qq-user-group.jpg" alt="MathBank QQ 交流群二维码，群号 1107557945" width="320">
  </a>
</p>
