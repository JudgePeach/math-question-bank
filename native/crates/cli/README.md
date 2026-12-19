# 原生 MathBank CLI（隔离试用）

从工作区根目录编译：

    cargo build --locked --release --manifest-path native/Cargo.toml -p mathbank-cli --bin mathbank

Windows 示例（先使用合成库或明确的隔离副本）：

    native\target\release\mathbank.exe --help
    native\target\release\mathbank.exe search --help
    native\target\release\mathbank.exe search "D:\MathBank 隔离库" -q 函数 -n 3
    native\target\release\mathbank.exe search "D:\MathBank 隔离库" --seq-nums "#12,34" --profile teaching --format=json
    native\target\release\mathbank.exe search "D:\MathBank 隔离库" --assets --ids 12 --format=json

macOS 用原生编译生成的 `native/target/release/mathbank`，不加 `.exe`。此处不是 macOS 实机验收记录。

检索参数及输出与 `python -m scripts.search_questions` 兼容；将入口换成 `mathbank search <现有 Schema 16 库的绝对目录>`。默认输出 Markdown（每页 50 条，默认不显示答案）；JSON 默认每页 20 条，默认返回候选摘要。保持可重复的 `--include`、`--exclude`、`--knowledge-point`，以及显式 `-n -1` 的第一页全量入口。网页题号 `--seq-nums` 与内部 ID `--ids` 不混用。JSON 错误用 stdout 返回 `{"status":"error","error":{"type":"…","message":"…"}}`，退出码 2；未命中仍退出 0。读取不会创建数据库、应用迁移、写回配置或恢复图片。

可选本机网页服务须显式运行：`mathbank serve <绝对隔离库目录> [--port <1..65535>]`。只监听回环地址；与只读检索是不同进程入口。按需构建 `-F mupdf` 时，使用经过验证的匹配 SDK 并遵守 MuPDF 运行库和发行边界。

验证（Python 仅用于冻结参考进程与合成夹具，不是原生 CLI 的依赖）：

    python -B -m native.validation.p10_cli --binary native/target/release/mathbank.exe

验证会将 exe 单独复制到测试目录，从另一空目录运行，PATH 仅指向该空目录；Windows 另核对 PE 导入不引用 Python / Node。报告位于被忽略的 `.system_generated/native-validation/p10-cli-*` 下。此检查不等于在完全未安装 Python/pip/Node 的 Windows/macOS 真机上验收。原始 Python 源入口不改，旧库版本须通过明确、独立的新副本迁移。
