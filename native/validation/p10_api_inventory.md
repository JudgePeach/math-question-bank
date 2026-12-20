# P10 API 逐方法对照

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

审计截点：Windows 隔离工作树 f1f9a7f。冻结 P0 p0-_aapvdwd/routes.json，Python 7522ac3aa20f3cfe58eec81697a5934f3568fe8a。

**截点没有 Axum HTTP。** native/crates/api/src/lib.rs 的 Listener::resolve 只解析地址。Library::dispatch 是 Rust IPC 分派；native/client/src/bridge.rs::start/send 仍启动并检查 sidecar.py，缺口由 Python ASGI 提供；网页原 HTTP 仍由 FastAPI 服务。以下“同址”不是 HTTP 验收。

P0 共 108 个方法与路径；仅库 7、别名 13、同址 45、无 10、框架 8、部分 25。

* **同址**：Rust 相同路径及方法；请求/响应、错误码、并发与副作用待验。
* **别名**：仅原生实验 URL。**部分／仅库**：可复用，不是旧 HTTP 契约。**无**：没有原生对应。
* 前端列提供实际 JS 字面量引用，每路最多 3 条；不等于实测。相同路径不同方法需核对请求选项。无字面引用不等于未使用：工程与任务后缀常由 [document-import-session.js](../../static/js/document-import-session.js)、[document-import-queue.js](../../static/js/document-import-queue.js)、[import.js](../../static/js/import.js) 动态拼接；Agent 是外部客户端契约。
* OpenAPI 列为冻结静态声明（* 为必填）；SSE/二进制等实际返回不一定被自动文档描述，差异以处理器和客户端回放为准。

