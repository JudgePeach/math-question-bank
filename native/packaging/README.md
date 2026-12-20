# P10 原生桌面候选包装与验收

**仅供本机隔离候选验证。** `candidate.mjs` 生成最小候选，`installer.mjs` 在对应平台构建并核验本地安装包。两者均不签名、公证、发布或替换已安装程序和题库。包装使用 Node 22 或更新版本，无 npm 包依赖。桌面应用运行时无需 Node。Rust 的 `native_runtime.rs::VERSION`、Tauri 配置和 Windows 版本资源必须一致，当前是 **3.1.1**。

## 本地安装包

在干净的 Git 工作树根目录运行与本机匹配的一条命令。构建使用已有的 Rust 工具链、系统 SDK 和离线 Cargo 缓存。脚本先调用下文的最小候选构建和校验，再把成品放进 `Release_Output` 下的新目录。目录内还包含原始候选的 `CANDIDATE-MANIFEST.json` 和安装包及清单的 `SHA256SUMS.txt`，二者均在包外。请保留独立备份，使用专门的试用环境验收。

| 平台 | 命令 | 额外条件 |
| --- | --- | --- |
| Windows x64 | `node native/packaging/installer.mjs windows` | 标准程序目录中的 Inno Setup 6，已用 6.7.1 验证 |
| Apple Silicon 或 Intel Mac | `node native/packaging/installer.mjs dmg` | 本机架构的 Node、Rust、Xcode 工具链和系统 hdiutil |

Windows 安装向导仅安装当前用户的主程序，提供开始菜单入口和可选桌面快捷方式。选择不存在的新目录。相同构建已登记或路径已占用时会拒绝安装。无参数首开在程序旁创建 `MathBank-data`，卸载保留其中的数据。安装器不会下载 WebView2 或启动主程序。构建脚本会执行刚生成的安装器的 `/VerifyMathBank` 模式，只将内置程序提取到临时目录并核对 SHA-256，然后在进入安装前退出。这个步骤不覆盖安装、卸载或真实系统的运行验收。

Mac 脚本每次只生成当前 CPU 对应的单架构压缩 DMG，含 `MathBank.app` 和 `Applications` 链接。脚本用 `hdiutil verify` 检查镜像，再只读挂载，核对文件列表、摘要、执行位与链接，然后卸载本次挂载。请分别在两种架构的 Mac 上实测。不要覆盖现有应用或绕过系统保护。

## 入口和发版边界

- `native/client` 是真正的 Tauri 客户端，包名 `mathbank-desktop`，HTML、JS、字体等通过白名单嵌入可执行文件。P10 产品名 `MathBank`、独立识别码 `local.mathbank.desktop-p10`，避免与正式应用及旧试用配置冲突。
- `native/desktop` 渲染探针、`desktop_probe` 示例和旧嵌入式 Python ZIP 均不作为原生包装及验收证据。
- 最小候选只包括 Windows `portable/MathBank.exe`，或相应架构的 `MathBank.app/Contents/Info.plist` 和 `Contents/MacOS/MathBank`，另加包外 `CANDIDATE-MANIFEST.json`。目录内不许有题库、凭据、测试、上传图、WebView 缓存或泄漏的源码目录。可执行文件的 SHA-256、CPU、GUI 子系统、程序/产品版本、动态依赖及清单须互相对应。
- 当前最小候选 **不包含 MuPDF**。生产分发前检查 SDK 许可、加载路径及目标平台的可信、固定哈希的依赖；不能从本机 PyMuPDF/VC 安装中自动拷运行库。WebView2 Runtime 和适用的 Microsoft 运行库是 Windows 先决条件；纯 Rust 桌面不等于不依赖系统 WebView。Apple 平台需要系统 WebKit，未核验的非系统 Mach-O 依赖直接阻断。XeLaTeX、Pandoc 等按 P10 迁移结果作为可选功能或另行验收，不随最小候选安装。

## 构建与静态检查

只在对应的操作系统和本机 CPU 架构上构建。首次依赖准备、工具链与 SDK 安装不是此脚本的职责。

```text
node --test native/packaging/candidate.test.mjs
node native/packaging/candidate.mjs build --target x86_64-pc-windows-msvc
# 在对应架构/版本 macOS 上分别构建：
node native/packaging/candidate.mjs build --target aarch64-apple-darwin
node native/packaging/candidate.mjs build --target x86_64-apple-darwin
node native/packaging/candidate.mjs verify <输出的暂存目录>
node native/packaging/candidate.mjs inspect-binary --target <目标> <可执行文件>
```

