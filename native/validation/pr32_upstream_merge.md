# PR #32 上游合并核对

- 原 PR head：`10eb156f13aa2276576f9d24043c1c00a2aa7ea7`
- 合并的上游 main：`d63496f1fed2dbcb891cac176ecb3d2d5f0212b3`
- 原三方基点：`7522ac3aa20f3cfe58eec81697a5934f3568fe8a`

保留 Rust/Tauri 应用、Axum/IPC、原生安装器以及发布白名单。正文主题、Word 公式、知识点与多词搜索已有原生实现，见[上游功能对照](upstream_alignment.md)；不将历史 Python 运行时作为回退路径接回产品。选择范围小于承诺旧 Python 全功能等价。

## 34 个冲突的处理

| 路径 | 决定及依据 |
| --- | --- |
| `.github/workflows/ci.yml` | 保留原生 Linux、Windows、macOS 构建/启动及只读权限；不恢复 Python/pip/Pillow 矩阵。 |
| `AGENTS.md` | 保留 Rust 一致的开发和保护约定；纳入上游共享知识点、默认主题及公式证据的适用要求。 |
| `README.md`、`README_EN.md` | 保留本地安装器、原生试用库和不覆盖升级说明，补充上游题库/首页截图与多词导航说明；截图明确是旧版示例。 |
| `static/index.html` | 默认主题和脚本顺序相同，两边冲突仅为主题字面量换行；保留原生布局/bootstrap。 |
| `static/js/editor.js` | 不导入上游第二个 `openBankLibrary`；相同带脏编辑保护、聚焦筛选的行为已由 `workspace.js` 统一实现。 |
| `static/js/import.js` | 保留上游共享选择器与本分支的当前题卡身份、正在保存、已保存和活动队列检查；不会重启对已入库题卡的写入。 |
| `覆盖升级说明.txt` | 保持原生候选独立安装、隔离目录和安全回退；旧 Python 3.15 自愈/覆盖步骤不适用。 |
| `main.py`、`scripts/local_launcher.py`、`启动题库系统.command` | 保留删除。生效入口是 Tauri/原生 CLI，Mac 不下载 Python。 |
| `requirements.txt`、`requirements-windows.txt` | 保留删除，不恢复 Python 解释器或兼容依赖锁。 |
| `mathbank/mtef_helper.py`、`mathbank/omml_helper.py` | 保留删除；Word 默认/空属性及受支持的 MTEF 变体由 `native/crates/document` 覆盖；未支持对象仍保留原证据。 |
| `mathbank/question_search.py` | 保留删除；词跨字段、字面量、分页和严格题号由 `native/crates/search` 实现。 |
| `tests/test_ai_knowledge_points_frontend.py`、`tests/test_curriculum_versions_browser.py`、`tests/test_document_projects_frontend.py`、`tests/test_docx_import.py`、`tests/test_docx_mtef_unknown_preview_fallback.py`、`tests/test_frontend_usability.py`、`tests/test_import_source_review.py`、`tests/test_knowledge_points_compact_browser.py`、`tests/test_knowledge_points_frontend.py`、`tests/test_knowledge_points_tree_frontend.py`、`tests/test_omml_structural_compatibility.py`、`tests/test_pdf_original_cloud_flow.py`、`tests/test_preview_browser.py`、`tests/test_question_search.py`、`tests/test_release_hardening.py`、`tests/test_ui_settings.py`、`tests/test_windows_launcher.py`、`tests/test_windows_pillow_ci.py` | 保留删除；新主线使用原生 Rust/Node 专项与 Windows WebView2，不把旧 Python 测试的覆盖算作原生通过。原测试仍可从对应历史提交查阅。 |

另有两个被自动引入的 Python 测试 `tests/test_knowledge_point_workflow_browser.py` 和
`tests/test_macos_bootstrap.py` 不纳入原生源码树。同一三方合并无冲突地采用上游
`DESIGN.md` 与公开的两张截图；没有复制本机未提交的任何内容。

合并不等于发布、P10/P11 验收、旧版迁移或申请平台安全例外。此处的 Windows 验证只使用合成试用库，不能替代干净 Windows 与两种 macOS 架构的实机验收。
