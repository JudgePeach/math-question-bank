# P10 网页分享包上传（Windows 本机验收）

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

已登记的隔离题库，通过 Axum 的旧 `POST /api/library-transfer/import` 与 `POST /api/library-transfer/tasks/import` 直接接收 multipart ZIP。要求同源和本地令牌，不开放外部监听。桌面 IPC 仍有自己的消息上限；网页接受大包不等于 IPC 也能上传。

- 接收门与旧实现一致设三位；总请求最多 513 MiB，ZIP 本体最多 512 MiB，另外约束 1 MiB 表单开销及 4096 B 单文本字段。接受普通浏览器 multipart 和 chunked 请求，只接受旧字段并拒绝重复字段。不把文件名用作磁盘路径。
- ZIP 分段写到隔离库内自有暂存文件，经完整 HTTP EOF、内容长度（如提供）、SHA-256 和 fsync 后才交给原导入事务；后台入队前同卷无覆盖接手，保留原 UUID、摘要、重复导入确认、备份和数据库提交。不会通过 EOF 未到的 multipart 尾标提前提交。
- 上传中断、异常或超限不会入库、不创建分享任务，删除本次自有暂存文件。在持运行锁的重开中只核对自有暂存目录内匹配机器名的普通遗留文件，不经过重解析点或清理别处。耐久接手后丢失 HTTP 回复仍须查询原任务，不能假称已撤销。
- 每次读取一个 64 KiB slice，并限制扫描中尚未暂存的前缀、头段和尾段，避免 multipart 解析器因很多现成块一次性缓冲整包。使用临时磁盘复制和验证，不把 512 MiB 读回 `Vec`；磁盘不足等失败用安全信息报告，没有性能承诺。

验证（Windows x64 本机、合成库、无正式服务）：

```text
cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-api --lib small_archive_and_envelope_limits_fail_independently_and_cleanup
cargo build --locked --offline --manifest-path native/Cargo.toml -p mathbank-cli --bin mathbank
python -I -B native/validation/p10_share_upload.py native/target/debug/mathbank.exe
```

实连接测试复制并记录本次原生 CLI 的 SHA-256，处理有效的 65 MiB 合成分享包，核对题数与落库摘要。另测正常 chunked、重复派发与确认、超大声明及超大无长度表单、未知字段、传入一半和完整 multipart 但缺 HTTP EOS 两类断开，检查 SQLite 回执、原任务与暂存清理。缩小配额用于单独覆盖文件上限、总量及表单开销，不把未实际接收过的 512 MiB 称为验收。并发三位和停止请求行为另见真实端口烟测。macOS 真机及真实资料均未验收。
