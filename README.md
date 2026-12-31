# MathBank · 本地数学题库与组卷排版

> [!TIP]
> **题库介绍与使用指南（建议打开观看）**　<https://mathbank.pages.dev/>
>
>

MathBank 帮助中学数学教师把历年试卷整理成自己的题库。你可以按章节、知识点和难度选题，在 A4 卷面上调整题序和留白，再导出 PDF、Word 或 LaTeX。

题库保存在自己的电脑上。**手动录题、查题和组卷无需 API 密钥，也无需安装 LaTeX。**

[English](README_EN.md) · [下载与启动](#下载与启动) · [演示视频](https://github.com/user-attachments/assets/46834cbd-3499-4c06-9d8e-c81bdc10a0a7) · [API 服务与中转站](#api-服务与中转站) · [导入与查题](#导入与查题) · [选题与导出](#选题与导出) · [备份与升级](#备份与升级) · [源码运行](#源码运行) · [后端模块索引](#后端模块索引)

**MathBank 4.0.0** 在「系统设置 → AI 助手接入」连接支持 MCP 的本机助手，试问“从 MathBank 找一道带图的二次函数题，给我题号和出处”。要在手机查题，打开「系统设置 → 手机连接」，选择局域网直连或跨网连接，配对后单独授予题库权限。详见[助手接入与使用](docs/AI_DATABASE_GUIDE.md#local-mcp)和[手机连接步骤](mobile-link/首次连接与日常使用.md)。

## 下载与启动

首次使用请下载 [最新正式版](https://github.com/JudgePeach/math-question-bank/releases/latest) 对应的 ZIP，**完整解压**后双击启动器。已有题库请先看[备份与升级](#备份与升级)。

| 系统与下载 | 启动前准备 | 双击运行 |
| --- | --- | --- |
| [Windows 10/11 x64](https://github.com/JudgePeach/math-question-bank/releases/latest/download/MathBank-Windows-x64.zip) | 已内置 Python 和 VC++ 运行库 | `启动题库系统.bat` |
| [macOS](https://github.com/JudgePeach/math-question-bank/releases/latest/download/MathBank-macOS.zip) | 启动器自动准备独立 Python，首次安装可联网或使用离线包 | `启动题库系统.command` |

> **Mac 首次打开时提示无法验证开发者？** 确认启动器来自上方的官方安装包且未经修改后，进入「系统设置 → 隐私与安全」（部分版本叫「隐私与安全性」）。向下找到 `启动题库系统.command`，点「仍要打开」，按提示确认打开。[查看 Apple 说明](https://support.apple.com/zh-cn/102445)

启动器会自动打开浏览器。看到「题库就绪」即可开始。[启动问题排查](https://mathbank.pages.dev/troubleshooting#launch-failed)

**Mac 下载慢时**，看到「按回车手动选源」就按回车，再输入编号。等 5 秒会自动开始。Python 和依赖包分两步选择，已有可用环境时直接复用。Windows 便携包已内置两者。

<details>
<summary>下载源、自定义镜像与离线安装</summary>

- **Python** 优先读取本地安装包，再依次尝试 GitHub、npmmirror 和南京大学。自定义 HTTPS 镜像填写独立 Python 的下载根地址，程序追加 `/构建日期/文件名`。
- **Python 依赖** 优先尝试离线包。已有 pip 源或离线设置时沿用原配置，否则依次尝试 PyPI、阿里云和南京大学。手动还可选华为云、上海交大、清华或完整的 HTTPS 索引地址（通常以 `/simple/` 结尾）。手选只用该源，不修改全局 pip 配置。终端显示大文件的下载进度与速度，失败后可直接重选。
- **终端启动** 可提前指定 `MATHBANK_PYTHON_SOURCE`（`auto`、`github`、`npmmirror`、`nju`、`offline`）和 `MATHBANK_PYPI_SOURCE`（`auto`、`pypi`、`aliyun`、`huawei`、`sjtu`、`nju`、`tuna`、`offline`）。这两项也接受上述 HTTPS 地址。请在启动命令前设置，地址不要带账号、密码或查询参数。

离线安装时，在启动器旁新建 `离线安装包` 文件夹，放入与处理器匹配的 [Python 原包](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) 和对应的 `.whl` 文件，保留原名、无需解压。选 `cpython-3.15.3+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz`（Apple 芯片）或将其中的 `aarch64` 换为 `x86_64`（Intel）。如已有可用的 Python，只需准备与当前环境匹配的依赖。

在处理器架构、Python 版本和系统版本相同的联网 Mac 上，进入已装好同版题库的文件夹，运行下面的命令下载依赖。将准备好的文件夹复制到目标电脑，两步都选「离线安装包」即可只读本地文件。

```bash
./venv/bin/python -m pip download --only-binary=:all: --require-hashes -r mathbank/resources/macos-wheels.txt -c requirements.txt -d 离线安装包
```

</details>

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

截图使用「深海蓝」配色和示例题目。[查看工作台首页](docs/images/screenshot1.png)

## API 服务与中转站

**自动拆题、截图识别和 AI 解题会把相关题文或图片发给所选服务，可能产生费用。** 已有 API 密钥可直接使用，无需重新注册。

| 服务类型 | 服务入口 | 在「系统设置 → API 接口设置」中配置 |
| --- | --- | --- |
| 模型平台 | [硅基流动（推广）](https://cloud.siliconflow.cn/i/hkgjSWrg) · [DeepSeek](https://platform.deepseek.com/) · [阿里云百炼](https://bailian.console.aliyun.com/) · [Atlas Cloud](https://www.atlascloud.ai/?utm_source=github&utm_medium=link&utm_campaign=math-question-bank) | 在对应平台的 API Key 栏填写密钥，中转站可留空。 |
| 第三方中转站 | [RightCodes（推广）](https://www.rightapi.ai/register?aff=f7656b31) · [PackyAPI（推广）](https://www.packyapi.net/register?aff=5yyF) | 任选「中转站 A」或「中转站 B」，填写该站提供的 Key 和 Base URL，按该站说明选择 API 协议。 |
| PDF 识别与配图定位 | [MinerU 文档](https://mineru.net/apiManage/docs) | 填写 MinerU API Token。启用后，符合条件的任务会上传**原 PDF 文件**，请先确认文件适合外发。 |

通过推广链接注册，作者可能获得平台奖励。使用中转站前，请核对计费规则、隐私条款和模型来源，先用几道样题小额测试。MathBank 不保证第三方服务的稳定性或数据安全。

[配置 API](https://mathbank.pages.dev/api) · [按任务选模型](https://mathbank.pages.dev/models)

## 导入与查题

想把整份试卷拆成可检索的题目，可以先在「导入中心」试用[含三道题的 Word 样卷](https://mathbank.pages.dev/start#sample)。

在「系统设置 → API 接口设置」为整卷导入选择「试卷智能拆解模型」，为截图选择「默认公式识图模型」。识图和带图重绘需要支持图片输入的模型。

| 材料 | 建议做法 |
| --- | --- |
| 单题截图 | 在题目编辑页粘贴截图，核对公式和插图位置。需要重绘几何图时再开 TikZ。 |
| Word `.docx` | 直接导入，无需安装 Word 或 MathType。对照原卷检查复杂公式、表格和题号。 |
| PDF | 先选含完整题目的 1–3 页。带图试卷用「智能图文提取」，选「文字优先」或「全页识图」时需手动补图。 |
| LaTeX 或 Markdown | 导入 `.tex` 或 `.md`。TeX 配图请保留源码引用的文件名。Markdown 拆题后尤其要检查题目边界。 |

入库前逐题核对**题干、选项、配图和答案**。PDF 缺页可在当前页面补做，刷新或重启前请先保存已核对的题目。断线后先查询原任务，避免重复提交。

在导入 Word 或使用 PDF「智能图文提取」时默认开启「自动核对疑点」。程序优先保留能定位的原题和原解，AI 对照原页处理公式疑点，必要时重裁 PDF 配图、补全未匹配的教材分类。修正通过独立复核后才会替换题文。可展开「提取说明与原文对照」查看剩余疑点。这些步骤可能增加模型调用，最终入库仍由你决定。

**Word 图片选项**　直接导入原始 `.docx`，无需先取消组合。程序按版面位置排列带独立 A–D 标号的四张组合图片。四项合在一张图时，会核对标号和图间空隙，能分清才裁开。标号也可以印在每幅图下方或左侧。共用坐标轴、图形相连或顺序不清时，请对照原件检查整图和「提取说明与原文对照」。分图在本机完成，不增加模型请求。

**PDF 图片选项**　选择「智能图文提取」。当四个选项合在一个已定位的图框中，程序会核对 A–D 标号和分隔留白，再从原页分别裁图。共用坐标轴、边界相连或标号冲突时，请保留整图并核对原页。文字优先和强制 OCR 仍需手动配图。分图在本机完成，原生提取把点名混进正文、只剩空选项标号时，可能触发原有的整页或局部识图。

**直接插入 SVG**。在题干的「题目配图 / 插图」或解析的「图片答案」里选择文件，也可以把文件拖入或粘贴到对应编辑框。复制完整的 `<svg>…</svg>` 源码也可直接粘贴。看到「已插入 SVG」后，图片路径虽以 `.png` 结尾，Word 仍会嵌入 SVG 和兼容预览，PDF 会保留矢量路径。剪贴板只提供截图时，请改用原 SVG 文件。支持 768 KiB 以内的简单矢量图，复杂图形请先将文字、样式和特效转为路径，移除脚本、外链和嵌入位图。

**矢量配图**。直接导入 Word，或在 PDF 中使用「智能图文提取」或从原页手动裁图。程序会尽量保留 SVG、简单 WMF/EMF 线图和部分 Word 组合图。网页和导出的 Word、PDF、LaTeX 包可使用矢量图，同时保留 PNG 预览。常用图形无需另装软件，复杂 Word 绘图可使用已安装的 LibreOffice 辅助转换。扫描图保持位图。入库前请核对虚线、点名、角标和图框，缺图时请对照原卷补图。

教师版 PDF 请把题干页和解析页一起选入范围。从首页连续读完整卷时，会核对分节题数和题干、答案两套题号。能逐题对应的转录稿可直接用于分类，减少重抄长解答。请留意跨页选项、一题多空及多种解法。导入后展开「提取说明与原文对照」，可查看提取与识图、拆题与分类、原页复核等环节的用时。部分带文字层的 PDF 还能按原页字形、分数线和表格单元格校正转录，说明中列出对应页码。复杂公式、扫描件和未确认的图位仍需对照原页。网页「智能图文提取」会尝试从独立绘图对象提取配图，分开保留题干图和解析图。开启「自动核对疑点」时，程序会对照实际裁片和原页检查标注及归属，可能增加识图调用。跨页解答请核对题号和多幅图的顺序。

用「AI 助手录入」时，先在题库选择原 PDF。新版助手工具一次可连续读取最多 12 页，图像合计超过 4 MiB 时分段返回。带 PDF 材料编号的一批最多提交 25 题，消息仍限 128 KiB。让助手按页预览裁图，确认点名、下标和虚线，再提交待审或按要求入库。可校验的矢量图会随 PNG 一起保存。若客户端支持 SVG，也可让助手直接提取单幅 SVG。更新后请重新连接助手，让新的 MCP 进程载入功能。

[导入与校对详解](https://mathbank.pages.dev/import)

### 找回已入库的题

- **按题号查找**时，输入 `#123` 可定位当前第 123 题。增删题目后显示题号可能变化。
- **按关键词筛选**时，在「筛选 → 添加条件」中指定搜索范围。例如题干包含「值域」，同时排除来源含「模拟」的题。
- **按教学进度选题**时，先选教材章节，再筛主要考点。人教 A 版、人教 B 版、苏教版、沪教版、北师大版和湘教版各自保留章节定位，主辅知识点跨教材共用。

## 选题与导出

**讲题台**　在题目详情点「讲题」，或在组卷页点「整卷讲题」。点「全屏」后只显示当前讲题台。用画笔圈出条件，讲到解法再点「答案分栏」。退出全屏保留当前题号、答案状态和笔迹。关闭讲题台时清空临时笔迹。

在「智能组卷」中手动选题，或让「AI 选题」从**已有题库**中推荐。例如输入「选 3 道二次函数值域题，由易到难，学生尚未学习导数」。核对题目和解法后，拖动调整顺序，给解答题留出作答空间。

**让下一题另起一页**　在「编辑卷面」把鼠标移到前一道题上，点「插入分页」。本题的配图和作答留白排完后，下一题从新页开始。点「取消分页」可恢复自动排版。分页随本题移动，保存试卷后重新打开仍然有效。要逐行调整解答题留白，点「留白行数」，按回车加一行，按退格减一行。

| 用途 | 操作与依赖 |
| --- | --- |
| 继续在 Word 中修改 | 点「Word 导出」，获得学生版和含解析的教师版。可编辑公式需要 Pandoc，首次导出时可按提示安装。导出后检查「公式待核对」标记。 |
| 打印试卷或答题卡 | 用「PDF 预览」核对实际分页与配图，再下载打印。「19题高考卷」模板还可生成 A3 答题卡。 |
| 保留排版源码 | 「LaTeX 打包」将源码、配图和编译好的 PDF 放在同一个 ZIP 中。 |

**Word 公式组件下载慢时**，在安装窗口选择「GitHub 官方」或「GH-Proxy（第三方加速）」。默认先查本地安装包，再依次尝试 GitHub、SourceForge 和 GH-Proxy。下载中可点「停止并换源」，切换后重新下载。也可把[官方 ZIP](https://github.com/jgm/pandoc/releases/tag/3.10.2) 按弹窗显示的原文件名放入启动器旁的 `离线安装包` 文件夹。安装通过校验后自动继续导出。选「本次兼容导出」可跳过安装，部分公式可能无法编辑。

学校有自己的镜像时，可在题库 `.env` 中设置 `MATHBANK_PANDOC_MIRROR` 为不含凭据和查询参数的 HTTPS 根地址。重启后选择「自定义镜像」，程序会在地址后追加 `/版本号/文件名`。

在「智能组卷 → 试卷信息 → 答案导出方式」提供两种排版。「单独答案」按卷面题号列出答案与解析，「题目＋答案」默认在每道题后附上解析。点击「打印答案」可直接打印或另存为 PDF，点击「答案 PDF」可预览并下载 XeLaTeX 排版的答案。Word 和 LaTeX 包中的教师卷沿用同一选择。选择后浏览器会自动记住，载入其他试卷也沿用该偏好。学生卷与答题卡保持原样。

网页预览和新导出的试卷、答案 PDF 默认使用 **STIX Two Math**。网页内置离线字体，KaTeX 负责伸缩定界符等特殊排版。XeLaTeX 使用 TeX 发行版提供的 `stix2-otf` 字体包。浏览器和 PDF 的换行可能略有不同。

**Word 版式**　主标题 18 磅、学科 14 磅、大题标题 11 磅，副标题和正文 10.5 磅。中文用宋体，英文和数字用 Times New Roman。导出时优先选择系统已安装的 STIX Two Math 排数学公式，找不到时使用 Cambria Math。解答题的题号和分值独占一行，正文首行缩进两字。配图按卷面尺寸等比排放。换电脑打开 DOCX 时，字体替换可能改变换行和分页，印刷前请核对预览。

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

**自动备份最多保留 10 个时间点**。最近 7 个自然日每天保留一个增量恢复点，较早的记录每周保留一个，最多 3 个，优先保留已校验的独立完整 ZIP。自动备份的保留期为 30 天。手工完整 ZIP、单独归档和数据库升级快照另行管理。

当天首次自动备份或批量写入建立恢复点。当天后续分享导入、助手入库与校订共用它。单题保存不触发增量备份。**恢复整库会回到当天首次备份时的状态**，此后当天录入和修改的内容也会一起回退。需要单独保留某次操作前的版本时，请先手动创建完整备份。

新版按 SQLite 页面保存变化，配图和大清单分片按内容复用。周备份从较早的日恢复点重建。核验失败会暂停清理，登记外盘断开时等待重连。请保留整个 `data_backup/incremental/` 目录。单独复制一份清单无法恢复。使用本版工具可以读取旧格式的恢复点和新格式的页面备份。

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

**使用 Mac 版时**，双击 `启动题库系统.command` 即可，无需先安装 Python 或 uv。启动器优先复用可用的 `venv`。需要新建时，先查找 `.system_generated/runtime/` 内的专用解释器。若本地没有可用副本，再根据 Apple 芯片或 Intel 下载约 25 MB 的[独立 Python 3.15.3](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215)，校验通过后解压。系统 Python 保持原样。更新时请保留这两个目录。首次安装或依赖变化时可能需要联网。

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

首次打开时默认使用深海蓝，已选主题和明暗偏好会保留。题库、草稿箱和组卷搜索框支持空格组合关键词，例如 `等比 通项`，两个词可以分别出现在题干和解析里。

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
- **手机连接**。macOS 和 Windows x64 在「系统设置 → 手机连接」点「开启手机连接」。默认关闭。用过独立 Mac 助手时，先在旧窗口按 ⌘Q 退出。用原电脑用户、原题库路径和原连接方式可沿用已有配对和授权。不要卸载安卓 App 或清除数据。换电脑需要重新配对，换题库目录后须重新授权。
  - 安卓同网选择本机地址，点「局域网直连」，用 MathBank Link 扫码。跨网选择「跨网连接」，两端登录同一 Tailscale 私网。iPhone 用官方 Tailscale 和 Safari。桌面题库保持本机监听。核对六位数后点「允许」，再在「题库权限」里逐台授权。新设备仅可看演示题。识图需另外授权并确认，可能向外部模型发送图片并计费。
  - Mac 首次提示 `MathBankPrivateNode` 接收入站连接时，请确认是自己开启的手机连接，再决定是否允许。升级电脑组件后可能再次询问。[防火墙与配对说明](mobile-link/首次连接与日常使用.md#mac-防火墙提示)。
  - 手机列表预览最多四行。点「展开题目」看选项和配图，再点「显示答案」。点题干或「详情」时默认展开答案。用「组合筛选 → 添加条件」可按题干、解析、教师评析、来源、标签或全部文本添加最多 8 条包含或排除条件。
  - 安卓 Link 0.2.3 连接后可在「连接设置」开启「后台保持连接」，默认关闭。允许通知后，切换应用时尽量保留当前连接。划掉应用或暂时断开会停止保持。点手机上的连接路径可查看直连或中继说明。
  - Link 0.2.5 在宽大的内屏支持双栏浏览、题解对照、固定一道题与另一题对比、手写演算和录题实时预览。安卓横放半折时若未自动切换，可点「上下分栏」。笔迹只在本次连接中临时保留。详见[折叠屏内屏与悬停](mobile-link/试用说明.md#折叠屏内屏与悬停)。
  - Link 0.2.6 可在右上角「关于」查看版本，搜索第三方组件、版权声明和许可全文。安卓无需配对或联网。手机网页只列出该页面使用的组件。
  - 在「试卷记录 → 接续手机选题」载入暂存选题。关闭设置仍可连接，须保持电脑唤醒。勾选「随这份题库自动开启」可在下次启动题库时恢复。点「关闭手机连接」会停用自动开启，保留配对和授权。
  - 安卓 App 单独提供。从源码运行时，先按 [Link 构建说明](mobile-link/README.md) 准备通信组件。详见[首次连接与日常使用](mobile-link/首次连接与日常使用.md)。
- **上传限制与超时**可参照 [.env.example](.env.example) 调整。默认 PDF 上限为 30 MiB、80 页，普通 AI 请求等待 15 分钟，文档请求等待 30 分钟。修改后重启生效。
- **中转站 A/B** 支持 Chat Completions 和 Responses。「按地址识别」仅在地址以 `/responses` 结尾时选择 Responses。[相关贡献 · Arlen-LT](https://github.com/JudgePeach/math-question-bank/pull/28)

</details>

<details>
<summary>AI 助手查题、组卷、录入与导出，命令行查题</summary>

打开「系统设置 → AI 助手接入」。在安装题库的电脑上，退出要连接的 WorkBuddy、Antigravity、Codex、Claude Desktop 或 Claude Code，选中助手，点「一键配置」，再启动助手。豆包工作请新建 STDIO 自定义连接器，逐项复制页面给出的命令和参数。其他支持本地 STDIO 的客户端可复制通用 JSON。

页面按当前运行题库的解释器和安装目录生成路径。换电脑或移动目录后，先从新位置启动题库，再更新助手中的配置。Windows 上若发现多份 Claude Desktop 配置，请在客户端核对使用中的文件并手动合并。

「检测本机服务」检查服务、工具、提问模板和读取能力。新版 MCP 默认提供 22 个工具和 5 个提问模板。在支持模板的客户端直接选择，或在接入页选场景并点「复制提问」。已接入的助手请重新连接，让它启动新版进程。若仍只看到 15 或 19 个工具，请重启助手。只连接可信助手。要断开时，点「移除配置」并重启助手，手动添加的连接请在助手内移除。

- **参考旧卷选题**。试着问“参考最近一次函数周测的题型和分值，避开原题和已关联的变式，按考点另选有答案的题。先报题号、出处和缺口，够题后暂存到助手选题”。在「试卷记录」点「刷新记录」，选择「助手选题」后点「载入选题」。已有题目时只追加新题，保留原卷面与分值。点「保存试卷」才产生正式记录和使用次数。
- **让助手复核选题篮**。在「智能组卷 → 助手复核」点「生成复核任务」，再点「复制复核任务」发给助手。按当前卷面核对分值、难度、考点和重复线索，保留本卷题文。每次生成独立快照，编号有效 24 小时，可随时撤销分享。不会保存正式试卷。
- **校订题库原题**。可以说“逐题验算题库 #12、#34 的答案，确认有误的地方提交校订建议，不要另建题”。在「系统设置 → AI 助手接入 → 原题校订」对照前后内容，勾选后点「应用所选」。原题没有其他修改时，可勾选已应用项并「撤回所选」。应用和撤回共用当日整库恢复点。已引用这些原题的试卷也会受影响。
- **只看题干和图**。可以说“找 3 道带图的立体几何题，只给完整题干和原图”。助手可在同一次调用中拿到多道题的文字和实际图片。命令行仍适合批量只读检索、统计和逐行输出 JSONL。
- **用助手录入**。在已连接的助手中发题，明确说“查重后正式入库”或“只提交待审”。也可打开「导入中心 → AI 助手录入」，选择材料，点「复制入库任务」或「复制待审任务」，粘贴到助手中发送。正式新增需保持本机题库服务运行。选项、填空标记、配图编号或分类有问题的题与疑似重复题会保留待审，同批合格题可先入库。请让助手只重提修正后的题，或点「取回校对」自行修改。助手只能为原题提交待审建议，不能自行改题或删除原题。
- **使用订阅账号**。识图、拆题、解答和分类由当前对话模型完成，按助手的登录方式和套餐计量。MCP 不调用题库的付费模型 API，也不保证助手端免费。原「开始解析」及网页里的 AI 操作仍按题库 API 设置执行。使用云端助手时，所取材料、试卷信息、题目与配图可能发送给服务商。
- **导出试卷**。可说“从 MathBank 找 3 道函数单调性题，导出 Word 学生卷和教师卷”。支持 Word、PDF、TeX 和全套归档，默认学生卷。可在「系统设置 → AI 助手接入 → 导出文件」下载。[完整操作与排错](docs/AI_DATABASE_GUIDE.md#local-mcp)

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
| 启动与设置 | [桌面启动器](scripts/local_launcher.py) · [依赖下载源与镜像地址检查](mathbank/download_sources.py) · [Mac 依赖哈希](mathbank/resources/macos-wheels.txt) · [前台服务](scripts/serve.py) · [监听配置](mathbank/server_config.py) · [系统设置与版本](mathbank/settings_api.py) |
| 工作台与模型 | [首页](mathbank/workbench_api.py) · [就绪与关闭](mathbank/server_control.py) · [设置](mathbank/settings_api.py) · [单题识图](mathbank/ocr_api.py) · [绘图](mathbank/tikz_api.py) · [解题与分类](mathbank/ai_question_api.py) |
| 查题与写入 | [列表与详情](mathbank/question_read_api.py) · [批量读题](mathbank/question_reads.py) · [题号](mathbank/question_ranks.py) · [查重](mathbank/question_duplicate_api.py) · [查重索引](mathbank/question_duplicate_service.py) · [编辑](mathbank/question_write_api.py) · [配图入库](mathbank/question_write_assets.py) · [删除预览与执行](mathbank/question_delete_api.py) · [教材与目录](mathbank/curriculum_api.py) |
| 文档处理 | [文档任务](mathbank/document_task_api.py) · [工程调度](mathbank/document_project_runtime.py) · [PDF 拆题](mathbank/document_pdf_worker.py) · [Word 拆题](mathbank/document_docx_worker.py) · [文本与队列](mathbank/document_text_api.py) · [源码工程](mathbank/tex_project.py) · [裁图](mathbank/document_crop_api.py) · [图题对应](mathbank/document_questions.py) |
| 组卷辅助 | [选题接口](mathbank/paper_selection_api.py) · [卷面规划](mathbank/paper_blueprint.py) · [主题匹配](mathbank/paper_topic_intent.py) · [变式检索](mathbank/paper_variants.py) · [变式依据](mathbank/paper_variant_evidence.py) |
| 导出与维护 | [导出接口](mathbank/paper_export_api.py) · [Pandoc 下载与验证](mathbank/runtime_components.py) · [导出环境](mathbank/paper_prerequisites.py) · [预览](mathbank/paper_pdf_preview.py) · [分享与回执](mathbank/library_transfer_api.py) · [维护](mathbank/library_maintenance.py) |
| 手机访问 | [本机设置接口](mathbank/mobile_settings_api.py) · [组件启停与私有管道](mathbank/mobile_runtime.py) · [组件校验](mathbank/mobile_components.py) · [回执与选题暂存](mathbank/mobile_link.py) · [手机业务操作](mathbank/mobile_library.py) · [通信组件与安卓端](mobile-link/README.md) · [组件构建](scripts/build_mobile_link.py) |
| 题库与教材 | [数据模型](mathbank/database.py) · [编辑器插图上传](mathbank/workbench_api.py) · [教材目录](mathbank/curriculums.py) · [知识点](mathbank/knowledge_points.py) · [关键词与题号](mathbank/question_search.py) · [中文及公式候选索引](mathbank/question_search_index.py) · [组合筛选](mathbank/question_queries.py) · [删除预览与确认](mathbank/question_delete_api.py) |
| 试卷导入 | [文档任务](mathbank/document_task_store.py) · [PDF 提取](mathbank/pdf_inspector_helper.py) · [教师卷题号与答案对应](mathbank/pdf_exam_structure.py) · [跨格式证据与交付检查](mathbank/import_integrity.py) · [PDF 复查计划](mathbank/pdf_review_plan.py) · [紧排答案表与分题简析核对](mathbank/pdf_answer_pairs.py) · [原页字形核对](mathbank/pdf_transcript_alignment.py) · [复合分式与符号](mathbank/pdf_fraction_alignment.py) · [表格单元格](mathbank/pdf_table_evidence.py) · [原卷步骤分值](mathbank/pdf_score_evidence.py) · [分类原文引用](mathbank/pdf_metadata_transport.py) · [Word 提取](mathbank/docx_helper.py) · [图片选项分图](mathbank/picture_choices.py) · [PDF 图片选项](mathbank/pdf_picture_choices.py) · [Word 图片选项](mathbank/docx_picture_choices.py) · [Word 绘图](mathbank/docx_vectors.py) · [WMF/EMF 线图](mathbank/word_metafile.py) · [矢量配图与导出](mathbank/vector_figures.py) · [公式转换](mathbank/omml_helper.py) · [拆题](mathbank/paper_parse.py) · [Word 单字图片](mathbank/docx_inline_symbols.py) · [公式精读](mathbank/import_formula_review.py) · [配图复核](mathbank/pdf_import_figures.py) · [教材分类补全](mathbank/document_classification.py) |
| 模型与接入 | [供应商与模型](mathbank/ai_providers.py) · [Responses 适配](mathbank/ai_responses.py) · [配图核验](mathbank/ocr_figure_review.py) · [只读接口](mathbank/agent_api.py) · [题库读取](mathbank/agent_reads.py) |
| 本地 MCP | [启动入口](scripts/mathbank_mcp.py) · [stdio 协议](mathbank/mcp_server.py) · [工具分发](mathbank/mcp_tools.py) · [提问模板](mathbank/mcp_prompts.py) · [客户端配置](mathbank/mcp_config.py) · [设置与检测](mathbank/mcp_setup_api.py) |
| 助手组卷 | [历史试卷与分组选题](mathbank/mcp_papers.py) · [选题校验与暂存](mathbank/mcp_paper_drafts.py) · [用题筛选](mathbank/agent_selection.py) |
| 助手复核与校订 | [选题篮快照](mathbank/mcp_cart.py) · [校订建议与回执](mathbank/mcp_corrections.py) · [本机审核、应用与撤回](mathbank/mcp_review_api.py) |
| 助手录入与导出 | [材料与裁图](mathbank/mcp_materials.py) · [题卡暂存](mathbank/mcp_intake.py) · [题卡格式](mathbank/mcp_question_format.py) · [本机文件](mathbank/mcp_workspace.py) · [网页交接](mathbank/mcp_workspace_api.py) · [入库请求](mathbank/mcp_commit_client.py) · [预检与事务](mathbank/mcp_import_api.py) · [试卷生成](mathbank/mcp_export.py) |
| 组卷与导出 | [试卷记录](mathbank/paper_api.py) · [卷内编号](mathbank/question_types.py) · [AI 选题](mathbank/paper_selection_ai.py) · [试卷校验与留白](mathbank/paper_layout.py) · [PDF 与 LaTeX](mathbank/paper_helper.py) · [网页数学字体生成](scripts/build_math_fonts.py) · [Word](mathbank/word_export_helper.py) |
| 数据维护 | [备份与恢复](mathbank/backup.py) · [自动备份](mathbank/automatic_backup.py) · [增量恢复点](mathbank/incremental_backup.py) · [页面与配图索引](mathbank/incremental_format.py) · [到期清理](mathbank/backup_retention.py) · [结构迁移](mathbank/db_migrations.py) · [题库分享](mathbank/library_transfer.py) · [外置存储](mathbank/tiered_storage.py) |

## 交流与许可

[常见问题](https://mathbank.pages.dev/troubleshooting) · [反馈问题](https://github.com/JudgePeach/math-question-bank/issues) · [GNU AGPLv3](LICENSE)

桌面端随附[第三方组件与许可索引](static/lib/THIRD-PARTY-NOTICES.txt)和[TeX 模板来源](templates/exam-zh/THIRD-PARTY-SOURCES.txt)。题目、解析和配图的权利请另查[资料来源说明](mathbank/resources/content_sources.json)。分发时请保留上游声明，并按适用许可提供对应源码。Tailscale 托管服务另有[服务条款](https://tailscale.com/terms)。

### MathBank QQ 交流群

用手机 QQ 扫描下方二维码，或搜索群号 **`1107557945`** 加入交流群。

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/37b507165c4a5358e1ef99f25fc907b1d37e25a5/docs/images/qq-user-group.jpg">
    <img src="docs/images/qq-user-group.jpg" alt="MathBank QQ 交流群二维码，群号 1107557945" width="320">
  </a>
</p>

### 支持 MathBank

如果 MathBank 帮你节省了备课时间，欢迎用微信扫码赞赏。感谢你的支持！

<p align="center">
  <a href="https://github.com/JudgePeach/math-question-bank/blob/main/docs/images/wechat-appreciation.jpg">
    <img src="docs/images/wechat-appreciation.jpg" alt="判桃的微信赞赏码" width="360">
  </a>
</p>
