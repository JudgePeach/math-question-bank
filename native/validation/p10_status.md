# P10 Windows 原生候选：可运行，尚未达到全量交付门槛

本地隔离分支 `codex/rust-tauri`，P9 起点 `f1f9a7f`。未改题库 Schema 16、指纹 v3 或发布版本 3.1.1；未运行 P11、接管正式库、发版或推送。P10 原计划需要保留旧 API 全部核心流程、在无 Python/pip/Node 的干净系统和 macOS 实机确认；当前候选**不是**完全等价的正式替换。

## 这次实际切离的运行依赖

- Tauri 桌面直接调用 Rust 服务；不启动 Python、FastAPI 或回环服务器。Rust 原生工作区及其锁文件不再含 PyO3。旧 Python 源入口仍可独立运行；P2 PyO3 源码实验的独立清单留给源码用户，不参与候选构建或分发。
- `mathbank serve <已标记的隔离库绝对路径> [--port 8000]` 显式启动 Axum；只监听回环。浏览器同源校验限制 Host / Origin；写操作校验本次令牌，退出还验证本次实例。静态文件编译进 Rust 白名单，上传图与私有恢复数据不共用静态根。已接 `/healthz`、`/api/version`、核心读写与 Agent 七个 GET。
- 原生 CLI 保留旧检索的拼写、短选项、Markdown/JSON、机器错误、退出码和无库不建库等行为，另可用原生维护命令。主程序 Windows 自带前端资源；首开只会在程序旁创建新 `MathBank-data`（macOS 配置位于用户 Application Support），不扫描或认领已有旧库。用 `--new-library <不存在的绝对目录>` 显式另建，用 `--library <已登记的隔离库>` 打开。
- 试卷使用旧下载路由和预检报告形状。XeLaTeX、Pandoc 是可选件；缺 Pandoc 不自动下载或伪装成功，明确同意兼容模式才用公式图。缺少编译器的功能显式报错，保留试卷和原题。只读旧报告通过 ID/边界验证。高级 TikZ 审查和自动调整不被“静态编译”替代。
- 解题保留旧地址与 HTTP SSE。单次模型请求保留原 ID 和本地回执；断线、过载或结果未知，不自动再发，也不切换实现重发。通过真实回环模拟，不使用正式凭据。

## 验证线索

| 检查 | 范围、结果与复跑入口 |
|---|---|
| 冻结公开契约 | [P0 逐方法盘点](p10_api_inventory.md)，108 条方法和路径；表格的 Rust 分组是 P9 基线，不是这次的最终覆盖宣称。Agent 7 个 GET，18 组状态码与完整 JSON 同冻结版一致；另有 9 条真实回环 TCP 冒烟（包含分页越界和跨站拒绝）。 |
| CLI | [命令与复跑](../crates/cli/README.md)。241 道合成题，32 组成功和 30 组拒绝响应无差异；另测文本错误/帮助、缺库、运行锁和非法网页端口。SQLite 文件组哈希不变。Windows 原生 exe 的 PATH 中无 Python、pip 或 Node；PE 不导入这些运行时。 |
| 桌面 | WebView2 首次打开及重开通过：健康、编辑、图像、Word 原件及 Markdown 预览、参考卷、分享包下载、组卷、TeX、公式渲染、恢复草稿。运行 `python -B -m native.validation.desktop --native-writer --validate --mupdf-sdk <Windows SDK>` 验证开发产物；Python 仅为测试驱动。 |
| Axum | `python -B -m native.validation.p10_web --desktop <exe> --cli <exe> [--sdk-library-dir <MuPDF DLL 目录>]`；28 个真实 socket 请求通过，包含环境限制、同源/令牌、切换实例退出防护、读写、Agent 及 TeX ZIP 实物。另用独立无头 Edge 通过实际网页验证内容读取、选题篮、组卷导航和 KaTeX 渲染（同一脚本可加 --edge）。 |
| 解题、导入、设置 | [路由范围及复跑](p10_document_contract.md)，对照 15 个冻结完整响应（源预检、设置），以及旧解题真实 SSE：先收到增量后才放行模拟供应商；未出结果断开即取消；重复 UUID 409，模拟供应商只收到原来的 2 个请求。 |
| 组卷实物 | `native.validation.p10_paper_contract`。旧 / 新下载对照通过：TeX、全套 ZIP、A4 PDF、A3 答题卡、成对 Word、单个学生/教师 Word、预检；缺题 400。缺 Pandoc 显式兼容的 DOCX 在真实 Word 16.0 打开，两份均保留可编辑表，公式图片按预期，学生卷无答案。安全小三角 TikZ 真编译和图片回读通过；高级参数不写图，明确拒绝。 |
| Windows 发行边界 | [包结构与复跑](../packaging/README.md)。x64 GUI、PE 版号 3.1.1、无 Python/PyO3/Node 导入；中文路径复制运行，PATH 只含 Windows 系统目录，首开/重开看到的应用子进程仅 WebView2，两次正常退出。测试机已安装 WebView2/系统运行库，限制 PATH **不等于**全新系统。基础便携候选不含未经核准再分发的 MuPDF DLL，带 SDK 的开发验证是不同构建。 |
| macOS | 有 .app 打包入口，arm64/x86_64 结构守卫用合成 Mach-O 回归；本机没有 macOS，未生成或启动真正的双架构 .app，没有签署发行结论。 |

项目管理和任务迁移止步线：

1. 旧 Word/PDF 持久批处理、工程管理、历史任务恢复/取消、裁图，以及旧 OCR 图形自动重画和图片分类尚未达到同契约。原生上传/原件核对和新回执仅对应其实际已验证的操作；旧调用收到明确未兼容响应。界面标明差距，用户不应拿它替换原工作流或复制旧库进去。
2. 任意旧排版、TikZ 标签复核/改动、原版 AI 选题和不定结构的自动分卷仍有关联缺口。原生本地/文本选题、严格拆题需要分别检查；不能由路径相同推断语义完全一致。
3. 旧自动安装器/自动更新查询、自带文档页、超大 HTTP 上传与下载、跨平台完整出件、第三方组件的再分发条件、全新 Windows/macOS 上的所有关键工作流未签收。Windows 基础便携包依赖系统 WebView2；可选 PDF 原生组件必须独立核准安装或打包。
4. 保留 `main.py` 与原 Python 启动脚本给源码用户。原生候选不会替换已有启动器、迁移旧库、安装依赖或改正式分发。要单独验证旧 P2 源码增强，可在源码树显式用 `cargo build --manifest-path native/crates/python_bridge/Cargo.toml --target-dir native/target --release --features extension`；它不是任何 P10 二进制的依赖。

## 进入验收前

把仍常用的旧高风险链路补到同请求、同输出和同恢复行为，再做真实无相关运行时的两平台操作清单及第三方组件许可/打包核验；不应把本候选作为已完成的 P10，也不进入 P11。
