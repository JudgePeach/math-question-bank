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

当前检索入口是 `mathbank search <现有 Schema 16 隔离库的绝对目录>`；不需要 Python 或启动服务。默认输出 Markdown（每页 50 条，默认不显示答案）；JSON 默认每页 20 条，返回候选摘要。保持可重复的 `--include`、`--exclude`、`--knowledge-point`，以及显式 `-n -1` 的第一页全量入口。网页题号 `--seq-nums` 与内部 ID `--ids` 不混用。JSON 参数错误用 stdout 返回 `{"status":"error","error":{"type":"…","message":"…"}}`，退出码 2；未命中仍退出 0。读取不会创建数据库、应用迁移、写回配置或恢复图片。

可选本机网页服务须显式运行：`mathbank serve <绝对隔离库目录> [--port <1..65535>]`。只监听回环地址；与只读检索是不同进程入口。按需构建 `-F mupdf` 时，使用经过验证的匹配 SDK 并遵守 MuPDF 运行库和发行边界。

使用合成库执行上面的命令，并按[原生验证索引](../../validation/README.md)验证当前版本。历史 Python CLI 与比较驱动仅在单独固定工作树 `9ffe3ee54430db0b7055ddc6a61da27410180cff` 复验，不能从当前 `main` 执行或作为运行依赖。历史报告的隔离 PATH 和 PE 检查不等同于在干净 Windows 或 macOS 实机上验收；旧库只做经明确批准的独立副本迁移，不接管原目录。
