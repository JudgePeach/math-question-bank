# Windows 答题卡独立预览回归

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

在 2964b83 Windows 便携版上，由实际组卷工作台的「答题卡 PDF 预览」按钮复现：XeLaTeX 已返回有效 PDF，但 Tauri 的任意弹窗保护让 `window.open` 返回 `null`，窗口未开，工作台仍报成功。

修复只接管工作台已有的 PDF 预览结果。桌面主窗把已编译 PDF 交给受限的本机预览窗；不向新窗口提供题库 IPC、不开放任意网址、不写临时 PDF，不修改试卷或答题卡纸型、编译及导出合同。普通浏览器继续使用其原有标签页预览。

Windows 复跑：准备独立的便携 exe、WebView2、可用 XeLaTeX（含现有考试模板的字体与工具），以及测试驱动 Python 的 `websockets`、Pillow、PyMuPDF。Python 工具仅作测试；原生应用不运行它们。

```powershell
python -B -m native.validation.p10_pdf_window "<2964b83旧MathBank.exe>" --baseline
python -B -m native.validation.p10_pdf_window "<修复后的MathBank.exe>" --evidence "<隔离测试输出目录>"
cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-desktop --bin mathbank-desktop
```

驱动只复制单个 exe，新建合成题库，不打开已有数据。用真实 WebView2 及当前测试进程的窗口 PID 检查主窗口与预览窗口同时存在、可关闭后再次打开、仍可在主窗操作；验证 A3 双面答题卡和 A4 试卷的 PDF 字节、页面结构与实际渲染像素，并检查 LaTeX ZIP 导出、任意弹窗仍受阻。运行时调试端口只属于测试进程，快捷方式或发行版不启用。同时核对 Windows 主窗口标题为 MathBank、页面不再显示「原生候选版」，且左侧不再出现把导航和工作台挤到右边的黄色说明块。兼容性和题库保护说明可在「系统设置 → 关于」查看；没有选择文件就点本地读取，仍会现场显示操作反馈。未在 macOS 真机验证这一修复。
