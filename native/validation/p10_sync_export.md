# P10 同步分享包 HTTP 验收

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

- 保留 `POST /api/library-transfer/export`，仅 Axum 在既有本机授权和请求限制之后，按已验证文件长度流式返回 ZIP。既有 IPC 调用和大份分享包「后台导出 → 另存为」不变。浏览器不借用 IPC 的 64 MiB 响应限制，分享包自身仍受 512 MiB ZIP、1 GiB 解压体积、逐件图片以及 50,000 道题边界约束。
- 请求只接受 `question_ids` 和 `source_keywords`。勾选顺序、缺失题号报告、空条件、字面来源关键字、可选 `source_keywords: null` 与冻结对照。题目选择和归档读取固定同一 SQLite 只读快照，原生图库支持安全来源的本地、保留或外置图片句柄，不隐式恢复或回填图片。不从临时下载改写原题、记录或图。
- 归档写入私有匿名文件，完成 ZIP、清单、SHA-256 和图片校验后才发送成功头。文件由响应持有，Windows 最后一个句柄关闭即删除；生成期间掉线在批次 / 数据读写 / 校验边界取消，下载期间释放文件和许可。单份同步请求占用一个专属许可，尚未完成时返回 503。支持旧文件响应的单段、多段、If-Range、400 和 416；导出名为 `MathBank-{count}questions-{UTC}.zip`。ETag 使用实际归档摘要，和冻结版的文件元数据散列不同；等价的是字节范围和验证器语义，不要求两种压缩实现产生相同字节。
- 构建：`cargo build --locked --manifest-path native/Cargo.toml -p mathbank-cli`。用 `python -B -m native.validation.p10_sync_export <新构建的mathbank路径>` 从两个一次性合成库比较冻结和原生端点。测试驱动的 Python 不在子进程 PATH；检查约 73 MiB 文件的实际线上流、CRC、图片摘要、生成/发送中断以及错误形状。运行 `cargo test --locked --manifest-path native/Cargo.toml -p mathbank-backup synchronous_tests` 在归档搬运中注入取消并核对文件清理。结果只保留在忽略的验证区，不是发布签收。
