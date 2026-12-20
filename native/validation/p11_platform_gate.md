# P10/P11 平台预检：验收矩阵，不是切换批准

本文只针对隔离工作树和无个人资料的合成库。P0 冻结 Python 对照为
`7522ac3aa20f3cfe58eec81697a5934f3568fe8a`；它不是公开版本号、
移动中的上游分支，也不是 Rust 回退包。产品版本仍为 3.1.1。

## 固定回退点与本机结果

| 用途 | 源提交 | EXE SHA-256 | 候选清单 SHA-256 |
|---|---|---|---|
| 已交付的混合队列 Windows x64 基线（`MathBank-6123116-Document-Queue`） | `612311670a4e61776788318dd101e3286053f45b` | `90cb78af66990cbdb67d8753d54ccf454e84e3cbec70f3eadab38758fe02fdea` | `966d54d8c2d0e0270fe323d934232f7fc9f24caf31248a9a9248877d8f2732e9` |
| 前一单卷 Word Windows x64 回退（`MathBank-29f68f8-Word-Review`） | `29f68f8d6769df38118b0ec1d531841515e99a05` | `73aa80bf0417e1919f5cefbe9c20f362925cb1b2fe86a46ae5f073a4e8fe7f1c` | `19e47044488b9e3d43614ff25a17343e9948cf5cc648721b88908cb31d0195f4` |

两份本地包通过清单及 PE/版本核验；实查未签名、未标作分发、无 MuPDF。
没有覆盖或直接启动原包。现有 `6123116` 确切哈希的 Windows WebView2
证据包含真实混合队列（暂停、原号重连、人工稿/老龄配图、原件保留、三次
启动题数 1→1→2→2）、Dashboard 黄色块不回归、A3 答题卡窗口关闭/重开、
A4 预览和 TeX，以及限制路径时 GUI 首开、重开、无关目录防护。上述三项已
在平台预检上独立复跑，前后 SHA-256 均未变化；只观察到该测试程序正常使用
WebView2。复跑证据写入本地忽略目录，不进入源码包；任何新 EXE 必须另记
哈希和结果。

| 平台/证据 | 当前门槛状态 |
|---|---|
| Windows 11 x64 开发宿主，build 26200 | 确切哈希的复制件可做实际 GUI、库和进程观察；这是宿主隔离测试，不是没有安装开发工具的客体。 |
| Windows 10 / 11 干净客体 | 未识别可用的已知干净客体。Windows Sandbox 可选功能禁用且没有启动器；Hyper-V 清单查询不可用；VMware 只有登记记录、没有运行客体，未查看任何客体数据，也未启动或改设置。 |
| macOS Intel / Apple Silicon | 未发现可用的对应架构执行环境。Windows 上的 Darwin target、合成 Mach-O 静态检查、Rosetta 和云电脑的存在都不替代 macOS 原生构建/运行。 |
| 用户早期结果 | 用户自报早期 P10 在两套干净系统通过。不重跑已做的检查；未取得对应 SHA、OS build 或 Intel/Apple Silicon 架构，故不归到上述新候选或任何具体架构。 |

## 验收路径

1. **锁定待测实物。** 对来源清单、锁文件、构建输入、目标架构、工具链、未签名/签名状态分开留档。验证前后复查 SHA-256；测试晚于构建且使用相同字节的复制件，不能只靠同版本号、源码树或文件名判同一包。Windows EXE 和两个 macOS 架构各存独立结论；签名、公证、Gatekeeper、第三方法律/发行组件许可是另行审批的发布门。
2. **区分宿主与客体。** 在开发机可跑下方 Python 驱动（仅 QA，不属于产品），不能把它或开发运行时安装进声称没有 Python/pip/Node 的客体。干净客体须保留原始镜像/快照身份、OS/构建号、CPU 架构和系统 WebView 状态；使用原生系统工具核对软件安装/镜像和文件白名单、记录程序创建事件及退出后的子进程。PATH 和静态 PE/Mach-O 检查只作补充，不能排除瞬时或脱离父进程的子进程。
3. **从实际入口走同一合成用例。** 在 Windows Explorer 或 macOS Finder 直接打开复制件，验证首开/重开、第二实例锁、中文空格路径、只读/无关目录拒绝。验证查题/图片/公式、编辑与关联、Agent 原调用、分享与备份还原、试卷/答题卡、单份和队列导入、关闭与故障恢复。逐条标注依赖缺失时预期拒绝和实际出件；不能将缺组件、错误页、OCR 或疑难公式的不支持改记为通过。未配置真实付费模型；模拟服务仅限边界明确的合成验证。
4. **校验持久数据。** 对冻结导出的合成库和试用副本分别核对 SQLite 完整性/外键、全部业务记录、题文/图片 SHA 和关系，验证 Schema 16、指纹 v3、分享 ZIP v1 与备份 v1–v3；校对文档工程、外置索引和配置是否在备份范围之外。已接受的队列在退出/重启后只按同一编号恢复；只有明确入库才写，已确认的回执不重放。旧浏览器草稿/选题篮/卷面/可迁移队列须经显式导出、预览和导入，不携带令牌/凭据，不混入正式库。
5. **先演练回退，再考虑批准。** 只用合成库练习停旧服务、独占运行锁、验证备份、创建新目录及回退，校验新旧副本没有串库。回退要先隔离并归档新版新增数据，不能用旧备份直接覆盖；保留旧 EXE 与原库原位。双平台关键操作和连续试用均完成、且零未解决的数据损坏、内容丢失、阻断性兼容差异，才具备请求正式切换审批的条件。本预检不启动旧正式服务、不迁移原库、不签名、不发布。

### Windows 宿主复跑

分别记录当前版本摘要和输出，不把最小候选或限制环境的 PASS 转填到干净客体。

```powershell
$Candidate = '<已核对的候选目录>'
$Exe = Join-Path $Candidate 'portable\MathBank.exe'
$Evidence = '<新的本地忽略输出目录>'
Get-FileHash -LiteralPath $Exe -Algorithm SHA256
Get-AuthenticodeSignature -FilePath $Exe
python -B -X utf8 -m native.packaging.candidate verify $Candidate
python -B -X utf8 -m native.validation.p10_package_windows_smoke $Candidate --gui
python -B -X utf8 -m native.validation.p10_document_queue $Exe
# 有已配置的 XeLaTeX 和模板时才把 PDF 实物作为通过项：
python -B -X utf8 -m native.validation.p10_pdf_window $Exe --evidence $Evidence
Get-FileHash -LiteralPath $Exe -Algorithm SHA256
```

另见 [候选包装与各架构检查](../packaging/README.md) 和
[P10 范围与明确缺口](p10_status.md)。带本机 MuPDF SDK 的开发版结果不向
基础便携 EXE 借用；后者仅可保留 PDF 原件/回执，不提供该 SDK 的 PDF 题卡。
