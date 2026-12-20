# MathBank · 本地数学题库与组卷工作台

[中文](README.md) | [English](README_EN.md)

MathBank 面向中学数学教师。可以在本机收录、校对、分类和检索题目，选题排版，并导出试卷与答题卡。题干、原答案、教师评析、教材位置、来源及配图可以独立保留。

**当前 `main` 使用 Rust / Tauri 桌面，不提供 Python 启动入口，也不自动接管或迁移旧题库。** 当前构建是隔离候选，不等于签名发行、全平台验收或对历史工作流的全面替换。旧版资料和复验入口见[历史说明](#历史-python-资料)。

## 快速开始

### 运行现成的原生候选

- **Windows x64**：把已核对的候选包置于新的独立目录，双击 `portable/MathBank.exe`。需要系统 WebView2；程序不安装系统组件。无参数启动只使用与 EXE 同目录的 `MathBank-data`：目录不存在才创建，不扫描旧题库。
- **macOS**：若已在对应 macOS 架构构建并核对 `MathBank.app`，在获准的测试环境中从 Finder 打开。无参数启动使用当前用户的 `~/Library/Application Support/local.mathbank.desktop-p10`。Apple Silicon 与 Intel 分开构建和验收；不要绕过系统签名或 Gatekeeper 检查，不把构建路径当作已发行或已实机验证。

首次验证建议指定一个**尚不存在的绝对目录**。以后用 `--library` 重开同一个已登记的试用库；先退出上一次应用，不与其他写入进程共开。

```powershell
# Windows；先把路径替换为已核对的候选目录中的实际 EXE
$Exe = 'C:\MathBank-Candidate\portable\MathBank.exe'
$Lab = Join-Path $env:TEMP ('MathBank-Lab-' + [guid]::NewGuid().ToString('N'))
& $Exe --new-library $Lab
# 正常关闭窗口后：
& $Exe --library $Lab
```

```sh
# macOS；先把路径替换为经核对的实际 .app 路径
APP="/absolute/path/to/MathBank.app"
LAB="$HOME/MathBank-Lab-$(date +%Y%m%d%H%M%S)"
"$APP/Contents/MacOS/MathBank" --new-library "$LAB"
# 正常关闭窗口后：
"$APP/Contents/MacOS/MathBank" --library "$LAB"
```

不要把 `--library` 指向正式目录、替换旧程序，或手工添加标记绕过保护。若没有启动窗口，先核对路径、目标架构及系统 WebView，再用隔离路径追加 `--check` 查看启动检查；不要切回历史启动器来打开同一目录。

### 从当前源码构建

在仓库根目录运行。准备本机 Rust 工具链及对应平台的编译依赖（Windows MSVC/SDK、macOS Xcode 工具链）；桌面使用系统 WebView2 或 WebKit。源码构建及包装不需要 Python 或 pip；Node.js 只用于包装和部分开发检查，不是桌面运行时。

```text
cargo build --locked --release --manifest-path native/Cargo.toml -p mathbank-desktop --bin mathbank-desktop -p mathbank-cli --bin mathbank
```

Windows 直接运行 `native\target\release\mathbank-desktop.exe`；macOS 源码产物为 `native/target/release/mathbank-desktop`。使用上面的显式隔离参数，勿把编译目录当正式题库。需要带清单的独立候选时，在干净的本机源码树运行：

```text
node native/packaging/candidate.mjs build --target x86_64-pc-windows-msvc
node native/packaging/candidate.mjs verify "<构建输出的独立候选目录>"
```

在对应 macOS 机器上分别用 `aarch64-apple-darwin`（Apple Silicon）或 `x86_64-apple-darwin`（Intel）构建。输出路径、清单和实际平台门槛见[候选包装](native/packaging/README.md)与[平台验收](native/validation/p11_platform_gate.md)。清单核验不等于签名或运行验收。

本地安装包使用干净源码和已备好的离线依赖。Windows x64 上用 `node native/packaging/installer.mjs windows` 生成当前用户安装包，需预装 Inno Setup 6。在 Mac 上用 `node native/packaging/installer.mjs dmg` 生成本机架构的 DMG。两者均输出到 `Release_Output` 下的新目录，仅供本地验证，未经签名或公证。

## 日常工作

首次使用默认为「深海蓝」，已有的主题与明暗偏好会保留。首页入口可进入题库并保留已有筛选。
题库和组卷支持跨字段多词搜索；输入的每个词均须匹配，`#题号` 则严格按显示题号定位。
[上游旧版工作台](docs/images/screenshot1.png)与[题库界面](docs/images/screenshot2.png)使用示例题目，仅供外观参考，不是此分支构建或平台验收截图。

1. 在**题库管理**录题，检查公式、图片、来源和教材位置；题号是显示顺序，关联、试卷与 Agent 使用稳定 ID。
2. 在**导入中心**用支持的 Markdown、TeX 或 Word 原件生成待审材料。Word 能核对有证据的正文、公式和配图；不能确认的内容保留原件或预览，不当作已识别题目。批量队列只有点击入库才写题库，断线按原请求查，不自动重复提交。
3. 在**组卷**选择题目、编辑卷面和分值，先检查 A4 或独立 A3 答题卡预览，再导出。实际 PDF、DOCX 与预览分别核对。PDF 输出通常需要本机 XeLaTeX；可编辑公式的 Word 导出通常需本机 Pandoc，缺组件会提示，不自动下载安装。
4. **题库分享**：在系统设置里筛选、预览和导入选定题目。分享 ZIP 不是完整备份，不含试卷等项目；重复追加同包需另确认。分享前先核对来源、配图和许可。

解题、单题 OCR、手动 TikZ 绘图、文字分类和试卷导出默认使用原生引擎，无需在设置中开启。组卷默认在本地筛选。要让模型复核，请将组卷中的「选题方式」改为「模型复核」。确认后才会向已配置的模型发送选题要求和候选题文字，可能产生费用。取消后不会发送或加入题目。

最低便携包不捆绑 MuPDF 或 Poppler；PDF 原件保留、已核对历史资料的只读找回与 PDF 拆题是不同功能。可选本机组件只打开其实际支持范围，不能承诺扫描页、旧任务或所有公式可恢复。「OCR 原图本地核对」只核对和显示原图，不识字或重绘。模型辅助功能仅使用目前明确支持且已配置的入口；未知结果不自动重发。见[功能边界和实际验收](native/validation/p10_status.md)。

## 本机网页、CLI 与备份

桌面不启用网页服务；可选的 Axum 入口只监听回环地址。使用源码构建的 `mathbank` CLI，运行前关闭打开同一试用库的桌面。下例使用上面的 Windows `$Lab`：

```powershell
$Cli = '.\native\target\release\mathbank.exe'
& $Cli search $Lab -q '函数' -n 3 --format json
& $Cli serve $Lab --port 8000
# 在同一电脑打开 http://127.0.0.1:8000/；检索本身不需要服务。
```

macOS 用 `native/target/release/mathbank`。只读 Agent API 可让备课工具读取候选题、题干及有权限的配图；不要将测试服务绑定到公网。更多参数见[原生 CLI](native/crates/cli/README.md)。

- 保留原程序、原题库、浏览器配置和独立备份。不要覆盖解压，不要把旧目录直接交给原生程序；详见[覆盖升级说明](覆盖升级说明.txt)。
- 原生 CLI 可执行 `backup <隔离库绝对目录> <新ZIP绝对路径>` 和 `verify-backup <ZIP路径>`。恢复应先核对 ZIP，再只恢复到独立副本；不要覆盖原库。`restore-copy <独立容器绝对路径> <ZIP绝对路径>` 会生成恢复子目录，不能视为自动登记或切换。
- 题库备份不等于完整工作环境。配置及密钥、浏览器草稿和选题篮、原始文档、旧项目工作稿和外置目录须各自保护；密钥不能加入分享包或提交到 Git。回退前先另存新版新增数据。参见[合成迁移与回退预演](native/validation/p11_copy_rehearsal.md)，该预演不是正式迁移授权。

## 历史 Python 资料

旧 Python/FastAPI 启动器、依赖安装、旧教程和旧测试在本分支不再可运行。只需复查历史时，另建一个**不包含真实题库**的固定工作树：

```text
git worktree add --detach ../mathbank-python-history 9ffe3ee54430db0b7055ddc6a61da27410180cff
```

仅在那个目录阅读旧 README 及执行旧命令。不要把 Python、锁文件、启动脚本或旧测试复制回现在的 `main`。部分报告另标明 P0 或其他比较器提交，用于辨认当时的证据，不代表当前程序依赖 Python。详见[当前和历史验收入口](native/validation/README.md)。

[GNU AGPLv3 许可证](LICENSE)。

## QQ 用户交流群

群号：`1107557945`。可查看[交流群二维码](docs/images/qq-user-group.jpg)。
