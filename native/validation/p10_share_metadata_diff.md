# P10 分享元数据与任务状态：冻结差分

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

冻结参考 7522ac3aa20f3cfe58eec81697a5934f3568fe8a。Windows 下将冻结 Python 源码用 Git 按路径解包到全新实验库，运行其真实 FastAPI；另一份全新实验库运行复制出的原生 Axum CLI，运行时 PATH 不含 Python/Node。本 Python 文件只是测试驱动。两边均只走数字回环，不读取本机正式题库或凭证。

## 复跑

先编译固定的 Rust 二进制，以实际要验的文件为参数。例如：

    cargo build --locked --offline --manifest-path native/Cargo.toml -p mathbank-cli --bin mathbank
    python -B -m native.validation.p10_share_metadata_diff --cli native/target/debug/mathbank.exe

完整响应、HTTP 状态、MIME、Cache-Control、Retry-After、二进制 SHA-256 和观察到的状态转换写入私有 .system_generated/native-validation/p10-share-diff-draft/results.json。可用 --strict 将任一观测差异（包括原生额外 no-store）变为退出失败。逐字段保持全量；只对实际时间/耗时、备份路径中临时根及时间/UUID 做标准化。不会忽略缺失字段、队列阶段、未知/失败、卷摘要、已选题目的排序或额外 Cache-Control。

三道题用真实旧/新接口写入。有效 ZIP 从冻结旧站真正异步导出并下载；两站先导入相同 ZIP，再用新的 UUID 重复提交形成真实授权暂存。确认后再次 GET、POST 等，不修改数据库或任务回执。真实成功流程最终两站均恰有七道题（种子 3 + 首次导入 2 + 经确认的再次导入 2），没有第三次导入。定时状态使用有上限的轮询观察，而非假定快速阶段必然可见。

## 修正前差分

基线初次 46 组；追加撤销 UUID 重传后共 49 组（48 组目标六方法、1 组支持性重复上传）。前一次完整实验表明两站都在真实业务上成功完成导出/严格确认，不能据此缩写为同契约。

| 冻结路由 | 同形部分 | 已实证差异及处理 |
|---|---|---|
| POST preview | 7 个成功 JSON 完整一致，包括顺序、缺号、分页、来源、知识点、对 %_ 的字面筛选，不返回答案 | 6 个 400 的详细 JSON/文案最初不同；按旧合法校验顺序与错误体补齐，仍保留更安全的 no-store。 |
| POST select-ids | 5 个成功筛选、实际导入后合并后的总量一致 | 4 个非法参数的错误体补齐，同样不移除 no-store。 |
| POST tasks/export | 新 UUID 202、相同请求 200、不同意图 409 | 成员换序旧 200/Rust 409；改稳定对象键排序，数组和值顺序不变，过往原始请求哈希仍只供已知任务查询。布尔/空 IDs 和空白来源旧立即 400/Rust 202 后失败；改为派发前校验。入队旧 current/total/updated_at 补实际记录。 |
| GET tasks/{task_id} | 真实完成、读取暂存及找不到/非法 UUID 的状态码基础行为已见 | 导出结果发布旧 download_url；内部摘要仍只用于验证文件，不泄露。公开旧字段投影和 404。运行中过渡期、进度及错误不能宣称全等；不捏造阶段计时或计数。 |
| DELETE tasks/{task_id}/confirm-import | 暂存首次取消都回 204 | P0 未知/重复取消 204，已经受理 409；保留私有取消墓碑但对公开状态隐藏，返回同类码。旧曾允许同一取消 UUID 再暂存，Rust 更保守：墓碑拒重绑，不共享或默默执行，保留审计记录。 |
| POST tasks/{task_id}/confirm-import | 真实暂存确认 202、成功后再查 200，证实一次入库 | 旧取消后 410，Rust 原为 200；更正。完成的备份布局不同，原生路径为相对且无绝对路径；保留真实备份，不伪造旧路径。 |

当前候选只承诺逐用例实测和修复范围。完整旧队列的排队并发语义、各阶段细粒进度/耗时、所有背景错误结构与实际产物仍要分开复核；严格全路由和发行未签收。


## 接线后实测

固定复制的 Windows Debug CLI SHA-256 为 e8dc89bcb1656c5c34d461a788ec9804760fd6177868f5e1ca957691323388aa。49 组全部完成，**42 组状态和完整 JSON 一致**，其中 **4 组同时响应头一致**。多数剩余头差异来自原生统一添加安全的 Cache-Control: no-store。

- 使用同一个真实任务 ID 换序 JSON 成员返回 200；换意图仍 409。三个无效请求返回 400，没有派发记录；实际完成导出状态包含旧式 download_url。
- 真实暂存看到相同整个 ZIP 的 SHA-256；确认只提交一次；取消阶段的 204/404/409/410 均观察到对应旧码。取消后重传的旧 Rust 200 已纠正为 409；Rust GET 不恢复旧服务的新暂存，保存私有墓碑并回 404。
- 剩余响应方面：成功完成后的原生具体进度/耗时和旧分阶段不同，不填假值；真实备份为 data_backup/pre_restore/，冻结版为 data_backup/snapshots/；无效 GET 任务 ID 的 400 错误文案也已复跑与旧版一致。完整旧契约不能签收。

### 六条的归类依据

按这份固定二进制计，成功/出错的对照均计同一组；下表的通过数指 status + 全部规范化 JSON，不含仅响应头差异。取消 UUID 的再次上传是独立辅助请求，不冒充六条之一。

| 路由 | 状态与完整 JSON | 归类建议 |
|---|---:|---|
| POST preview | 13/13 | 具体冻结样本通过；保留 no-store，未验证全筛选域。 |
| POST select-ids | 10/10 | 具体冻结样本通过；保留 no-store，未验证上限全部组合。 |
| POST tasks/export | 6/8 | 有 202、校验和去重通过样本；旧完成回放的精确计数/细粒耗时不同，不能签为全等。 |
| GET tasks/{task_id} | 5/8 | 实际完成的进度/耗时和已确认导入的真实备份路径不同；取消墓碑状态刻意隐藏。 |
| DELETE tasks/{task_id}/confirm-import | 5/5 | 具体冻结样本通过；额外 no-store、持久墓碑防重新借号。 |
| POST tasks/{task_id}/confirm-import | 3/4 | 真实确认与拒绝通过；成功后的重查仍存在与 GET 相同的真实进度/备份布局差异。 |

可加 --assert-candidate，允许上表列出的差异和已知额外 no-store，并在出现其他实际差异、取消 UUID 被重新接纳或下载入口丢失时失败。未测超大真实题库、全部错误/损坏/容量边界、macOS 或正式发行。
