# P10 六条同址 HTTP 契约复核

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

Windows 实测：从冻结提交 `7522ac3aa20f3cfe58eec81697a5934f3568fe8a` 提取源码，在一个合成库上运行真正的 Uvicorn；另一个合成库由 Windows 候选程序创建，实际运行 `mathbank serve` 的 Axum。两端只绑定数值回环，无真实模型、真实题库或外部网络调用。运行脚本把传入的 exe 固定复制到私有目录，不受并行构建覆盖影响。第三方 Python 依赖属于冻结端及测试驱动，不是原生包依赖。

| 方法和路径 | 已核对 |
|---|---|
| POST `/api/heartbeat` | 无令牌仍可请求；JSON 状态与在请求时间窗内的 Unix 秒浮点时间戳。冻结源码的旧看门狗线程未启动；此项不宣称有旧自动休眠或关机回归。 |
| GET `/api/version` | 3.1.1、repo、真实隔离目录摘要、稳定实例 ID、`.git` 有无的显示标志。仅在验证各自正确后规范化动态 ID（冻结实例值为 32 位 hex，本次 Axum 构建的实例值含 UUID 分隔符）；不依赖联网更新。 |
| GET `/api/paper/reference-exams` | 空库；完整 19 题卷、散题、最近年份、模拟标签排除、题型/教学难度和主／辅考点。仅本地证据，不说明来源已经权威核验。 |
| POST `/api/knowledge-points` | JSON 形态、未授权、版本冲突、三个正式提交及回读、别名路径验证、Unicode 全折叠冲突不插入、外键检查，以及提交后的四个派生文件再生成。 |
| POST `/api/upload` | 同名 part 采用最后一个；忽略无关字段；缺失／字符串 part 的 422 形态、空或无效文件、令牌，及原名、实际 PNG MIME／尺寸／逐像素 RGBA。 |
| POST `/api/upload/batch` | 字段重复、多图路径基名、尾首空白、重复（含 Unicode 折叠）、数量、坏图回滚、映射和逐图 PNG 回读。同输入不改变图片顺序，且拒绝结果未新增资产。 |

首跑 `six-5vf7o5d3` 的 45 项有 30 项差异（连带受错误插入影响的后续步骤计入）。修后 `six-vputk57p` 与独立文件名复跑 `six-wbwipxw0` 都是 45 项零差异；被测 CLI SHA-256 为 `52e6a61a4537e5c51728595bb8dbdd98a93c57c07d81e33713f16642f55a0835`。报告及合成输入只写入忽略目录 `.system_generated/native-validation/p10-six-http-draft/`。

复跑：

    cargo build --locked --manifest-path native/Cargo.toml -p mathbank-cli --bin mathbank
    python -B -m native.validation.p10_six_http --cli <默认原生mathbank.exe> --desktop <原生桌面MathBank.exe>

边界：保留 Axum 的较严同源和响应安全头，不把旧回环服务行为推广为远程同等安全；文件系统失败不透出私有绝对路径。图片内容按解码 RGBA 校验，不保证不同 PNG 压缩器的字节相同，不对 JPEG 批量、坏 EXIF、超大输入和新编码做全量签收。知识点成功后在已有原生派生服务内做最佳努力，失败不回滚已提交的主数据；这与冻结版队列调度/大库延时不是同等证据。Unicode 冲突比较使用冻结 Python 3.11 的 Unicode 14 特殊折叠映射，不重写名称，也不是新版 Unicode 新码位的逐字符证明。此报告针对六条确切公开路径的样本，不代替全部 P10／P11 或双平台验收。
