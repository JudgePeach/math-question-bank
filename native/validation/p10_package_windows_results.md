# P10 包装阶段证据（Windows，2026-12-19）

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

仅本地隔离验证，**不等于已发布或可覆盖正式安装**。未调官方版本、未创建分发 ZIP/MSI/DMG、未启动安装器、未复制正式题库、未用真实凭据。详细流程见 [打包与验收](../packaging/README.md)。

| 项目 | 已核对 |
| --- | --- |
| 真正编译目标 | `native/client` 的 `mathbank-desktop`，`--release --offline --locked --target x86_64-pc-windows-msvc`，非 P0 渲染探针、旧 CLI 或 Python 桥。 |
| 真实 PE | PE32+、x86_64、Windows GUI 子系统。独立解析 `VS_VERSION_INFO` 得到 FileVersion / ProductVersion 均为 `3.1.1.0`；Windows 文件属性另得 `3.1.1`，ProductName `MathBank`。静态普通/延迟 DLL 中没有 Python ABI；当前最小验证件不带 MuPDF。 |
| 限制 PATH 自检 | 从中文、空格临时目录内的 EXE 复制品运行，程序子进程的 PATH 仅 Windows 系统目录。缺库只读自检拒绝且不创建文件；明确新建、重开、回读默认便携路径、schema 16 和当前版本均通过。既有无关目录拒绝，哨兵文件字节不变。 |
| 首开/重开真实窗口 | 不传参数启动两次，均出现 `MathBank · 原生候选版`，并观测到本次进程树中的 `msedgewebview2.exe`。只按本次 PID/窗口句柄发送 WM_CLOSE；都退出为 0，已观察的 WebView2 子进程均退出。关闭后默认库健康。没有系统级 ETW 或完全排除短命/脱离进程的声明。 |
| 合成包守卫 | 四组通过：PE 资源/常规及延迟导入，macOS 两架构和部署目标，精确包树/确定性清单/篡改/链接，以及拒绝旧 Lab 配置和错版号。 |

真实窗口及自检这轮的 **编译物** SHA-256：
`3b4fee73d8042361f493f5a28a7760b1d4f0a879929a936a9a021c1810e07c7b`。
并行开发期间源码发生变化，守卫没有把该编译物冒充输入稳定的候选包。
`--built-binary --gui` 的结果明确标记 `stable_staging_verified:false`。

**尚待独立签收**：以冻结源码做最终包两次干净构建及哈希比对；其他 Windows 10/11 干净机器/WebView2 缺失的实测；Mac Intel、Apple Silicon 真机 .app、签名、公证及 Gatekeeper。Mac 合成文件检查只覆盖格式守卫。
