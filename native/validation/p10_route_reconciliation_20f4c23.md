# P0 108 条最终快照差分（20f4c23）

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

仅 Windows 隔离库的证据。判定顺序：自动框架文档独立；已知具名业务/传输契约缺口优先；余下有明确旧样本对照才计具体冻结；最后余下都是已有同址未整体验证。
这里的“具体冻结对照”计确实出现于各专项的端点，不表示全输入域、全输出字段、完整 Axum 回归、真实模型或正式版签收。传输限额按其已知公开合同（如 512 MiB ZIP 与 FileResponse）列为差异，不外推每个 JSON 入口。
旧 URL 的同名新入口、显式别名与新业务流程不能替代旧契约。未声称冒烟请求数可换算成冻结端点总数。P3/P5 继承证据和 P10 证据分别标注。

明确未等价：**46** | 具体冻结对照：**42** | 原生同址、待旧契约整体验证：**12** | 未替换的 FastAPI 自动文档：**8** | **总计 108**。
其中明确未等价：显式 501 28 条；其他原生同址但已知旧行为或响应差异 18 条。

## 明确未等价（46）

| 方法 + 冻结路径 | 可复核判定 |
|---|---|
| `GET /` | 旧 HTML 下发 local_token Cookie、mtime cache-busting 与旧 QA 可见性；原生直接注入 bootstrap/same-origin token，不发旧 Cookie。网页已通过本机冒烟，不等旧 HTML 启动契约。 |
| `POST /api/ai/classify` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/clear-temp-crops` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/draw_tikz` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/draw_tikz_from_image` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/manual-crop-pdf` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/parse-paper` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/ai/solve` | 旧地址的普通成功与真实 SSE/断线/去重已测试；供应商/协议覆盖和合法前置模式有限，未保留全部旧错误、截断/回退语义。 |
| `POST /api/correct_tikz` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `GET /api/document-projects` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `DELETE /api/document-projects/{project_id}` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `GET /api/document-projects/{project_id}` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `POST /api/document-projects/{project_id}/analyze` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `PUT /api/document-projects/{project_id}/draft` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `POST /api/document-projects/{project_id}/fork` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `POST /api/document-projects/{project_id}/open` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `POST /api/document-projects/{project_id}/resume` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `GET /api/document-projects/{project_id}/source` | 501；没有旧持久工程同契约。后续计划显式只读历史 list/source，不纳入本提交；detail 仍未等价。 |
| `POST /api/library-transfer/export` | Rust 64 MiB 以内以 JSON 外二进制返回，但缺旧 Content-Disposition 且受 64 MiB 下载上限；旧无该内存响应门槛。 |
| `POST /api/library-transfer/import` | 旧支持 512 MiB ZIP，Axum 请求体上限 64 MiB（含 multipart 封装）。P6 双向格式验证不覆盖这一 HTTP 差异。 |
| `POST /api/library-transfer/tasks/import` | 同样由旧 512 MiB 变为 Axum 请求体 64 MiB，不算异步入口等价。 |
| `GET /api/library-transfer/tasks/{task_id}/download` | 20f4c23 内存读档上限 64 MiB，缺旧 Content-Disposition / Range。后续计划真流式及单范围，未计且多范围仍需验。 |
| `POST /api/ocr` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/paper/ai-select` | 501；原生实验别名、局部流程或新协议不能替代旧地址和行为。 |
| `POST /api/paper/export/word` | 有 Pandoc 的配对/单份 DOCX+OMML 实物对照，显式 raster 也已验证；无 Pandoc 默认模式 503，区别于旧尝试公式图片后仍出件。 |
| `POST /api/render_tikz` | 仅允许安全静态子集；语境、标签复核/自动调整明确 422。安全小三角真编译与图回读通过。 |
| `POST /api/runtime/pandoc/install` | 缺组件明确 409，不执行旧 202 自助下载安装。 |
| `GET /api/runtime/pandoc/install/{task_id}` | 永久 404，无可轮询原生安装任务。 |
| `GET /api/runtime/pandoc/status` | ready 状态专项对照通过；旧安装进行中的 queued/downloading/verifying 与 missing 下载大小不再报告，原生 path 固定空以免泄露。 |
| `POST /api/shutdown` | 旧成功带 message，重复可回 already_stopping；Axum 成功仅 status，繁忙时另有 409。启动实例与 token 安全测试已通过。 |
| `GET /api/storage/status` | 配置了外置卷时仍只回 enabled:false 与停服维护；旧在线存储状态聚合不可用。 |
| `GET /api/tasks/by-request/{client_request_id}/status` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `POST /api/tasks/cancel-by-request` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `POST /api/tasks/{task_id}/cancel` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `POST /api/tasks/{task_id}/resume` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `POST /api/tasks/{task_id}/retain` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `GET /api/tasks/{task_id}/source` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `GET /api/tasks/{task_id}/status` | 501；没有旧持久导入任务生命周期；P7 的 UUID 模型回执不是旧任务 API。 |
| `POST /api/upload/docx-task` | 501；P8 原件预览、草稿与阶段审批非旧持久批处理。 |
| `POST /api/upload/pdf-task` | 501；P8 原件预览、草稿与阶段审批非旧持久批处理。 |
| `GET /api/version/check-update` | 501；无旧更新查询。 |
| `GET /apple-touch-icon-precomposed.png` | 已提供嵌入资源与 MIME，旧显式 Cache-Control: no-cache, no-store, must-revalidate / Pragma / Expires 无等价设置。 |
| `GET /apple-touch-icon.png` | 已提供嵌入资源与 MIME，旧显式 Cache-Control: no-cache, no-store, must-revalidate / Pragma / Expires 无等价设置。 |
| `GET /favicon.ico` | 已提供嵌入资源与 MIME，旧显式 Cache-Control: no-cache, no-store, must-revalidate / Pragma / Expires 无等价设置。 |
| `GET /favicon.svg` | 已提供嵌入资源与 MIME，旧显式 Cache-Control: no-cache, no-store, must-revalidate / Pragma / Expires 无等价设置。 |
| `GET /healthz` | 旧 PDF 检查器版本可非空，原生固定 null；失败体与检查字段细节有差异。已见真实 200/schema 16，不计原契约达标。 |

## 具体冻结对照（42）

| 方法 + 冻结路径 | 可复核判定 |
|---|---|
| `GET /api/agent/assets` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/capabilities` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/knowledge-points` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/questions` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/questions/batch` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/questions/{question_id}` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/agent/questions/{question_id}/assets` | P10 Agent：冻结 18 组 status 与完整 JSON；7 路都参与，另有真实 Axum 回环子集。 |
| `GET /api/categories` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/config/curriculum-presets/{version}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/config/metadata` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/config/metadata` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/config/sub-knowledge` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/format/fractions` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/knowledge-points` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/paper/export/bundle` | P10 试卷专项：ZIP/PDF/预检的类型、附件结构、实际页尺寸/内容/答案隔离及报告旧来源回读，非逐字节、非全模板。 |
| `POST /api/paper/export/pdf` | P10 试卷专项：ZIP/PDF/预检的类型、附件结构、实际页尺寸/内容/答案隔离及报告旧来源回读，非逐字节、非全模板。 |
| `GET /api/paper/export/preflight/{report_id}` | P10 试卷专项：ZIP/PDF/预检的类型、附件结构、实际页尺寸/内容/答案隔离及报告旧来源回读，非逐字节、非全模板。 |
| `POST /api/paper/export/tex` | P10 试卷专项：ZIP/PDF/预检的类型、附件结构、实际页尺寸/内容/答案隔离及报告旧来源回读，非逐字节、非全模板。 |
| `GET /api/paper/questions` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/paper/save` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/papers` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `DELETE /api/papers/{paper_id}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/papers/{paper_id}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/questions` | P3 使用冻结万题 api.json 对照 GET 分页、全文及单值筛选。20f4c23 保留 reader/web 路由逻辑；不是最终 Axum 逐用例重跑。 |
| `POST /api/questions` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/questions/association-candidates` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/questions/check-duplicates` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `DELETE /api/questions/{question_id}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/questions/{question_id}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `PUT /api/questions/{question_id}` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/questions/{question_id}/associate` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `DELETE /api/questions/{question_id}/associated` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/questions/{question_id}/associated` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/questions/{question_id}/delete-impact` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/questions/{question_id}/figure_align` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/questions/{question_id}/figure_layout` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/settings` | P10 文档专项：冻结 FastAPI 15 组完整 JSON／状态，包括表单例与 Multipart 源上传。 |
| `POST /api/settings/save` | P10 文档专项：冻结 FastAPI 15 组完整 JSON／状态，包括表单例与 Multipart 源上传。 |
| `GET /api/sources` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `GET /api/stats` | P5 冻结配对请求命中这 26 路：同成功状态、正常化 JSON 与 13 表/图片数据库完整性；P7–P9 记录 210 组通过。20f4c23 核心业务分派未变；不是最终 Axum 逐用例重跑。 |
| `POST /api/upload/markdown-source` | P10 文档专项：冻结 FastAPI 15 组完整 JSON／状态，包括表单例与 Multipart 源上传。 |
| `POST /api/upload/tex-source` | P10 文档专项：冻结 FastAPI 15 组完整 JSON／状态，包括表单例与 Multipart 源上传。 |

