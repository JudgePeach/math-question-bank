# P10 文档与 AI 旧接口：迁移边界

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

冻结参考：`7522ac3aa20f3cfe58eec81697a5934f3568fe8a`。以下仅指 Windows 隔离候选版与独立 Axum；跨平台、正式数据、真实供应商表现、旧高级文档流程均未签收。原 Python 源码路径保留。原生运行不启动它，不在失败时换引擎或重发网络请求。

| 旧入口 | 请求和旧响应 | 原生现状 |
|---|---|---|
| `GET /api/settings`、`POST /api/settings/save` | API 密钥遮罩、首选模型、协议、限额与分类质量；旧表单各字段与默认值（不是 JSON patch），返回 `status,message` | 旧路径直接运行 Rust；测试比较冻结 FastAPI 的完整响应，含旧 relay 名回落、遮罩回传、显式空值/表单省略、非法协议/质量/Token、保存重开。兼容 subprocess 在收到下一请求前按文件指纹刷新设置（独立版无此子进程）。不承诺任意多行 .env、变量插值、任意进程环境变量覆盖模拟，永不泄露完整密钥。 |
| `POST /api/upload/{tex,markdown}-source` | multipart `file`；`status,source,title,diagnostics`；超限 413、扩展/空文件/编码错误 400 | 直接 Rust，按原设计不执行 TeX，不读本机外链或网络。冻结 8 个有公式/引用/编码实物结果及 P10 旧处理器的 7 个整响应对照。配图单独由 `/api/upload/batch` 的 `mapping` 绑定。 |
| `POST /api/ai/solve` | Form `content,question_type,ocr_result,custom_prompt,thinking,model,stream`；非流 `status,solution`。`stream=true` 时 SSE 的 processing 有 content/reasoning 及计数，最后 done/error；未配置等预检仍回 JSON | 旧路径调用 P7 服务；Axum 在建立一次耐久请求后直送 SSE，桌面 IPC 使用原 P7 事件流。显式 UUID 可查，不重发；上游半包不当成功，错误体不泄露服务方原文、凭证或内部路径。与 Python 不完全相同的地方包括恶意/异常请求严格验证、错误文案、截断结果和模型供应商的支持范围。 |
| `POST /api/ocr` | multipart `file,engine,skip_tikz`；`latex,confidence,provider,image_path,tikz_code,tikz_image_path,illustrations,tikz_assets,image_layouts,warnings,illustration_review` | 原生别名 `/api/native-engine/ocr` 支持受限原图转录、验证过的裁片与保留原图。未等价：旧自动切边/去噪与可选 TikZ 重绘/编译再核对、多阶段不确定图示。不能通过修正 HTTP 字段就重定向旧地址。 |
| `POST /api/ai/classify` | Form 题文、答案、解析、预期教材版本、质量；旧响应带课程位置、题型规则、知识点/警告/诊断、用量、图文引用证据与教材版本 | 明示审批的 `/api/native-engine/ai/classify` 仅发送文字建议，复核目录摘要与引文，不能替代图文分类或自动写库。 |
| `POST /api/ai/draw_tikz`、`/api/ai/draw_tikz_from_image`、`/api/correct_tikz`、`/api/render_tikz` | 文字/原图/现有代码或错误指导；返回源码、参考图、可用时版式证据或渲染图 | 模型动作保留 `/api/native-engine/` 显式入口；限定几何语义、前置编译，无法验证的建议不冒充教研确认。渲染/导出需要对应本地编译工具，见组卷导出专项。 |
| `POST /api/ai/parse-paper` | Form `latex_content,paper_title,image_mapping_json,generate_answers,source_format`；旧任意结构拆分、保真匹配、可补答案解析并分类 | `/api/import/source-draft` 只读可证结构，`/api/native-engine/ai/parse-paper` 一次获批的原文区间复核；不接受不存在的题、图、选项或答案。非编号/复杂输入仍保留源文，但不是旧广泛拆分及生成解析。 |
| `POST /api/upload/docx-task`、`/api/upload/pdf-task` | multipart 文档与相应参数；`status,task_id,client_request_id`，部分 PDF 含工程和修订号 | `/api/import/{word-source,word-draft}` 与 `/api/native/{pdf,pdf-review}` 仅显式原件核对、局部证据及保守草稿。Word 混合公式/图层还原与云审查，PDF 的 MinerU/旧整页策略、质量复审、超范围/扫描页尚不等价。 |
| `/api/tasks/{task_id}/{status,source,retain,cancel,resume}`、按 client_request_id 查询/取消；`/api/document-projects/*`；`POST /api/ai/{manual-crop-pdf,clear-temp-crops}` | 旧生命周期：排队/部分结果/原件下载/修订与证据/裁图登记/期满续留/受条件约束的恢复。冻结默认 `PDF_CLOUD_ONLY=True` 时工程列表为空，详情及原件为 404 | 原生默认保留屏蔽语义。仅 Windows 隔离库本地 `.env` 明确设置 `MATHBANK_NATIVE_HISTORIC_DOCS_READ=1` 时，GET 列表、经验证的只读草稿投影和原件才读取既有本地 PDF 工程，不用它模拟实时任务。无环境覆盖、锁文件初始化、缓存回填、续期、新建或写入。新队列选页回执、P7 回执、P8 局部证据不是旧任务状态；旧续跑、裁图与其余工程工作流仍非完整兼容。 |

已显式启用的历史工程，只有现存 `.lease`（共享）及 `.lock`（独占）能按旧协议安全获取时才读取。清单结构不完整、文件/目录为重解析点、本地原件缺失、长度或 SHA-256 不符，都不会返回原件或改动历史记录；不读取外置卷。列表只投影旧公共元数据，在普通文件上核算本地图大小；扫描和响应有界，跳过繁忙工程。附件维持旧 UTF-8 命名、`application/pdf`、`private, no-store`、`nosniff`。过期条目不出现在列表；持确切 ID 的请求若仍有已验原件，可如旧服务下载，不续期。

验证入口（所有材料和凭证均为合成）：

- `python -I -B native/validation/p10_document_contract.py`：只从 Git 冻结来源装载相关 handlers，直接走 ASGI 的 15 个整响应。没有导入主应用或真实库。
- `cargo test --offline --manifest-path native/Cargo.toml -p mathbank-api --test p10_document_contract`：同样输入走实际 Rust API，另测解题取回旧成功字段和跨重开的请求号不重复提交。
- `cargo test --offline --manifest-path native/Cargo.toml -p mathbank-api --test p7 --test p7_classify_native --test p8_import_ai --test p8_import_routes`：显式入口、原件/图件、批准门控及失败不重发。
- `python -I -B native/validation/p10_solve_http.py native/target/debug/mathbank.exe`：以新建临时库开真实 Axum，唯一提供者为合成回环。必须先看到实时增量再允许 mock 结束；中途断开客户端、不发送任一 token 也应获取消，以及重复 UUID 不产生额外发送。
- `python -I -B native/validation/p10_historic_documents.py native/target/debug/mathbank.exe`：新建隔离合成库，以冻结工程 store/ASGI 创建并核对历史列表、原件字节及私有响应头。真实旧 Windows 排他锁必须挡住 Rust 下载；复查禁用、过期、本地文件篡改/缺失与未创建的新锁。
