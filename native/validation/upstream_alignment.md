# 原生分支上游行为对齐

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

固定上游：`d63496f1fed2dbcb891cac176ecb3d2d5f0212b3`。本轮起点：
`cb2a1e1fc5a862870be641a05b03b49f24fde649`。原 Python 冻结基线仍是
`7522ac3aa20f3cfe58eec81697a5934f3568fe8a`；仅用它和固定上游做各自的比较。
未合并上游启动器、发行流水线、截图或运行时，也不把这轮对齐当作 P10/P11 签收。

| 上游提交 | 判定 | 这条分支的处理 |
|---|---|---|
| `ca65b11` | 已同步所支持的公式 | 省略位置的 Word 横线按下横线，省略字符/位置的组字符按下括号。显式上横线仍保留。 |
| `c2e09d8` | 已同步保护边界 | 缺省、显式空和不支持的组字符或位置不混用；无法可靠呈现的保留原件和待审提示。 |
| `bd63094` | 已由对应补丁覆盖 | PR 合并点，按实际行为和独立回归核验，不在 Rust 分支上重新合并历史。 |
| `37b5071` | 部分同步 | 已验证的 OMML 空分隔符、隐藏参数以及有明确字形/方向/槽位的 MathType 箭头和括号做原生转换。仍不猜测未知对象、标记或矛盾参数，保留原 XML/对象和预览证据。上游能生成但内置 KaTeX 无法呈现的开放数学双括号也保留待审，不用普通括号冒充。 |
| `4e84bdb` | 已同步适用的工作台表现 | 浅色主题的导航和题卡配色、位置条、首页进题库入口、按 UTC+8 的近七日入库图。保留原生窗口、导入队列、题库保护和即时错误提示。 |
| `6cdec54` | 已同步 | 首次或无效配色回退深海蓝；已有有效配色和深色模式继续保留，不强行覆盖偏好。 |
| `e3e839d` | 已同步适用的网页/桌面行为 | 知识点共用选择器、主辅编辑及依据保留，知识点名称/别名组合搜索；题库/组卷快捷搜索要求所有词命中，可分布于多个字段。整串 `#题号` 仍严格定位展示序号；字段指定的单条精确条件、Agent 和 CLI 的既有搜索约定不替换。 |
| `2818807` | 部分文档整理，不替换旧材料 | 中英文 README 先明确原生试用、包装和平台门槛，再保留历史试用信息。旧截图标作旧界面，不复制上游下载、社群或发行宣称。 |
| `e4491a0` | 不适用于原生包 | 旧 Python `.command` 的首次打开流程不是原生 `.app` 安全或签名流程。 |
| `d63496f` | 不适用于原生运行链；原生平台另验 | 不加入自动下载 Python、venv、wheel 安装或 Python 3.15 CI。Intel/Apple Silicon 的真实 `.app` 来源包、干净环境与签名独立验收。 |

## 复跑入口

- Word：`python -B -m native.validation.p10_word_upstream --probe <p8_word_probe.exe> --route <p8_word_route.exe> --render`
  核验固定上游源码对照和原生提取；`python -B -m native.validation.upstream_alignment_ui <MathBank.exe>`
  从实际 Windows 文件选择、待审原件和题库快捷搜索验证用户入口。
- 搜索：`cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-search`；
  是 Rust 网页语义的比较，不能拿作 CLI/Agent 覆盖面的扩张。过渡 Python 网页沿用同一上游查询行为，可定向跑 `tests/test_question_search.py`；不进入原生运行链。
- 知识点：`python -B -m native.validation.upstream_knowledge_point_ui <MathBank.exe>`。保留源码 Python 网页的两个新资产 mtime 链接；原生仍按内嵌清单加载，不启动 Python。
- 主题：`node native/validation/p10_upstream_theme.mjs <MathBank.exe>`。
  验证首次、非法值回退、已存偏好和宽窄屏；同时保留无黄色常驻提示的原生外壳。
- 既有保护：`p10_pdf_window`、`p10_document_queue`、`p10_recovery_ui` 和包装首开/重开校验。
  Python、Node 仅为 Windows 验证工具，不进入候选运行链。

见 [上游文档和平台适用性](upstream_platform_alignment.md)。仍未把此包宣称为
原版全量等价或双平台正式发行；不写正式题库，不推进 P11 切换。

## 已知未完成项

- 同一便携流程用合成库验证正常回执后当场锁定、丢回执后按原任务核对再锁定；不把未收到回执当作已确认。尚未验证这次构建在新的干净 Windows 或 Intel/Apple Silicon Mac。
- Windows 分享包后台任务有既有间歇误报，触发时刚排队的导入会被记作状态不确定；在本轮起点 `cb2a1e1` 与对齐后分别复现，同一测试也有通过记录。本轮未改分享包实现，不能把重跑通过当作缺陷修复。
- 标准包没有 MuPDF；本机外置 Poppler 验的是指定页原文字层，不是扫描 OCR 或自动拆题。保留原图不代表已识别正文，也不代表正式数据迁移。