| P0 方法与路径 | Legacy 声明 | P0 OpenAPI 输入/状态 | 前端 JS 例证 | Rust | 差异／测试风险 |
|---|---|---|---|---|---|
| `GET /` | [main.py:913](../../main.py#L913) | 200 | — | 无 | main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。 |
| `GET /api/agent/assets` | [mathbank/agent_api.py:94](../../mathbank/agent_api.py#L94) | params ids* → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/capabilities` | [mathbank/agent_api.py:47](../../mathbank/agent_api.py#L47) | 200 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/knowledge-points` | [mathbank/agent_api.py:51](../../mathbank/agent_api.py#L51) | params q、version_code、compulsory、chapter、+3 → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/questions` | [mathbank/agent_api.py:61](../../mathbank/agent_api.py#L61) | params q、source、compulsory、chapter、+16 → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/questions/batch` | [mathbank/agent_api.py:87](../../mathbank/agent_api.py#L87) | params ids*、profile、include_answers、version_code、+1 → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/questions/{question_id}` | [mathbank/agent_api.py:98](../../mathbank/agent_api.py#L98) | params question_id*、profile、include_answers、version_code、+1 → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `GET /api/agent/questions/{question_id}/assets` | [mathbank/agent_api.py:108](../../mathbank/agent_api.py#L108) | params question_id* → 200、422 | — | 仅库 | search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。 |
| `POST /api/ai/classify` | [main.py:4545](../../main.py#L4545) | Form answer_markdown、content*、expected_version_code、quality、+1 → 200、422 | [client.js:99](../../static/js/client.js#L99)、[import.js:1767](../../static/js/import.js#L1767) | 别名 | transport.rs 的 /api/native-engine/...；知识点目录、细分证据和默认思考，需要验证人工修正与模型输出边界。 |
| `POST /api/ai/clear-temp-crops` | [main.py:8083](../../main.py#L8083) | JSON → 200、422 | [import.js:4368](../../static/js/import.js#L4368) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/ai/draw_tikz` | [main.py:2112](../../main.py#L2112) | Multipart context、existing_tikz、instruction、reference_image、+1 → 200、422 | [import.js:8446](../../static/js/import.js#L8446) | 别名 | transport.rs 的 /api/native-engine/...；图形支持收窄；未知计划保源并拒绝，不可假作同等图形。 |
| `POST /api/ai/draw_tikz_from_image` | [main.py:2210](../../main.py#L2210) | Form image_path*、latex_content；params X-Local-Token → 200、422 | — | 别名 | transport.rs 的 /api/native-engine/...；严格本地引用图片；核对 multipart、输出模式和形状限制。 |
| `POST /api/ai/manual-crop-pdf` | [main.py:5378](../../main.py#L5378) | JSON → 200、422 | [import.js:4037](../../static/js/import.js#L4037) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/ai/parse-paper` | [main.py:4886](../../main.py#L4886) | Form generate_answers、image_mapping_json、latex_content*、paper_title、+1 → 200、422 | [import.js:5050](../../static/js/import.js#L5050) | 别名 | transport.rs 的 /api/native-engine/...；须验原文与分题；文字分题非 PDF/Word 持久任务。 |
| `POST /api/ai/solve` | [main.py:1521](../../main.py#L1521) | Form content*、custom_prompt、model、ocr_result、+3 → 200、422 | [client.js:104](../../static/js/client.js#L104)、[client.js:110](../../static/js/client.js#L110)、[import.js:8778](../../static/js/import.js#L8778) | 别名 | transport.rs 的 /api/native-engine/...；multipart stream；须测试真正 HTTP SSE、停断和未知不重发，IPC 轮询非同协议。 |
| `GET /api/categories` | [main.py:4513](../../main.py#L4513) | 200 | [api.js:1902](../../static/js/api.js#L1902) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/config/curriculum-presets/{version}` | [main.py:4268](../../main.py#L4268) | params version* → 200、422 | — | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/config/metadata` | [main.py:4234](../../main.py#L4234) | 200 | [api.js:1614](../../static/js/api.js#L1614)、[api.js:1844](../../static/js/api.js#L1844)、[api.js:1890](../../static/js/api.js#L1890) | 同址 | library.rs::handles/request；校验版本冲突、教材切换不丢关系。 |
| `POST /api/config/metadata` | [main.py:4292](../../main.py#L4292) | JSON → 200、422 | [api.js:1614](../../static/js/api.js#L1614)、[api.js:1844](../../static/js/api.js#L1844)、[api.js:1890](../../static/js/api.js#L1890) | 同址 | library.rs::handles/request；校验版本冲突、教材切换不丢关系。 |
| `GET /api/config/sub-knowledge` | [main.py:4239](../../main.py#L4239) | params compulsory、chapter、knowledge → 200、422 | [editor.js:462](../../static/js/editor.js#L462) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/correct_tikz` | [main.py:1986](../../main.py#L1986) | Form original_image_path*、tikz_code*、user_prompt → 200、422 | — | 别名 | transport.rs 的 /api/native-engine/...；安全编译视觉对照或 reference_only，非校正后的源码已渲染。 |
| `GET /api/document-projects` | [mathbank/document_project_api.py:106](../../mathbank/document_project_api.py#L106) | 200 | [document-import-session.js:556](../../static/js/document-import-session.js#L556) | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `DELETE /api/document-projects/{project_id}` | [mathbank/document_project_api.py:180](../../mathbank/document_project_api.py#L180) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `GET /api/document-projects/{project_id}` | [mathbank/document_project_api.py:116](../../mathbank/document_project_api.py#L116) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `POST /api/document-projects/{project_id}/analyze` | [mathbank/document_project_api.py:176](../../mathbank/document_project_api.py#L176) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `PUT /api/document-projects/{project_id}/draft` | [mathbank/document_project_api.py:134](../../mathbank/document_project_api.py#L134) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `POST /api/document-projects/{project_id}/fork` | [mathbank/document_project_api.py:147](../../mathbank/document_project_api.py#L147) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `POST /api/document-projects/{project_id}/open` | [mathbank/document_project_api.py:123](../../mathbank/document_project_api.py#L123) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `POST /api/document-projects/{project_id}/resume` | [mathbank/document_project_api.py:172](../../mathbank/document_project_api.py#L172) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `GET /api/document-projects/{project_id}/source` | [mathbank/document_project_api.py:200](../../mathbank/document_project_api.py#L200) | params project_id* → 200、422 | — | 部分 | document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。 |
| `POST /api/format/fractions` | [main.py:1020](../../main.py#L1020) | Form text → 200、422 | [editor.js:520](../../static/js/editor.js#L520) | 同址 | library.rs::handles/request；校验 Form text、空串、长度及换行。 |
| `POST /api/heartbeat` | [main.py:635](../../main.py#L635) | 200 | [editor.js:5075](../../static/js/editor.js#L5075) | 无 | Listener 仅地址解析。保留就绪形状、轮询/心跳与安全关闭；不能照搬 IPC 退出。 |
| `GET /api/knowledge-points` | [main.py:2304](../../main.py#L2304) | params q、version_code、compulsory、chapter、+3 → 200、422 | [editor.js:592](../../static/js/editor.js#L592)、[editor.js:1030](../../static/js/editor.js#L1030) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/knowledge-points` | [main.py:2320](../../main.py#L2320) | JSON → 200、422 | [editor.js:592](../../static/js/editor.js#L592)、[editor.js:1030](../../static/js/editor.js#L1030) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/library-transfer/export` | [main.py:2367](../../main.py#L2367) | JSON → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/import` | [main.py:2650](../../main.py#L2650) | Multipart confirm_repeat_sha256、file* → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/preview` | [main.py:2336](../../main.py#L2336) | JSON → 200、422 | [api.js:2346](../../static/js/api.js#L2346)、[api.js:2784](../../static/js/api.js#L2784) | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/select-ids` | [main.py:2353](../../main.py#L2353) | JSON → 200、422 | [api.js:2381](../../static/js/api.js#L2381) | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/tasks/export` | [main.py:2599](../../main.py#L2599) | JSON → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/tasks/import` | [main.py:2551](../../main.py#L2551) | Multipart client_request_id*、confirm_repeat_sha256、file* → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `GET /api/library-transfer/tasks/{task_id}` | [main.py:2622](../../main.py#L2622) | params task_id* → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `DELETE /api/library-transfer/tasks/{task_id}/confirm-import` | [main.py:2591](../../main.py#L2591) | params task_id* → 204、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `POST /api/library-transfer/tasks/{task_id}/confirm-import` | [main.py:2578](../../main.py#L2578) | params task_id* → 200、422 | — | 同址 | transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。 |
| `GET /api/library-transfer/tasks/{task_id}/download` | [main.py:2633](../../main.py#L2633) | params task_id* → 200、422 | — | 同址 | transfer/tasks.rs：ZIP Content-Disposition 和摘要；IPC 另存非 HTTP 下载。 |
| `POST /api/ocr` | [main.py:1372](../../main.py#L1372) | Multipart engine、file*、skip_tikz → 200、422 | [ocr.js:1339](../../static/js/ocr.js#L1339) | 别名 | transport.rs 的 /api/native-engine/...；仅已核验的裁图自动插入；无旧自动重画/全版式等价。 |
| `POST /api/paper/ai-select` | [main.py:5615](../../main.py#L5615) | JSON → 200、422 | [client.js:100](../../static/js/client.js#L100)、[client.js:101](../../static/js/client.js#L101)、[paper.js:1417](../../static/js/paper.js#L1417) | 别名 | transport.rs 的 /api/native-engine/...；不能把本地抽题当模型成功；校核候选、结论、解释与回执。 |
| `POST /api/paper/export/bundle` | [main.py:8159](../../main.py#L8159) | JSON → 200、422 | [paper.js:4572](../../static/js/paper.js#L4572) | 别名 | p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。 |
| `POST /api/paper/export/pdf` | [main.py:8275](../../main.py#L8275) | JSON → 200、422 | [paper.js:4016](../../static/js/paper.js#L4016)、[paper.js:5033](../../static/js/paper.js#L5033) | 别名 | p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。 |
| `GET /api/paper/export/preflight/{report_id}` | [main.py:8111](../../main.py#L8111) | params report_id* → 200、422 | [paper.js:3818](../../static/js/paper.js#L3818) | 别名 | p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。 |
| `POST /api/paper/export/tex` | [main.py:8120](../../main.py#L8120) | JSON → 200、422 | — | 别名 | p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。 |
| `POST /api/paper/export/word` | [main.py:8356](../../main.py#L8356) | JSON → 200、422 | [paper.js:4443](../../static/js/paper.js#L4443) | 别名 | p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。 |
| `GET /api/paper/questions` | [mathbank/paper_api.py:26](../../mathbank/paper_api.py#L26) | params ids → 200、422 | [paper.js:819](../../static/js/paper.js#L819) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/paper/reference-exams` | [main.py:5608](../../main.py#L5608) | 200 | [paper.js:1314](../../static/js/paper.js#L1314) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/paper/save` | [mathbank/paper_api.py:48](../../mathbank/paper_api.py#L48) | JSON → 200、422 | [paper.js:4651](../../static/js/paper.js#L4651) | 同址 | library.rs::handles/request；验证版本、模板、顺序和题目关联实际保存回读。 |
| `GET /api/papers` | [mathbank/paper_api.py:143](../../mathbank/paper_api.py#L143) | 200 | [dashboard.js:155](../../static/js/dashboard.js#L155)、[paper.js:4763](../../static/js/paper.js#L4763)、[paper.js:4857](../../static/js/paper.js#L4857) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `DELETE /api/papers/{paper_id}` | [mathbank/paper_api.py:218](../../mathbank/paper_api.py#L218) | params paper_id* → 200、422 | [paper.js:4936](../../static/js/paper.js#L4936)、[paper.js:4998](../../static/js/paper.js#L4998)、[paper.js:5016](../../static/js/paper.js#L5016) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/papers/{paper_id}` | [mathbank/paper_api.py:163](../../mathbank/paper_api.py#L163) | params paper_id* → 200、422 | [paper.js:4936](../../static/js/paper.js#L4936)、[paper.js:4998](../../static/js/paper.js#L4998)、[paper.js:5016](../../static/js/paper.js#L5016) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/questions` | [main.py:2718](../../main.py#L2718) | params q、search、search_rule、compulsory、+20 → 200、422 | [editor.js:2626](../../static/js/editor.js#L2626)、[editor.js:2897](../../static/js/editor.js#L2897)、[import.js:1252](../../static/js/import.js#L1252) | 同址 | library.rs::handles/request；搜索分页、题目事务与派生已有；表单/JSON 与成功/错误状态待对照。 |
| `POST /api/questions` | [main.py:3503](../../main.py#L3503) | Form answer_markdown、answer_tikz_assets、category_chapter、category_compulsory、+24 → 200、422 | [editor.js:2626](../../static/js/editor.js#L2626)、[editor.js:2897](../../static/js/editor.js#L2897)、[import.js:1252](../../static/js/import.js#L1252) | 同址 | library.rs::handles/request；搜索分页、题目事务与派生已有；表单/JSON 与成功/错误状态待对照。 |
| `GET /api/questions/association-candidates` | [main.py:3076](../../main.py#L3076) | params q、page、page_size、exclude_id、+2 → 200、422 | [import.js:447](../../static/js/import.js#L447) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/questions/check-duplicates` | [main.py:2920](../../main.py#L2920) | JSON → 200、422 | [import.js:5907](../../static/js/import.js#L5907) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `DELETE /api/questions/{question_id}` | [mathbank/question_delete_api.py:142](../../mathbank/question_delete_api.py#L142) | params question_id*、X-Question-Delete-Revision → 200、422 | [editor.js:4930](../../static/js/editor.js#L4930)、[import.js:447](../../static/js/import.js#L447)、[import.js:782](../../static/js/import.js#L782) | 同址 | library.rs::handles/request；核对题号/ID、revision、写后派生/删除回执及错误响应。 |
| `GET /api/questions/{question_id}` | [main.py:3096](../../main.py#L3096) | params question_id* → 200、422 | [editor.js:4930](../../static/js/editor.js#L4930)、[import.js:447](../../static/js/import.js#L447)、[import.js:782](../../static/js/import.js#L782) | 同址 | library.rs::handles/request；核对题号/ID、revision、写后派生/删除回执及错误响应。 |
| `PUT /api/questions/{question_id}` | [main.py:3736](../../main.py#L3736) | Form answer_markdown、answer_tikz_assets、category_chapter、category_compulsory、+21；params question_id* → 200、422 | [editor.js:4930](../../static/js/editor.js#L4930)、[import.js:447](../../static/js/import.js#L447)、[import.js:782](../../static/js/import.js#L782) | 同址 | library.rs::handles/request；核对题号/ID、revision、写后派生/删除回执及错误响应。 |
| `POST /api/questions/{question_id}/associate` | [main.py:4061](../../main.py#L4061) | Form target_id*；params question_id* → 200、422 | [import.js:608](../../static/js/import.js#L608) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `DELETE /api/questions/{question_id}/associated` | [main.py:4105](../../main.py#L4105) | params question_id* → 200、422 | [import.js:656](../../static/js/import.js#L656)、[import.js:711](../../static/js/import.js#L711) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/questions/{question_id}/associated` | [main.py:4042](../../main.py#L4042) | params question_id* → 200、422 | [import.js:656](../../static/js/import.js#L656)、[import.js:711](../../static/js/import.js#L711) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/questions/{question_id}/delete-impact` | [mathbank/question_delete_api.py:130](../../mathbank/question_delete_api.py#L130) | params question_id* → 200、422 | — | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/questions/{question_id}/figure_align` | [main.py:3987](../../main.py#L3987) | Form figure_align；params question_id* → 200、422 | — | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/questions/{question_id}/figure_layout` | [main.py:4012](../../main.py#L4012) | Form figure_align*、figure_size*；params question_id* → 200、422 | [paper.js:5351](../../static/js/paper.js#L5351) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `POST /api/render_tikz` | [main.py:1962](../../main.py#L1962) | Form adjust_labels、context、review_labels、tikz_code* → 200、422 | [import.js:8386](../../static/js/import.js#L8386) | 部分 | paper::tikz_preview 仅安全静态子集；旧 multipart、实际 PNG URL 与完整编译诊断待补。 |
| `POST /api/runtime/pandoc/install` | [main.py:8334](../../main.py#L8334) | 200 | [paper.js:4372](../../static/js/paper.js#L4372) | 部分 | paper::word 可用可选 Pandoc，无安装/轮询旧任务；明确组件缺失，不暗连。 |
| `GET /api/runtime/pandoc/install/{task_id}` | [main.py:8345](../../main.py#L8345) | params task_id* → 200、422 | [paper.js:4337](../../static/js/paper.js#L4337) | 部分 | paper::word 可用可选 Pandoc，无安装/轮询旧任务；明确组件缺失，不暗连。 |
| `GET /api/runtime/pandoc/status` | [main.py:8325](../../main.py#L8325) | 200 | [paper.js:4408](../../static/js/paper.js#L4408) | 部分 | paper::word 可用可选 Pandoc，无安装/轮询旧任务；明确组件缺失，不暗连。 |
| `GET /api/settings` | [mathbank/settings_api.py:103](../../mathbank/settings_api.py#L103) | 200 | [api.js:1069](../../static/js/api.js#L1069)、[api.js:1552](../../static/js/api.js#L1552) | 同址 | library.rs::handles/request；校对 JSON 字段和密钥掩码；避免凭据入响应。 |
| `POST /api/settings/save` | [mathbank/settings_api.py:105](../../mathbank/settings_api.py#L105) | Form ali_bailian_key、ali_bailian_model、classify_quality、deepseek_key、+18 → 200、422 | [api.js:1863](../../static/js/api.js#L1863) | 同址 | library.rs::handles/request；旧 IPC 保存时刷新 sidecar；需验证原生后续请求使用新配置。 |
| `POST /api/shutdown` | [main.py:5128](../../main.py#L5128) | params X-MathBank-Launch-ID → 200、422 | [api.js:1655](../../static/js/api.js#L1655)、[api.js:1697](../../static/js/api.js#L1697) | 无 | Listener 仅地址解析。保留就绪形状、轮询/心跳与安全关闭；不能照搬 IPC 退出。 |
| `GET /api/sources` | [main.py:5115](../../main.py#L5115) | 200 | [editor.js:1621](../../static/js/editor.js#L1621) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/stats` | [main.py:4446](../../main.py#L4446) | 200 | [dashboard.js:154](../../static/js/dashboard.js#L154)、[editor.js:2493](../../static/js/editor.js#L2493) | 同址 | library.rs::handles/request；P5 IPC；HTTP 方法、状态、错误和数据形状待对照。 |
| `GET /api/storage/status` | [main.py:594](../../main.py#L594) | 200 | [storage-status.js:7](../../static/js/storage-status.js#L7) | 部分 | assets::tiered 已有维护能力，无 legacy 状态聚合；查询须只读脱敏，不自动迁出/回填。 |
| `GET /api/tasks/by-request/{client_request_id}/status` | [main.py:7737](../../main.py#L7737) | params client_request_id* → 200、422 | [document-import-queue.js:247](../../static/js/document-import-queue.js#L247)、[document-import-session.js:1088](../../static/js/document-import-session.js#L1088) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/tasks/cancel-by-request` | [main.py:7753](../../main.py#L7753) | JSON → 200、422 | [import.js:5184](../../static/js/import.js#L5184) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/tasks/{task_id}/cancel` | [main.py:8026](../../main.py#L8026) | params task_id* → 200、422 | [import.js:5184](../../static/js/import.js#L5184) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/tasks/{task_id}/resume` | [main.py:7765](../../main.py#L7765) | params task_id* → 200、422 | [document-import-session.js:1155](../../static/js/document-import-session.js#L1155) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/tasks/{task_id}/retain` | [main.py:8019](../../main.py#L8019) | params task_id* → 200、422 | [document-import-queue.js:223](../../static/js/document-import-queue.js#L223)、[import.js:2140](../../static/js/import.js#L2140) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `GET /api/tasks/{task_id}/source` | [main.py:7990](../../main.py#L7990) | params task_id* → 200、422 | [document-import-session.js:1296](../../static/js/document-import-session.js#L1296) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `GET /api/tasks/{task_id}/status` | [main.py:8006](../../main.py#L8006) | params task_id*、include_pdf_preview → 200、422 | [document-import-queue.js:246](../../static/js/document-import-queue.js#L246)、[document-import-session.js:1087](../../static/js/document-import-session.js#L1087) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/upload` | [main.py:1029](../../main.py#L1029) | Multipart file* → 200、422 | [ocr.js:381](../../static/js/ocr.js#L381)、[ocr.js:801](../../static/js/ocr.js#L801)、[ocr.js:1252](../../static/js/ocr.js#L1252) | 同址 | transport.rs multipart file/files、413/400、归一化与保留区恢复。 |
| `POST /api/upload/batch` | [main.py:4725](../../main.py#L4725) | Multipart files* → 200、422 | [import.js:5013](../../static/js/import.js#L5013)、[native-lab.js:209](../../static/js/native-lab.js#L209) | 同址 | transport.rs multipart file/files、413/400、归一化与保留区恢复。 |
| `POST /api/upload/docx-task` | [main.py:7689](../../main.py#L7689) | Multipart client_request_id、docx_verify_suspicions、file*、generate_answers、+1 → 200、422 | [document-import-queue.js:16](../../static/js/document-import-queue.js#L16)、[import.js:4835](../../static/js/import.js#L4835) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/upload/markdown-source` | [main.py:4700](../../main.py#L4700) | Multipart file* → 200、422 | [import.js:4580](../../static/js/import.js#L4580) | 同址 | p8.rs：对照源文件编码、上传 JSON、原文保真、损坏包与无模型发送。 |
| `POST /api/upload/pdf-task` | [main.py:7270](../../main.py#L7270) | Multipart client_request_id、file*、generate_answers、page_range、+7 → 200、422 | [document-import-queue.js:16](../../static/js/document-import-queue.js#L16)、[import.js:4931](../../static/js/import.js#L4931) | 部分 | p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。 |
| `POST /api/upload/tex-source` | [main.py:4673](../../main.py#L4673) | Multipart file* → 200、422 | [import.js:4580](../../static/js/import.js#L4580) | 同址 | p8.rs：对照源文件编码、上传 JSON、原文保真、损坏包与无模型发送。 |
| `GET /api/version` | [main.py:1710](../../main.py#L1710) | 200 | — | 无 | 保持版本和更新错误形状；只离线 mock，禁真实发布/下载。 |
| `GET /api/version/check-update` | [main.py:1724](../../main.py#L1724) | 200 | [api.js:3180](../../static/js/api.js#L3180)、[api.js:3224](../../static/js/api.js#L3224) | 无 | 保持版本和更新错误形状；只离线 mock，禁真实发布/下载。 |
| `GET /apple-touch-icon-precomposed.png` | [main.py:1005](../../main.py#L1005) | 未声明 | — | 无 | main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。 |
| `GET /apple-touch-icon.png` | [main.py:1004](../../main.py#L1004) | 未声明 | — | 无 | main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。 |
| `GET /docs` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `HEAD /docs` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `GET /docs/oauth2-redirect` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `HEAD /docs/oauth2-redirect` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `GET /favicon.ico` | [main.py:969](../../main.py#L969) | 未声明 | — | 无 | main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。 |
| `GET /favicon.svg` | [main.py:990](../../main.py#L990) | 未声明 | — | 无 | main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。 |
| `GET /healthz` | [main.py:903](../../main.py#L903) | 未声明 | [api.js:1148](../../static/js/api.js#L1148) | 无 | Listener 仅地址解析。保留就绪形状、轮询/心跳与安全关闭；不能照搬 IPC 退出。 |
| `GET /openapi.json` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `HEAD /openapi.json` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `GET /redoc` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |
| `HEAD /redoc` | FastAPI 自动注册 | 未声明 | — | 框架 | FastAPI 自动文档/重定向，不等于 P10 核心。 |

## 原桥与原生 HTTP 的传输差异

| 项目 | P0 FastAPI / f1f9a7f sidecar | P10 适配验收要求 |
|---|---|---|
| 请求身份 | 网页由 Host/Origin/本地 token 管理；旧 sidecar 注入 loopback ASGI 请求头 | IPC 不应代替 HTTP 安全检查；跨来源写入拒绝，健康探针不泄露绝对路径。 |
| 持久化 | 旧网页写 Python；P5 Rust 写入时 Python 仅只读 | 原生 HTTP 与 IPC 复用同一写入权限与 RuntimeLock；禁止混开第二写入方。 |
| 传输与导出 | 旧网页直接 HTTP；sidecar 二进制 Base64、限制单帧、转发有限响应头 | 区分 JSON、SSE、ZIP/Word/PDF、图片 GET/HEAD；保留分片顺序、Content-Disposition、预检与授权。 |
| 异常与重开 | Python 路由校验返回实际 4xx，后台可按原任务 ID 查询 | 未实现应明确 501，而不是成功或外部回退；曾发送但未知不得重开后重放。 |
| 运行依赖 | Bridge::start 总是生成侧车进程，Bridge::send 先检查其存活 | 独立桌面和 Axum 不能附带 Python 子进程；收集无 Python/pip/Node 的实测证据。 |

## 不在冻结清单的边界与优先级

1. /static 是 mount，不在 P0 方法表。原生 HTTP 仍需 GET/HEAD、正确 MIME、标准资源、受保护的 /static/uploads/... 与安全恢复。Origin/Host/安全头、缓存、关闭和运行锁属于 HTTP 适配，当前 IPC 健康与 Python 仍耦合；不能仅删子进程就视作独立。
2. /api/desktop/*、/api/native/pdf*、/api/import/{source-draft,word-source,word-draft}、/api/paper/local-select 与 /api/native-engine/* 是新增，不能冒充 P0 同形接口。优先补只读 Agent、导入/工程的持久任务、SSE、未知不重发及真实出件证据。
3. 不得接触正式库、凭据或真实付费模型；Windows HTTP 与桌面入口实际操作、自足打包和无 Python/pip/Node 依赖、macOS 实机，均另行验收。

复核：`python -B -m native.validation.p10_api_inventory p0-_aapvdwd --check` 对比冻结清单、Python AST 及逐方法表，不启动应用。--write 刷新行号；覆盖分类仍固定在 f1f9a7f。
