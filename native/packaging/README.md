# P10 原生桌面候选包装与验收

**仅供本机隔离候选验证。** 这里不生成 MSI/NSIS/DMG 或可分发 ZIP，不签名、不发布、不启动安装器，不替换旧打包脚本或正式题库。正式版号仍以 `mathbank/__init__.py` 为准，目前是 **3.1.1**；包装检查会拒绝不一致的 Tauri 配置及 Windows 版本资源。

## 入口和发版边界

- `native/client` 是真正的 Tauri 客户端，包名 `mathbank-desktop`，HTML、JS、字体等通过白名单嵌入可执行文件。P10 产品名 `MathBank`、独立识别码 `local.mathbank.desktop-p10`，避免与正式应用及旧试用配置冲突。
- `native/desktop` 是 P0 渲染探针，不得作为安装包入口。P4/P5 的 Python 服务桥、`desktop_probe` 示例、`python_bridge` 及旧 `scripts/build_release.py` 生成的嵌入 Python ZIP，均不作为 P10 原生包装及验收证据。
- 最小候选只包括 Windows `portable/MathBank.exe`，或相应架构的 `MathBank.app/Contents/Info.plist` 和 `Contents/MacOS/MathBank`，另加包外 `CANDIDATE-MANIFEST.json`。目录内不许有题库、凭据、测试、上传图、WebView 缓存或泄漏的源码目录。可执行文件的 SHA-256、CPU、GUI 子系统、程序/产品版本、动态依赖及清单须互相对应。
- 当前最小候选 **不包含 MuPDF**。生产分发前检查 SDK 许可、加载路径及目标平台的可信、固定哈希的依赖；不能从本机 PyMuPDF/VC 安装中自动拷运行库。WebView2 Runtime 和适用的 Microsoft 运行库是 Windows 先决条件；纯 Rust 桌面不等于不依赖系统 WebView。Apple 平台需要系统 WebKit，未核验的非系统 Mach-O 依赖直接阻断。XeLaTeX、Pandoc 等按 P10 迁移结果作为可选功能或另行验收，不随最小候选安装。

## 构建与静态检查

只在对应操作系统构建。首次依赖准备、工具链与 SDK 安装不是此脚本的职责。下列 Python 仅是**构建及验收机工具**，不会进入候选包，也不由桌面运行时启动。

```text
python -B -X utf8 -m native.validation.p10_package_checks
python -B -X utf8 -m native.packaging.candidate build --target x86_64-pc-windows-msvc
# 在对应架构/版本 macOS 上分别构建：
python3 -B -m native.packaging.candidate build --target aarch64-apple-darwin
python3 -B -m native.packaging.candidate build --target x86_64-apple-darwin
python -B -X utf8 -m native.packaging.candidate verify <输出的暂存目录>
```

- 使用 `cargo build --release --offline --locked --target … -p mathbank-desktop --bin mathbank-desktop`；编译缓存位于 `native/target/p10-package-release`，结果暂存到独立临时目录。拒绝脏工作树，除非开发机显式 `--dirty-validation`（清单标记为脏，不可当作锁定提交产物）。构建前后核对提交、版本、锁文件与公开构建输入哈希，不读真实题库或原图。
- 复现时记录 Rust 编译器/目标、Windows MSVC+Windows SDK 或 macOS Xcode+SDK、WebView2/OS 版本及宿主架构。两个干净检出分别构建，先比较清单中的来源与静态资源，再比较**未签名**二进制/包目录的 SHA-256。若哈希不同，检查调试路径、链接器时间戳/构建 ID 和 SDK，不宣称已字节级可复现。签名/公证后的文件另行记录、不能拿来证明未签名的一致。架构之间哈希天然不同，不混用。
- `inspect-binary --target <目标> <可执行文件>` 可以先只读检查单文件。Windows 同时读普通和延迟 DLL 导入，真实解析 `VS_VERSION_INFO` 固定版本资源；macOS 核对单架构 Mach-O、最低部署目标和动态库，验证 `Info.plist` 与可执行入口及版本对应。不接受用探针、DLL、错误 CPU 或不同系统的文件顶替。
- 清单只证明**静态文件**，未执行它的 `runtime_native_verified` 恒为 false。验收结果另行保存。清单里的本地构建来源也不是官方签名，不能用来替换 GPG/Authenticode/Apple 签封。

## Windows 10/11：无 Python 的隔离验收

```powershell
python -B -X utf8 -m native.validation.p10_package_windows_smoke '<输出的暂存目录>'
# 仅核验已编译 EXE，不声称构建输入或包装稳定：
python -B -X utf8 -m native.validation.p10_package_windows_smoke --built-binary
# 需要可短暂显示窗口的独立测试桌面权限：
python -B -X utf8 -m native.validation.p10_package_windows_smoke '<输出的暂存目录>' --gui
```

脚本先复验候选，并只运行中文、空格临时路径下的复制件。若并行开发使构建输入变化而不允许暂存，可改用 --built-binary 验固定隔离目标目录的 EXE；结果明确标记没有验证稳定包。给进程最小 Windows 路径、独立 APPDATA/TEMP，不传 Python、Node、旧项目目录或 API 配置。以 `--check --new-library <绝对路径>` 首次建空库，再以 `--check --library <同一目录>` 重开，核对 schema 16、运行状态及 3.1.1；无库时用 --check 不写入，建库后用 --check 验证默认便携路径；无关已有目录必须拒绝且字节不变。只观察被启动进程的独立子树，命令行以 10 ms、窗口以 20 ms 为周期的快照不保证看到瞬时/脱离子进程，不能等同于完整 ETW 追踪。可选 \`--gui\` 在新临时目录无参数启动两次，等待本次启动 PID 的可见候选窗口及 WebView2，核对所有权后只向该窗口发送关闭事件；不点其他窗口，不启动安装器。

发行门还须在干净的两代 Windows VM 各做一次从同哈希 exe 的真实无参数双击和重开：WebView2 缺失分开记录、不得静默安装；默认只在 exe 旁创建新 `MathBank-data`、系统上原有用户库与凭据不变；ASCII、中文空格、只读介质及错误目录分别检查。核对窗口实际可用、题库图片/公式、关闭后无残留进程；用进程创建审计/ETW 单独排除 Python/本地服务，不靠一次命令行自检断言 GUI/进程树全通过。可选导出工具缺失应明确报不可用，不能退回 Python。未经授权不连真实模型，不安装发行运行库、不覆盖旧应用。

## macOS：每架构实机待验

- 各在当前最低支持版本及一款最新版本的 **Apple Silicon / Intel** 实机或原生架构 VM 验证。静态样例和 Windows 的 Rust Darwin target 不能代替 macOS SDK、dyld 或 WebKit 实测。构建结果为单架构 `.app`，不宣称 Universal。分别验 `file`、`otool -L`、`plutil -lint` 与入口执行位。
- 将 `.app` 复制到中文空格临时位置，使用单独验收 OS 账号及 `--new-library` 路径。实际从 Finder 打开，证实遇到缺数据时只创建当前标识下的目录，不访问旧题库；重开、图片/数学预览、保存权限、独立用户目录及真实进程树都要逐项核对。未签名候选只允许在获批准的测试环境运行，不指导用户绕过 Gatekeeper。
- 签名、公证、staple、Gatekeeper、最终发行文件白名单/哈希、旧用户迁移和 clean install 都是后续独立发布门。本次未执行、不借实验通过暗示已发布。
