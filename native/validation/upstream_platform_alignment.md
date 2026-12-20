# 上游 README、macOS 启动器与 CI 对齐

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

对照只读取官方固定锚点 `d63496f1fed2dbcb891cac176ecb3d2d5f0212b3`；
原生试用参照为 `cb2a1e1`。原始 Python 行为冻结点仍为
`7522ac3aa20f3cfe58eec81697a5934f3568fe8a`，不因本次比较改变。
官方已发布的 V3.1.1 ZIP、官方锚点的源码、以及本分支原生候选是三个不同对象。

| 上游提交及具体改动 | 判定 | 原生分支处理 |
|---|---|---|
| `2818807`：精简中英文 README，补按步骤录题/组卷指引，更新深海蓝截图及 QQ 群入口 | **保留等效说明；部分不适用** | 原生文档已有入口、隔离库、组卷及复跑说明。可沿用简明教学步骤的表达方式；不覆盖 P4/P5 历史及 P10/P11 原生试用范围，不用 Python 网页截图、社群入口或旧下载地址证明原生 UI/发行。 |
| `e4491a0`：仅给官方下载的旧 macOS `.command` 补系统首次运行确认指引 | **不适用** | 不将旧脚本的提示处置带到未签名的原生 `.app`，不指导改变系统安全设置。原生签名、公证和 Gatekeeper 实际验收独立挂起。 |
| `d63496f`：源码 macOS launcher 优先复用可用项目 venv 和缓存；否则按 Intel/Apple Silicon 选取并核验固定 CPython 3.15.3，在同卷暂存后安装；锁住下载，失败恢复原 venv，先 ensurepip、只装 wheels | **不适用；保留等效原则** | 这是保留的 Python 源码入口能力，不是 P10 原生 Tauri 桌面依赖。原生按目标平台验包、使用系统 WebView/WebKit，并保留固定候选、旧包和已验证的备份回退；不加入运行时下载、Python/uv、自动安装、FastAPI 或桥接。官方 README 仍明确区分已有 V3.1.1 ZIP 的 Python 准备与源码后续行为。 |
| `d63496f`：更新 Python 锁中 lxml、Pydantic、pydantic-core、typing-inspection；应用 CI 增 Ubuntu CPython 3.15 与 macOS 15/CPython 3.15，wheel-only 安装；增加 bootstrap/Python 3.15 PDF AST 兼容回归 | **不适用；验证原则已适用** | 不替换本分支冻结的 Python 对照、旧启动器/锁、现有 CI 或发布流水线。原生分别核对锁定构建输入、PE/Mach-O 架构及运行时，Python/Node 若用于开发机验证不能算客体运行依赖；上游一项 macOS Python CI 不能当作两种架构的原生运行结果。 |
| 设备与发行边界：新原生 macOS 的首次运行、回退、干净系统与原生签名 | **未验证** | 本轮只读比较，没有运行两个 macOS 架构的原生 `.app`、干净客体安装、签名或发布。早期用户反馈和已固定哈希的 Windows 验证仍按各自原有范围，不外推至新构建或新架构。 |

面向试用用户，优先读[原生候选包装与平台矩阵](../packaging/README.md)、
[P10 证据和兼容边界](p10_status.md)及[P11 平台门槛](p11_platform_gate.md)。
这份对照不是正式切换许可，不读取或迁移真实题库，不导入上游启动程序、
二进制运行时及界面素材，也不更新旧发布链接。
