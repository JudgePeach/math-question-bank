# P7–P9：在隔离题库验证原生工作流

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

验证数据与未通过的门槛见 [Windows 验收记录](p7_p9_windows_results.md)。

本说明仅针对 `codex/rust-tauri` 的 Windows 试用分支。原版启动器、正式数据库、版本号、发行包和默认云处理流程不变。Python 兼容入口仍然存在；“Rust 已执行某一步”不表示整个旧工作流已经等价。不要用正式库、原始上传目录、真实模型密钥或带个人数据的试卷验收。

## 启动与撤回

在工作树根目录，以原有 Python 验证环境和 Rust 工具链执行：

```powershell
cargo build --locked --manifest-path native/Cargo.toml -p mathbank-desktop --bin mathbank-desktop --example desktop_probe
python -B -m native.validation.desktop --native-writer
```

使用程序输出的 `p5-…` 实验库名代替启动参数 `--native-writer` 为 `--reuse p5-…` 即可重开同一副本。这里没有初始化或导入正式库的步骤。关闭实验窗口即可退出；重新打开时，模型和导出试用开关恢复关闭。某项实验失败不会触发 Python 或供应商重发。

默认构建不链接 MuPDF，PDF 核对明确报不可用。要验证 PDF，用**已有且匹配的本地原生 SDK** 构建；本机测试用 PyMuPDF 同版本附带的头文件、导入库与 DLL（业务渲染由 Rust 调 C，不调用 Python 解析器）：

```powershell
$env:MATHBANK_MUPDF_SDK=python -B -c "import pymupdf;from pathlib import Path;print(Path(pymupdf.__file__).parent/'mupdf-devel')"
cargo build --locked --manifest-path native/Cargo.toml -p mathbank-desktop --features mupdf --bin mathbank-desktop --example desktop_probe
python -B -m native.validation.desktop --native-writer --mupdf-sdk "$env:MATHBANK_MUPDF_SDK"
```

XeLaTeX、Pandoc 和 PDF 光栅化工具必须已在本机正确安装。缺组件或拒绝危险/未支持的排版时给出可读错误，不自动下载，不把原文成功写出冒充生成 PDF/Word 成功。

## 用户入口与保真边界

- **当前主线。** 解题、单题 OCR、手动 TikZ、文字分类和试卷导出默认使用原生引擎，设置页不再提供启动开关。组卷默认本地筛选，按需选择「模型复核」并确认发送候选题文字。验证使用回环回放，未接入付费账号。首次流式输出按事件序号送达。取消与重启后查询原 UUID，不因读取超时重放。近期记录仅保存编号、类型、时间，不保存题目或密钥。遇到“结果未知”，先查原任务，不应再次提交相同付费动作。
- **导入中心 → 本地读取原件。** Markdown、TeX 读取原文、识别中文编码；可由教师明确添加配图。严格按编号、选项、答案和图片映射构造可核对草稿。不明确的材料保留原文并停止，不猜一个“看似成功”的题数。DOCX 保留结构、XML 来源区间、原始图片/嵌入对象及其摘要；不能忠实解释的 OMML、MathType、继承样式等须人工复核。PDF 由原生 MuPDF 提取文字、坐标和裁图，页失败不吞掉其后的页。计算出的题卡均不是确认的题库记录。批量保存由原有题卡复核入口完成。
- **可选模型复核。** 与本地读取分开；Markdown/TeX 分组必须覆盖原文片段，不能接受模型新增文字或替教师补答案。PDF 转录和对照原图是两次独立操作；缺页、图片归属不确定、审查不完整或两次结果不一致时，不替用户采纳。现有云 PDF 接口、本地旧工程兼容读取、Word 混合识别流程不因实验开关被冒充为原生。
- **组卷。** 原生读取参考卷、记录和选题范围。题型、分值、留白、引用和 A4 编辑仍走原界面。本地筛选不调用模型，不标作 AI 评估。文字模型选题不冒充图像、答案、学科标准全文的验证。导出前端仍是原来按钮；原生模式从隔离库重读题目、校验素材，再生成源包/PDF 或可编辑的 DOCX，带预检编号与公式回退数量。未覆盖的复杂 TeX/版式应显示诊断，不能静默转成普通文本。

## 重做验证（均从仓库根目录运行）

```powershell
# 带 SDK 的运行需给测试进程找到匹配的 DLL；只修改本终端环境。
$env:PATH=(Split-Path -Parent $env:MATHBANK_MUPDF_SDK)+';'+$env:PATH
cargo test --locked --manifest-path native/Cargo.toml --features mathbank-api/mupdf
cargo build --locked --manifest-path native/Cargo.toml -p mathbank-document -p mathbank-api --example p8_word_probe --example p8_word_route --example writer_probe
node native/validation/p7_client_test.mjs
python -B -m native.validation.p8_import_parity
python -B -m native.validation.p8_word
python -B -m native.validation.p8_pdf_fidelity
python -B -m native.validation.p9_selection
python -B -m native.validation.p9_selection_ai
python -B -m native.validation.p9_standards
python -B -m native.validation.desktop --native-writer --validate --mupdf-sdk "$env:MATHBANK_MUPDF_SDK"
```

各脚本的 module docstring/帮助列出需要先构建的例子或显式开启的本机工具；Word COM 实物验证仅对本项目合成的无宏文件，在独立只读窗口进程执行。PDF 使用同版本 MuPDF 的两条独立接口作差分，不是不同渲染内核互证。

**不能据此签收：** 正式库切换、P10/P11、发行许可/打包、Intel Mac 和 Apple Silicon Mac 真机；真实供应商持续在线行为与全部复杂教育文档/公式也不在本机合成样本的证明范围内。保留兼容路径和逐项复核门槛。