- 使用 `cargo build --release --offline --locked --target … -p mathbank-desktop --bin mathbank-desktop`；编译缓存位于 `native/target/p10-package-release`，候选只能写入新 OS 临时目录。构建 stdout 只返回该绝对路径；编译日志走 stderr。拒绝脏工作树，除非显式 `--dirty-validation`（清单标记为脏，不可当作锁定提交产物）。构建前后核对提交、版本、锁文件与公开构建输入哈希，不读真实题库或原图。
- 复现时记录 Rust 编译器/目标、Windows MSVC+Windows SDK 或 macOS Xcode+SDK、WebView2/OS 版本及宿主架构。两个干净检出分别构建，先比较清单中的来源与静态资源，再比较**未签名**二进制/包目录的 SHA-256。若哈希不同，检查调试路径、链接器时间戳/构建 ID 和 SDK，不宣称已字节级可复现。签名/公证后的文件另行记录、不能拿来证明未签名的一致。架构之间哈希天然不同，不混用。
- `inspect-binary --target <目标> <可执行文件>` 可以先只读检查单文件。Windows 同时读普通和延迟 DLL 导入，真实解析 `VS_VERSION_INFO` 固定版本资源；macOS 核对单架构 Mach-O、最低部署目标和动态库，验证 `Info.plist` 与可执行入口及版本对应。不接受用探针、DLL、错误 CPU 或不同系统的文件顶替。
- `verify` 只读，接受同版本的旧 v1 清单，stdout 为 JSON。Windows 还用系统自带 PowerShell 检查候选内的重解析点和拒绝已有证书表，不调用 Python。清单只证明**静态文件**，未执行它的 `runtime_native_verified` 恒为 false。验收结果另行保存；记录的来源不是官方签名，也不证明运行时不会动态调用宿主工具。

## Windows 10/11：无 Python 的隔离验收

验收应先复验候选，并只运行中文、空格临时路径下的复制件。给进程一个空的 PATH 目录及独立 APPDATA/TEMP，不传 Python、Node、旧项目目录或 API 配置。以 `--check --new-library <绝对路径>` 首次建空库，再以 `--check --library <同一目录>` 重开，核对 schema 16、运行状态及 3.1.1；无库时用 --check 不写入，建库后用 --check 验证默认便携路径；无关已有目录必须拒绝且字节不变。烟测跟踪自身创建的桌面进程和子进程启动事件，连迅速退出的解释器也会被拒绝；它先以独立的无害 `py.exe` 测试替身校验观测。Windows 仍可能搜索 System32，宿主上的启动器不会被修改。这个结果不代表宿主没有 Python，不代替干净系统或 ETW 验收。

发行门还须在干净的两代 Windows VM 各做一次从同哈希 exe 的真实无参数双击和重开：WebView2 缺失分开记录、不得静默安装；默认只在 exe 旁创建新 `MathBank-data`、系统上原有用户库与凭据不变；ASCII、中文空格、只读介质及错误目录分别检查。核对窗口实际可用、题库图片/公式、关闭后无残留进程；用进程创建审计/ETW 单独排除 Python/本地服务，不靠一次命令行自检断言 GUI/进程树全通过。可选导出工具缺失应明确报不可用，不能退回 Python。未经授权不连真实模型，不安装发行运行库、不覆盖旧应用。

## macOS：每架构实机待验

- 各在当前最低支持版本及一款最新版本的 **Apple Silicon / Intel** 实机或原生架构 VM 验证。静态样例和 Windows 的 Rust Darwin target 不能代替 macOS SDK、dyld 或 WebKit 实测。构建结果为单架构 `.app`，不宣称 Universal。分别验 `file`、`otool -L`、`plutil -lint` 与入口执行位。
- 将 `.app` 复制到中文空格临时位置，使用单独验收 OS 账号及 `--new-library` 路径。实际从 Finder 打开，证实遇到缺数据时只创建当前标识下的目录，不访问旧题库；重开、图片/数学预览、保存权限、独立用户目录及真实进程树都要逐项核对。未签名候选只允许在获批准的测试环境运行，不指导用户绕过 Gatekeeper。
- 签名、公证、staple、Gatekeeper、最终发行文件白名单/哈希、旧用户迁移和 clean install 都是后续独立发布门。本次未执行、不借实验通过暗示已发布。