## 原生同址、待旧契约整体验证（12）

| 方法 + 冻结路径 | 可复核判定 |
|---|---|
| `POST /api/heartbeat` | 已经接同方法同 URL；已有实物或局部探针不等全接口差分。 |
| `POST /api/knowledge-points` | 已经接同方法同 URL；已有实物或局部探针不等全接口差分。 |
| `POST /api/library-transfer/preview` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `POST /api/library-transfer/select-ids` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `POST /api/library-transfer/tasks/export` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `GET /api/library-transfer/tasks/{task_id}` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `DELETE /api/library-transfer/tasks/{task_id}/confirm-import` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `POST /api/library-transfer/tasks/{task_id}/confirm-import` | P5/P6 有任务/包格式/桌面测试，未找到此公开方法的完整冻结交易对照。 |
| `GET /api/paper/reference-exams` | 已经接同方法同 URL；已有实物或局部探针不等全接口差分。 |
| `POST /api/upload` | 真实 IPC/图片归一化与访问验证，非完整冻结 multipart HTTP 比对。 |
| `POST /api/upload/batch` | 真实 IPC/图片归一化与访问验证，非完整冻结 multipart HTTP 比对。 |
| `GET /api/version` | 真实 Axum 200 与当前版本/项目 ID 冒烟，不是冻结完整响应对照。 |

## 未替换的 FastAPI 自动文档（8）

| 方法 + 冻结路径 | 可复核判定 |
|---|---|
| `GET /docs` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `HEAD /docs` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `GET /docs/oauth2-redirect` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `HEAD /docs/oauth2-redirect` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `GET /openapi.json` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `HEAD /openapi.json` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `GET /redoc` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
| `HEAD /redoc` | 仅 FastAPI 自动注册；Axum 未提供同端点。 |
