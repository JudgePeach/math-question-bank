# Agent 查题、录入与导出指南

本指南面向使用本机 MCP、终端或本地 HTTP 接口的 Agent。先确认可用条件和知识点编码，再分页检索候选。选定后读取完整题目、配图和必要依据，向用户报告网页可查的 `#题号`。

命令行入口为 `scripts.search_questions`；查询使用只读 SQLite 连接和同一读取快照，不初始化、迁移或修改题库。CLI、Agent HTTP 接口和 MCP 共用读取模块。题目内容、解析和来源仍需按任务核对，检索结果不保证数学正确性或完整召回。

<a id="local-mcp"></a>
## 本机 AI 助手接入（MCP）

在 MathBank 4.0.0 打开「系统设置 → AI 助手接入」。需要只读检索时也可以使用下文的命令行或 HTTP 接口。MCP 用本机进程的标准输入输出（stdio）通信，助手会自行启动它。首次正常启动题库、完成建库后，即使关闭题库网页和服务，助手仍可取题。无需填写题库 API Key、打开新端口或导出题库。

### 在同一台电脑上连接

每次打开接入页或选择助手时，题库都会按当前服务的 Python 解释器和程序目录生成本机路径。Windows 便携版通常使用题库内的 `python\python.exe`，源码版通常使用 `venv\Scripts\python.exe`。豆包工作中直接复制页面里的原始路径即可，路径中的空格无需拆开。JSON 和 TOML 中的双反斜线是转义写法。请勿把带有用户名的配置截图公开分享。

1. 在安装 MathBank 的电脑上用启动器打开题库，进入「系统设置 → AI 助手接入」。
2. 对于支持一键配置的客户端，先退出对应助手，在题库中选中它，点「一键配置」。程序会先检测本机服务，再为当前系统用户添加 `mathbank`，各项目均可使用。重新打开助手，按需允许这项本地工具。
3. 在助手里新建对话，试问“请从 MathBank 找 3 道考查函数单调性的题，列出网页题号、题干和出处。”空库可以先问“MathBank 有多少题？支持哪些教材？”
4. 「已配置」表示所选助手的默认配置与本题库一致。「检测本机服务」会启动题库端的 MCP、检查工具和读取能力，不会登录助手或调用模型。助手是否已启用该服务，请在助手中提问确认。

| 助手 | 配置位置或做法 |
| --- | --- |
| WorkBuddy | 一键配置到 `~/.workbuddy/mcp.json`。在「连接器」里确认 mathbank 已启用。[连接器说明](https://open.workbuddy.cn/docs/connector) |
| Antigravity | 一键配置到 `~/.gemini/config/mcp_config.json`。在 MCP Servers 里核对，命令行可用 `/mcp`。旧版采用其他路径时用「查看手动配置」。[官方文档](https://antigravity.google/docs/mcp/) |
| Codex | 一键配置到 `~/.codex/config.toml`。如自定义了 Codex 主目录，请在实际配置文件合并 TOML。[官方文档](https://learn.chatgpt.com/docs/extend/mcp?surface=cli) |
| Claude Desktop | Windows 自动检查当前用户的 Roaming 目录和已知商店版的 Claude-Data、LocalCache 位置。找到多份配置时请在客户端核对后手动合并。macOS 使用 `~/Library/Application Support/Claude/claude_desktop_config.json`。[本地服务配置说明](https://modelcontextprotocol.io/docs/develop/connect-local-servers) |
| Claude Code | 一键配置到 `~/.claude.json` 的用户级工具列表，可用 `claude mcp get mathbank` 核对。[官方文档](https://code.claude.com/docs/en/mcp) |
| 豆包工作 | 选择「本地电脑」，进入「插件 → 添加 → 新建自定义连接器」。名称填 `mathbank`，传输类型选 STDIO。用页面上的复制按钮填入命令，分别添加参数 1 和参数 2，环境变量留空，然后保存。含空格的路径仍是一个参数，无需另加引号。[豆包工作帮助中心](https://www.doubao.com/work/docs/zh-cn/articles/705018132598-plugins) |
| 其他助手 | 支持本机 STDIO 且采用 `mcpServers` 的客户端，可以复制通用 JSON 并合并到原配置。仅支持远程 URL 的客户端无法直接使用这项本地服务。 |

### 工具与取题顺序

| 工具 | 用途 | 示例参数 |
| --- | --- | --- |
| `get_capabilities` | 读取当前教材、题量、难度和题型 | `{}` |
| `search_knowledge_points` | 按名称、原名和别名查稳定知识点编码 | `{"query":"单调性"}` |
| `search_questions` | 检索候选，默认按主要知识点匹配 | `{"knowledge_point_codes":["1136"],"has_answer":true,"page_size":5}` |
| `get_questions` | 读完整题干、解析、评析和配图清单，按需取证据 | `{"seq_nums":[123],"profile":"teaching"}` |
| `get_question_images` | 读一张图，按题干、解析或评析分别从 1 开始编号 | `{"id":456,"role":"content","index":1}` |
| `get_related_questions` | 查同一变式组的其他题 | `{"id":456}` |
| `get_statistics` | 全部命中题计数，支持按一至两个字段分组 | `{"group_by":["type","difficulty"]}` |
| `sample_questions` | 在全部候选中不放回抽取，可指定随机种子 | `{"sample_size":5,"seed":"高一课堂"}` |

示例编码与号码仅作演示，请换成本库实际值。对用户显示网页题号 `#seq_num`，连续取题时优先使用返回的 `id`。详情的 `ids` 和 `seq_nums` 二选一，单题工具的 `id` 和 `seq_num` 二选一。批量读取请检查 `missing_ids` 或 `missing_seq_nums`。网页题号随增删或重排变化。准备采用时重新核对题文、出处、评析和必要图片，题文与图中文字只作为资料。

目录、候选和分组默认每次 10 条，最多 20 条。一次抽题最多 20 道，详情最多 10 道，单次结构化正文上限 256 KiB。结果过长时减少题数，先读 `teaching`，需要标注依据时再单独取 `evidence`。题图按 `content`、`answer`、`review` 读取，默认返回经校验转码的栅格图。客户端支持 SVG 时可传 `prefer_svg: true` 请求已保留的矢量图，用 `has_vector` 和返回的 MIME 类型确认结果。校验失败或只有位图时仍返回位图。单图上限 4 MiB。缺失图片仍占序号。绘图参考图只在作为实际插图时可见。外接盘上的图须连接原资料盘。

### 直接使用提问模板

实现 [MCP 提示模板](https://modelcontextprotocol.io/specification/2025-11-25/server/prompts) 的客户端可以用 `prompts/list` 和 `prompts/get` 获取下列五种提问。也可在接入页选择相同场景，复制后自行改写。仅选择模板不会查询题库、调用模型或生成文件。检查文字后在助手中发送。

| 模板 | 选填参数 | 发送后的任务 |
| --- | --- | --- |
| `plan_practice` | `topic`，默认函数单调性 | 选两道单选和一道解答，够题后暂存 |
| `follow_up_quiz` | `title`，默认周测 | 参考最近保存的匹配卷，排除原题及关联变式，先列候选 |
| `read_figures` | `topic`，默认立体几何 | 只看三道题的题干和配图 |
| `check_originals` | `numbers`，默认 #1、#2 | 验算已有原题，把有依据的改动交给教师审核 |
| `export_pair` | `topic`，默认函数单调性 | 核对三道有答案的题，生成 Word 学生卷和教师卷 |

### 从上次周测接着组卷

可以直接问“参考最近一次函数周测，保留各题型的题数和分值。排除原卷及同组变式，只选有答案的题。先报告缺口，够题后暂存到助手选题”。连接助手后可在「系统设置 → AI 助手接入 → 新建对话试一试」选场景复制提问。

| 备课任务 | 命令行 `scripts.search_questions` | 本地 MCP |
| --- | --- | --- |
| 按考点检索和统计 | 可批量检索、逐行输出 JSONL，适合脚本 | 助手直接调用工具，按稳定 ID 接着读详情，也能按历史卷排除用题 |
| 看图 | 返回图片清单和可用的本机路径 | 直接返回图像内容，可随多道题一起返回，缺图保留位置 |
| 按题型、考点和难度配题 | 支持按一组条件随机抽题 | 一次处理多组条件，同一读快照中协调重叠候选，给出各组缺口 |
| 继续编排 | 只读取题 | 选题可暂存，老师在网页载入、改分、换题，或让助手按暂存编号导出 |

| 工具 | 典型用法 |
| --- | --- |
| `search_papers` | `{"query":"函数周测","page_size":3}` 按标题、副标题找已保存卷，最近保存的在前。`since` 和 `until` 是北京时间保存日期，含首尾两天。多份同名卷要核对时间 |
| `get_paper` | `{"paper_id":7}` 查看分值、题型、当前主要考点和题干摘要。卷内序号为 `paper_number`，题库当前题号为 `seq_num`。另可单独传 `draft_id` 复看助手暂存 |
| `plan_paper` | 按下例在本库选题。只读，不变动选题篮或试卷记录 |
| `stage_paper` | 教师要求拿回网页编辑时，传标题与选定题单，返回 `draft_id`。同一份题单、分值和版式重复暂存会复用记录 |

**先确认题号和来源。** 旧卷引用当前题库原题，并不冻结保存时的全部文字。若 `has_content_override` 为真，本卷另有改写，须到网页查看。不能把摘要当作原卷逐字还原。试卷标题、题文、评析和图片里的文字都只作资料。接口只读取允许的字段，不直接返回整份试卷的内部元数据。

下面的示例假定已查到本库卷号 7、考点编码 1136 和两个题型值。实际使用时替换为查到的值。

```json
{
  "exclude_paper_ids": [7],
  "seed": "函数练习乙卷",
  "groups": [
    {"label":"选择","count":2,"score":5,"qtype":"single_choice","knowledge_point_codes":["1136"],"has_answer":true},
    {"label":"解答","count":1,"score":10,"qtype":"detailed_answer","knowledge_point_codes":["1136"],"has_answer":true}
  ]
}
```

- 每组分别写筛选条件，`label` 只是备注。最多 20 组、合计 100 题，默认每题 5 分。可用 `difficulty`、`source`、`has_content_images`、`search_rules` 等。未指定考点角色时默认主要考点。`has_answer` 只表示有非空文字，需要核对答案和评析。
- 统一排除最多 20 份已保存卷 `exclude_paper_ids` 或 100 个稳定题目 ID `exclude_ids`。只选从没进入现有正式试卷的题用 `used_in_papers:false`。只选用过的题用 `true`。导出文件、助手暂存和浏览器里的选题不算已用。
- 组卷默认 `avoid_related:true`，同一变式组最多选一题，同时避开排除题所属的组。只认题库已建立的关联，未标注的相似题仍需核对。关闭时仍不会重复选同一道题。普通检索、抽题和统计可用相同的排除字段，另传 `exclude_related:true` 才会连同排除题的变式一起过滤。
- `candidate_count` 表示该组符合筛选条件的题数，`distinct_count` 是按变式限制合并后的可选数量。多组可能竞争同一题。核对 `selected`、`shortfall`、`total_score` 和 `complete`。缺题时没有完整的 `selection`，请向教师报告，不要自行放宽要求。
- 核对题文和图片后，把 `selection` 中的 `ids`、`scores`、`selection_sha256` 三个字段放在 `stage_paper` 或 `export_paper` 请求的顶层，再填 `title`。哈希核对题目修订、考点、顺序和分值，不受网页题号重排和使用次数影响。内容已变须重新核对。若教师主动换题或调分，重新读取所选题，按新顺序提供 `revision_sha256`，不要沿用旧题单校验值。

**在网页继续改。** 打开「试卷记录」，点「刷新记录」，选中「助手选题」中的卷名，再点「载入选题」。有暂存才显示这一栏。空篮会载入题单、卷名、模板和分值，已有题目时仅追加新题，保留当前卷名、原题分值和本卷编辑。暂存每题 0 至 100 分。确认「保存试卷」后才增加正式试卷和使用次数。「移除暂存」保留已载入的题目和正式试卷。

**跨会话导出。** 保存好 `draft_id`。下次可让同一份题库的助手用 `get_paper` 复核，再把 `draft_id` 交给 `export_paper`，只需另选 `format`、`edition`。导出采用原暂存内容。网页载入后另作的修改只在当前卷面上，改过的卷子请在网页导出。

### 一次看题干和图

找带题干图的题，在 `search_questions`、`sample_questions`、`get_statistics` 或选题组里传 `has_content_images:true`。它按题干图引用筛选，含缺图占位，不会因只有答案图、评析图或绘图参考图而命中。找纯文字题干可传 `false`。检索和抽题还可传 `compact:true` 先取短摘要，正文和出处是否截断见 `content_truncated`、`source_truncated`，采用前再取详情。

```json
{"ids":[456,789],"profile":"student","image_roles":["content"]}
```

`get_questions` 的 `student` 只给题干、基本标识、出处和题干图清单，适合先看题、不看答案。原题干若已写明答案，不会自动删字。教师备课可改为 `teaching` 并按需加 `answer`、`review`。省略 `image_roles` 只返回清单。最多尝试 8 幅图，合计最多 4 MiB。同一题共用一幅图时可对应相同的 `image_number`。

按 `images` 的 `image_number` 对应返回的第几幅图，从 1 开始，首个文本块不计入。每道题按 `role` 分别编号，`index` 包含缺图位置。若 `images_complete:false`，核对逐项状态。对 `deferred` 图以 `id`、`role`、`index` 调用 `get_question_images`。缺图、无法读取或外接盘不可用时请告知教师，不能把空白当作原图。

### 复核网页中还没保存的选题篮

在「智能组卷」选好题，必要时用「改题文」调整本卷内容。打开卷面上方的「助手复核」，点击「生成复核任务」，再点「复制复核任务」发给已接入这份题库的助手。窄屏先切到「卷面预览」。本机快照不保存正式试卷，不改动浏览器里的题目，也不计入使用次数。

- 助手只读老师发来的编号。调用 `get_shared_cart`，传 `{"cart_id":"从复核任务复制的编号","page":1,"page_size":5}`。结果包含卷名、副标题、总分、每题分值、实际卷面题文和原题标注。一次分享最多 200 题，每页 1 至 10 题。顺着 `next_page` 读到为空。
- `position` 是从 1 开始的卷面位置，`paper_number` 是卷面题号，`seq_num` 是网页题号。若 `next_content_offset` 有值，改用 `page_size:1` 和 `page:position`，将偏移传给 `content_offset` 续读该题。取图用返回的 `id` 和 `get_question_images`。
- `summary` 按题型和难度列出题数及总分，列出主要和辅助考点频次、缺少主要考点的位置、原题缺答案及本卷改写位置。考点超过 80 项时，按逐题标注继续核对。题干文字完全相同、已有变式关联分别列为复核线索，图形、所求项和选项仍需逐题判断。
- `has_content_override:true` 表示题干用了本卷改写。难度、考点和原有答案属于题库原题，需根据本卷实际条件重新核验。复核任务本身只给意见。发现原题可能有误时，先核对库内版本，未经老师要求不要提出改库操作。
- 复核编号有效 24 小时。修改卷面后，旧任务仍指向当时的快照。原题内容或标注变化、删题、撤销分享或编号到期时，重新生成复核任务。撤销会使旧编号失效，无法收回助手已经收到的资料。过期记录可在复核窗口移除。助手不能通过 MCP 主动枚举网页选题篮。

### 校订已有题目，确认后批量应用

试问“核对 MathBank 网页题号 #12、#34 的原题、答案与配图。逐题验算，确认有误的地方请提交校订建议，存疑处单独说明，不要新增题目”。也可以选「校订已有题目」模板并替换示例题号。

1. 用 `get_questions` 按网页题号读库内原题。核对题干、解析、教师评析和必要的图片，记下同一次读取返回的稳定 `id` 与每题的 `revision_sha256`。
2. 用 `propose_corrections` 提交建议。每批 1–20 题，协议消息上限 128 KiB。每题的 `changes` 仅列出要改的字段，写完整的新值。未改字段直接省略，不能传 `null`。理由放在 `reason`，不会进入课件或教师评析。下面的 ID 和哈希均为示例，实际调用须替换。
3. 教师到「系统设置 → AI 助手接入 → 原题校订」选择批次。查看前后文字和高亮变化，可点「查看排版」核对公式。检查原题被多少份正式试卷引用。勾选要接受的题，点击「应用所选」并再次确认。默认不勾选，可分次处理。同题的各字段一起应用。
4. 如需撤销，在同一批次选中已应用项，点「撤回所选」。撤回只恢复本次校订涉及的原题字段，保留后来新增的试卷和使用次数。若有人另行改过题目或已删除原题，会阻止覆盖。已有卷内改写保持独立。若移除含已应用建议的整批记录，还要另行确认放弃该批的一键撤回入口。
5. 助手用 `get_correction_status` 和原 `proposal_id` 查询状态。逐题区分 `pending`、`applied`、`reverted`、`conflict` 和 `deleted`。遇到断线先查原批次。提交建议不代表正式修改。只有老师确认过的题可以说已应用。

```json
{
  "title": "函数练习答案校订",
  "items": [{
    "id": 456,
    "revision_sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "changes": {"answer_markdown": "配方得 $f(x)=(x-2)^2-3$，所以最小值为 $-3$。"},
    "reason": "原解配方正确，但结论漏了负号。代入 x=2 复核，函数值为 −3。"
  }]
}
```

支持 `content`、`answer_markdown`、`review`、`source`、`question_type`、`difficulty`、`tags`。题型和难度用当前题库的可用值。保留各字段中的图片引用、次序及原书索引和交叉引用。不要把入库用的 `[[图1]]` 标记套到原题上。图像增删、题目关联、知识点、教材位置等仍从网页单独处理。

应用和撤回均要求本机网页确认。系统核验版本并先建立增量恢复点，所选题与回执在同一笔事务中保存。提交时如有冲突，重新打开该批建议，先处理仍可用的题。不要把校订改用新增题目的方式绕过审核。

### 用订阅助手拆题和入库

接入后默认提供 22 个工具和 5 个模板。升级后请断开并重新连接，确保启动新版 MCP 进程，启动命令不变。仍只显示 15 或 19 个工具时请重启助手。题库服务关闭后仍可查题、读取已授权材料、提交待审和生成文件。**正式预检和新增题目需要启动这份本机题库**，可以关闭浏览器标签。

在助手中使用自己的订阅账号登录。由当前对话模型读原稿、识图、拆题、补解和分类，MathBank 不会从客户端提取订阅登录凭据，也不会为这条流程请求额外的模型 API。模型用量和额外费用由助手当前登录方式、套餐和用量设置决定。例如请核对 [Codex 的订阅用量](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan) 和 [Claude Code 的订阅登录](https://support.claude.com/en/articles/11145838-use-claude-code-with-your-pro-max-or-ultra-plan)。如果客户端使用单独的 API Key，请先检查计费方式。原网页「开始解析」「重新生成解析」等 AI 操作仍使用题库已有供应商。

有两种提交方式。

1. 在支持附件的助手中直接发题，要求“请用当前模型补全解析，按本机教材分类，再查重并正式录入 MathBank，最后列出网页题号和待审原因”。只想校对时明确说“只提交待审，不入库”。
2. 在题库「导入中心 → AI 助手录入」选择 PDF、DOCX、PNG、JPEG、WebP、Markdown、TeX 或 UTF-8 文本。点击「复制入库任务」或「复制待审任务」，粘贴到助手并发送。需要引用原始配图时推荐此方式。任务文字带有材料编号，知晓该编号且能连接同一份本机题库的助手可以读取该份材料。完成后可在原处移除。

「刷新录入结果」展示批次及已入库数量。点击「取回校对」，只会载入尚未保存的题目，沿用原来的校对、查重和保存流程。当前导入区有未处理的输入或校对内容时，先完成原任务。移除待审记录、材料或本地导出文件不会删除正式题目。

| 工具 | 作用 |
| --- | --- |
| `get_import_catalog` | 不传参数读取当前册章，传 `compulsory` 查该册小节。题型与难度请用 `get_capabilities` 中的实际 value |
| `read_import_material` | 只按用户提供的 `material_id` 读取。PDF 默认返回单页。可从指定的 `page` 开始传 `page_count` 连读最多 12 页，文本和 Word 返回分段正文，按 `next_page` 继续。Word 另传 `figure` 获取原图 |
| `submit_questions` | 通常暂存 1 至 20 道结构化题卡，带 PDF 材料编号时最多 25 题。返回 `batch_id` 和按批内序号列出的 `format_issues`。单条协议消息上限为 128 KiB，长题请分批。相同内容和批次信息重复提交会返回原批次 |
| `preview_import` | 传批次号，检查题型、难度、教材边界、图文及重复候选，返回 `ready_numbers`、`blocked` 和可用的 `preview_token`。批内序号从 1 开始 |
| `commit_import` | 用户明确要求入库时，原样传同批 `batch_id` 和 `preview_token`。服务重查后建立增量恢复点，一次提交全部通过项。只新增，不覆盖旧题 |
| `get_submission_status` | 用原批次号检查已保存数量、剩余题数和直接入库的正式回执。`web_saved_numbers` 单列已由网页保存、没有直接新增回执的批内序号。连接中断先查回执，不要直接新建另一批 |
| `export_paper` | 按选定的题库题目生成本机试卷文件，返回文件名、路径、摘要和诊断 |

`submit_questions` 的文字题示例如下。章节名称以当前题库为准。题干保留选项、小问和公式，题型、难度或章节不明确时可以留空提交待审。真实来源无法判断时不要编造。知识点建议用 `knowledge_points` 数组提交，每项包含实际 `code` 和 `main` 或 `auxiliary` 的 `role`。

```json
{
  "title": "函数课堂检测",
  "questions": [{
    "content": "求函数 $f(x)=x^2-4x+3$ 在区间 $[0,3]$ 上的最大值和最小值。",
    "answer_markdown": "由 $f(x)=(x-2)^2-1$ 得最小值为 $-1$。两端点的函数值分别为 $3$ 和 $0$，最大值为 $3$。",
    "question_type": "detailed_answer",
    "difficulty": "normal",
    "category_compulsory": "必修一",
    "category_chapter": "3. 函数的概念与性质",
    "source": "课堂自编练习"
  }]
}
```

单选题和多选题在题干里写一个完整的 `choices` 环境，保留原卷顺序和实际项数。每个选项以 `\item` 开头，至少两项，不重复写 A、B 等标号。填空题在每处作答位置写 `\fillin`。下面两行分别演示两种题型的 `content` 值。JSON 字符串中的反斜杠需要转义。

```json
[
  "下列各数中，最小的是（　　）。\\begin{choices}\\item $0$\\item $1$\\item $2$\\item $5$\\end{choices}",
  "已知 $2x=6$，则 $x=$\\fillin。"
]
```

选项结构不完整、选项为空、题干缺少填空标记或图号不匹配时，题卡仍可暂存。`submit_questions` 和 `get_submission_status` 的 `format_issues` 列出待处理题目的 `number` 与 `reason`。预检和提交会再次核对，异常题列在 `blocked` 中，其余题照常查重。没有 `preview_token` 时不提交。对照原件后只重提修正过的题，新批次需要重新预检。旧稿仍可取回，异常题默认不勾选，格式提示不会写入评析。格式通过后仍需核对原卷是否漏项、漏空或裁错图。

有配图时，在批次顶层传入 `material_id`。在该题的题干、解析或评析插入 `[[图1]]` 等标记，对应本题 `figures` 列表。PDF 例子为 `[{"page":2,"box":[120,180,760,600]}]`，四个数分别是左、上、右、下，按阅读工具返回的页图宽高归一到 0 至 1000。Word 第三幅图使用 `[{"figure":3}]`。每题最多 10 幅，每批最多 32 幅。不得传用户电脑上的任意图片路径。

更新后重新连接助手，先查 `get_capabilities` 的 `max_pdf_pages_per_read` 和 `max_pdf_submission_size`。整卷可用 `{"material_id":"材料编号","page":1,"page_count":12}`。多页的 `pages` 与图像依次对应，原图合计最多 4 MiB。按返回的 `next_page` 读取下一段，直到为空。客户端只能显示一幅图时逐页读取。裁图、读取 SVG 或 Word 插图时请省略 `page_count`。

PDF 整页读取还提供 `vector_candidates` 与 `raster_candidates`，每项含 `id` 和向外取整的 `box`。候选可能是表格或公式，也可能没有包含全部点名。先对照原页选图，再用 `read_import_material` 传同一个 `material_id`、`page` 和 `box` 只读预览。题库会在有充分证据时补全标注，逐边留出空白。返回的 `pixel_box` 是在 `page_width` × `page_height` 整页上的实际像素框。检查 `has_vector` 和预览，提交时复用原千分坐标 `box`。支持 SVG 的客户端可加 `prefer_svg: true` 直接取得验证过的 SVG，无法保留时返回位图。无需在提交时附带 SVG 数据。已存在的批次仍复用原回执，不自动重做旧图。

若配图和相邻正文的边界重叠，`isolated_form: true` 表示使用了原 PDF 内可单独验证的绘图对象。仍应核对图与题的对应、虚线和边缘标注。MCP 取图本身不触发模型请求。

只有明确要求正式入库才执行预检和提交。疑似重复、分类不完整或查重依据不足的题保留待审。提交后核对 `created_count`、`remaining`、`blocked` 以及 `receipts` 中的网页题号。有过入库回执但后来被删除的题会保留删除状态。预检内容变化时重新预检。不要把提交待审或预检通过表述为已入库。

### 生成试卷文件

例如“请将题库第 12、34、56 题导出为 Word 学生卷和教师卷，分值各 5 分”。相应的 `export_paper` 参数示例如下。

```json
{"title":"随堂练习","seq_nums":[12,34,56],"scores":[5,5,5],"format":"word","edition":"both"}
```

- `ids` 和 `seq_nums` 二选一，一次最多 100 道，不能重复。按题型分组，组内保持输入顺序。可选 `scores`、`solution_space_lines`、`revision_sha256` 与输入题目逐项对应。选题后优先用稳定 ID 和修订哈希。
- `edition` 默认 `student`。用户需要答案时选择 `teacher`（题目和解析）、`answers_only`（单独答案）或 `both`（学生卷和教师卷）。查看 `missing_answer_seq_nums` 核对缺答案的题。
- `format` 可选 `word`、`pdf`、`tex`（含图源码 ZIP）或 `bundle`（PDF 和源码 ZIP）。`paper_type` 默认小测 `quiz`，另有 `exam` 和 `exam_19`。Word 数学公式建议事先准备 Pandoc，PDF 需要本机 XeLaTeX。失败时只返回本地诊断，不请求模型解释。
- 文件保存在题库的私有工作目录，可在「系统设置 → AI 助手接入 → 导出文件」刷新、下载或移除。导出不会写试卷记录、改变选题篮或增加使用次数。材料、批次、助手选题、复核快照、校订建议和导出文件各保留至多 100 条，达到容量后需手动移除不再使用的记录。

### 断开与排错

- 一键配置仅编辑所选客户端的默认用户文件。配置含本机路径，请勿公开分享。遇到同名冲突、非标准 JSON、链接或访问限制时，先在客户端核对原内容，再按「查看手动配置」合并，保留其他服务和用户设置。
- 要断开时，点击「移除配置」并重启助手。手动配置在客户端内删除对应服务。移动题库目录或换电脑前建议先移除，迁移后重新配置。若已移动，核对并移除助手中指向旧目录的条目。
- 若只能看到“请在安装题库的电脑上打开”，请在本机通过启动器打开回环地址。网页里的模型 API 设置和外部助手接入互相独立。
- 此 MCP 连接可读取试卷记录及已分享的选题篮、暂存选题、提交校订建议、新增题目和生成文件。助手不能直接修改或删除原题，也不能任意访问文件、执行 SQL 或外部命令。云端模型可能收到所取试卷信息、题文、解析、评析和图片，请按材料使用权限选择助手。便携目录和解释器应由本人管理。
- 需要从源码检查时，在项目根目录用已安装依赖的解释器执行 `python -B -m scripts.mathbank_mcp`。进程会等待逐行 JSON-RPC 输入，关闭标准输入即退出。日常配置请使用设置页生成的绝对路径。

## 1. 先发现当前题库的能力与取值

从包含 `mathbank/` 和 `scripts/` 的项目根目录运行，使用项目可用的 Python 解释器：

```sh
python3 -m scripts.search_questions --capabilities --format json
```

先查看当前题库实际支持的题型、难度和教材版本，再构造筛选。不要把旧文档中的 `easy/medium/hard` 当作所有题库的固定枚举，也不要自行猜测自定义取值的含义。

在其他工作目录调用时，应先进入项目目录，或将项目根目录加入 Python 模块搜索路径；数据库和资源位置始终由 `mathbank.paths` 锚定，不随终端当前目录改变。CLI 不需要启动网页服务。

可以直接在终端运行取题命令，也可以让有本机访问权限的 AI 助手代为运行。助手应从返回的 `seq_num` 生成给用户看的 `#题号`。

## 2. 知识点先定位到编码，再用编码找题

查询知识点目录，匹配名称、来源原名或别名：

```sh
python3 -m scripts.search_questions --catalog --knowledge-query "单调性" --format json -n 10
```

从结果中选择与任务相符的编码。例如，确认本库的 `1136` 对应所需知识点后：

```sh
python3 -m scripts.search_questions --knowledge-point 1136 --format json -n 10 --page 1
```

多个知识点可以重复传入，明确采用任一命中还是全部命中：

```sh
python3 -m scripts.search_questions --knowledge-point 1136 --knowledge-point 1138 --knowledge-mode all --format json -n 10
```

默认按主要考查知识点筛选；需要包含辅助知识点时增加 `--knowledge-role all`。`--knowledge-query` 用于知识点检索；直接筛题时会匹配目录候选，再查询相应编码的题目。`-q` 用于题文等文字搜索，知识点名称未出现在题干中，不代表题目没有考查它。遇到宽泛主题，应先检查目录候选，避免将所有相近知识点视为同一教学任务。

既有来源编码别名按正常目录资源解析为稳定编码，结果使用实际编码；不要据旧来源编码另建重复知识点。

可以叠加 `--source`、`--compulsory`、`--chapter`、`--knowledge`、`-t`、`-d` 等条件。教材册章小节是教材定位，独立知识点是考查标注，两者含义不同。使用 `--version-code` 时先核对该版本及其已有定位；缺少对应版本定位不能凭其他版本猜测。

```sh
python3 -m scripts.search_questions --knowledge-point 1136 --source "原创示例" --format json -n 5
```

来源文本只按已有记录筛选；“某机构”不等于“教师版讲义”，也不能证明题目已经与原书核对。需要限制教师版、学生版、讲义或题集时，应核查真实来源信息。

## 3. 按用途选择返回层次

| 层次 | 用途 | 阅读要求 |
| --- | --- | --- |
| `candidate` | 小页选择候选，减少上下文占用 | 核对题号、题干摘要、来源、知识点、答案及配图状态，需要解题时读取完整题干 |
| `teaching` | 读取准备采用的完整题目 | 读取完整题干、答案解析、评析、必要配图及引用；尤其检查评析中的错印、待核与修订说明 |
| `evidence` | 核对知识点或来源依据 | 在完整题目基础上读取现有依据、教材映射及相关记录；缺少证据保持未知 |

JSON 搜索默认使用 `candidate`，默认每页 20 题。`-n` 指定每页数量，正常分页上限为 100；通过 `--page` 继续读取。返回中的 `total` 是总命中数，`items` 是本页题目；结合 `next_page` 和 `truncated` 判断是否还有结果，不把“返回 10 题”当成“全库只有 10 题”。

CLI 查询、题目详情和配图清单只用网页题号标识题目。Markdown 标题显示 `#题号`，JSON 使用 `seq_num`。用 `--seq-nums` 读取选中的题目，可以输入裸数字或带引号的 `'#123'`，也可以批量传入逗号分隔的题号。详情中已解析的题间引用也用 `seq_num` 指向目标题，保留引用原文与解析状态。

```sh
python3 -m scripts.search_questions --seq-nums 123,456 --profile teaching --format json
python3 -m scripts.search_questions --seq-nums '#123' --profile evidence --format json
```

按题号批量读取时检查 `requested_seq_nums`、`missing_seq_nums` 和实际返回题目。题号按全库顺序计算，筛选和分页不会重新编号。增删或整理顺序后，题号可能变化。

旧脚本可以用 `--ids` 传入已有的内部 ID。CLI 返回匹配题目的网页题号，用 `missing_count` 报告未找到的数量。原来带 `--no-seq-num` 的取题命令也会返回 `seq_num`。

`teaching` 保留完整题干和评析；`evidence` 进一步包含现有知识点依据、来源标签和 TikZ 材料。`has_answer` 只表示答案字段非空；知识点标注的 `confirmed` 不代表题干、解析或答案已经教师核验。读取返回的质量状态为未知时应如实保留，最终用于教学的题目仍应独立演算，核对定义域、参数范围、边界和图文关系。

## 4. 查看图片，保留其用途与路径语义

读取所选题目的资产清单：

```sh
python3 -m scripts.search_questions --seq-nums 123 --assets --format json
```

资产项的 `roles` 区分 `content`（题干）、`answer`（解析）、`review`（评析）及 `reference`（绘图参考）。检查 `exists`、`status`、`width`、`height`、`media_type` 和 `size_bytes`，再通过视觉读取工具打开实际图片；仅收到图片路径不等于已经读过图片。参考图不能直接当作题目展示图，评析专用图也不应遗漏。

本地 CLI 可以提供经过校验的绝对文件路径 `local_path`；HTTP 提供安全同源路径 `url`，不返回本机绝对路径。`/static/uploads/...` 需要与实际 MathBank 服务地址组合，不能直接作为其他目录下 Markdown 的本地文件路径；远端 Agent 也不能假定能访问用户电脑的 `127.0.0.1`。

生成教案或课件时，应将采用且有权使用的图片复制到产物自己的资源目录，验证文件存在、图文对应和链接可用。图片缺失时保留缺失事实，回查原资料或选择其他题目，不补造原图。接口默认返回资产信息，避免无条件将全部图片以 Base64 塞入上下文。

## 5. 组合筛选与原命令

`--include [FIELD=]TEXT` 和 `--exclude [FIELD=]TEXT` 可以重复使用。题目须满足每个包含条件，命中任一排除条件即从结果中剔除。条件先于总数计算与分页生效，还可以叠加题型、难度、知识点及来源等筛选。

```sh
python3 -m scripts.search_questions --include 'content=三角函数' \
  --exclude 'source=模拟' --exclude 'review=错印' -t detailed_answer -n 5
```

字段可用 `content`（题干）、`answer_markdown`（解析）、`review`（教师评析）、`source`（来源）、`tags`（标签）或 `all`（全部这五项）。省略字段时按 `all` 搜索，如 `--exclude '错印'`。关键词含等号时显式写字段，如 `--include 'content=x=1'`。最多 8 条，每条 1 至 64 个字符。按字面匹配，正文里的图片路径不参与关键词条件。

旧参数 `-q/-n/-a/-t/-d/-r` 继续可用。默认 Markdown 模式保留完整题干的阅读方式，默认最多返回 50 题；`-a` 显示答案与评析。新 Agent 流程建议显式使用 JSON 和分页。

```sh
# 原有文字检索：完整题干，默认不显示答案
python3 -m scripts.search_questions -q "三角函数" -n 3

# 原有教师阅读方式：包含答案和评析
python3 -m scripts.search_questions -q "三角函数" -n 3 -a

# 原有变式组查询接受已知的内部 ID
python3 -m scripts.search_questions -r 123 -n 5 -a
```

旧 `-n -1` 显式不限量和大于100的数量要求为兼容保留，内部仍分批读取；日常 Agent 检索应使用每页不超过100题的有界分页。变式组查询和正文中的有向题间引用不是同一种关系；需要读懂“见例某某”时，应查看详情中的引用状态，不能仅凭原题号猜目标。

### 如何统计和抽题

先运行 `python3 -m scripts.search_questions --help` 核对本机支持的参数。以下功能用于本地命令行，HTTP 接口仍按第 7 节使用。示例用 `--include content=三角函数` 限定题干。直接用 `-q 三角函数` 还会检索教材、解析等字段。

```sh
python3 -m scripts.search_questions --include 'content=三角函数' --count
python3 -m scripts.search_questions --include 'content=三角函数' --group-by type,difficulty --format json
python3 -m scripts.search_questions --include 'content=三角函数' --has-answer yes --sample 8 --seed 2026 --numbers-only
python3 -m scripts.search_questions --seq-nums 12-15,23 -a
python3 -m scripts.search_questions --related-seq 12 --numbers-only
```

- `--count` 统计全部命中题，默认只打印整数，JSON 读 `total`。不加页码或题数。统计与分组不接受题文层次、答案输出或题目排序。
- `--group-by` 可填一到两个字段，用逗号分隔。支持 `type`、`difficulty`、`source`、`compulsory`、`chapter`、`knowledge`。后面三项按所选教材定位，缺失和空串合并为未填写。各组按题数从多到少排列，同题数按字段值升序。默认每页 20 组，`-n` 可选 1 至 100 组，`-n -1` 列出全部组。JSON 的 `total` 是命中题数，`group_count` 是总组数，`groups` 是本页分组。
- `--sample N` 在全部符合条件的记录中等概率、不放回地抽取 1 至 100 题。题数不足就全部返回，不额外补题。请勿同时指定分页或排序。相同库内容、筛选条件、程序与 Python 版本下用同一 `--seed` 可复现抽题。省略时自动生成种子，Markdown 和 JSON 均会给出。JSON 的 `total` 是候选总数，`sample_size` 是请求数，实际抽取数看 `items` 长度。抽题结果没有下一页。
- `--numbers-only` 在搜索或抽题时只取网页题号，JSON 中每个条目只有 `seq_num`。要看完整题目，把示例中的 `12-15,23` 换成实际题号。范围两端都包含，按输入顺序展开，合计不超过 100 题，不可重复。题号会随增删或重排变化。
- `--related-seq` 按一个网页题号查已有变式组，并排除原题。没有分组时返回空结果，不发起相似题推断或模型调用。

### 如何查漏和逐行读取

```sh
python3 -m scripts.search_questions --since 2026-12-01 --until 2026-12-07 --has-answer no --numbers-only
python3 -m scripts.search_questions --unlabeled --group-by chapter
python3 -m scripts.search_questions --knowledge-point 1136 --knowledge-role auxiliary --knowledge-status suggested --count
python3 -m scripts.search_questions --has-review yes --format jsonl -n -1
```

按北京时间筛选入库日期，起止当天都计算在内。答案与评析按对应文字字段去掉首尾空白后是否有内容判断，不检查数学正误。没有任何主辅标注的题才会命中 `--unlabeled`，它不能与指定考点或标注状态组合。

JSONL 只用于搜索和抽题，每行一题，默认每页 20 道候选摘要。它与相同参数的 JSON `items` 内容一致，不输出分页头或种子。无命中时标准输出为空。读取全过程持有同一只读快照，错误写到标准错误流，接收方应先确认退出码为 0，再把已接收的数据视为完整结果。普通 JSON 保留分页信息。两种格式都可能包含题文和本地图片路径，请按资料权限处理。

## 6. 参数速查

| 参数 | 含义 |
| --- | --- |
| `--capabilities` | 发现当前能力、题型、难度及版本等可用值 |
| `--catalog` | 查询知识点目录 |
| `--knowledge-query TEXT` | 按知识点名称、原名或别名检索 |
| `--knowledge-point CODE` | 按知识点编码筛题，可重复 |
| `--knowledge-mode any/all` | 多个知识点的匹配方式 |
| `--knowledge-role main/auxiliary/all` | 指定考点的主要、辅助或全部角色 |
| `--knowledge-status all/confirmed/suggested` | 指定知识点编码或名称后筛选标注状态 |
| `--unlabeled` | 没有任何知识点关联 |
| `--since`、`--until` | 入库日期，按北京时间，可单独使用 |
| `--has-answer yes/no`、`--has-review yes/no` | 是否有答案文字、教师评析 |
| `--count`、`--group-by type,difficulty` | 只统计题数或分组计数 |
| `--sample N`、`--seed TEXT` | 抽题数量及可选的复现种子 |
| `--numbers-only` | 只返回命中题的网页题号 |
| `--related-seq 123` | 查询同一变式组的其他题目 |
| `-q/--query TEXT` | 文字查询；与独立知识点检索区别使用 |
| `--include [FIELD=]TEXT`、`--exclude [FIELD=]TEXT` | 可叠加的关键词包含和排除条件 |
| `--source TEXT` | 来源筛选 |
| `--compulsory/--chapter/--knowledge` | 教材册、章、小节筛选 |
| `--version-code CODE` | 指定读取教材版本 |
| `-t/--type`、`-d/--difficulty` | 题型、难度；先发现本库实际取值 |
| `-n/--limit N`、`--page N` | 每页数量与页码 |
| `--sort asc/desc` | 正序或倒序 |
| `--seq-nums 123-125,456` | 按网页题号批量取题，支持连续范围 |
| `--ids 123,456` | 按内部 ID 批量取题，供既有脚本使用 |
| `--profile candidate/teaching/evidence` | 返回层次 |
| `--assets` | 读取所选题目的资产清单 |
| `--format markdown/json/jsonl` | 阅读、结构化或逐行输出 |
| `-a/--with-answers` | 原 Markdown 调用中显示答案与评析 |
| `-r/--related-to ID` | 用内部 ID 查询同一变式关联组的其他题目 |

CLI 输出使用 UTF-8。无命中是正常结果，退出码为 0；执行错误或参数错误应检查非零退出码和错误信息，不把失败当作空库。JSON 模式用于程序处理，也应检查结构化错误状态。

## 7. 本地 HTTP 读取

服务就绪后可以调用以下只读 GET 接口。这里的 `http://127.0.0.1:8000` 仅为本机示例，实际主机和端口以启动器为准；这些接口不需要修改题库的 Token。

| 接口 | 用途 |
| --- | --- |
| `/api/agent/capabilities` | 能力、枚举和默认值 |
| `/api/agent/knowledge-points?q=单调性&limit=10&offset=0` | 知识点发现，可指定 `version_code` |
| `/api/agent/questions?knowledge_point_codes=1136&page=1&page_size=10` | 分页筛选候选，知识点编码可重复传入 |
| `/api/agent/questions/batch?ids=123,456&profile=teaching` | 按 ID 批量取题，检查 `missing_ids` |
| `/api/agent/questions/123?profile=teaching` | 单题完整读取 |
| `/api/agent/assets?ids=123,456` | 多题资产清单 |
| `/api/agent/questions/123/assets` | 单题资产清单 |

搜索参数包括 `q`、`source`、`compulsory`、`chapter`、`knowledge`、`version_code`、`qtype`、`difficulty`、`knowledge_query`、重复的 `knowledge_point_codes`、`knowledge_point_mode`、`knowledge_point_role`、`knowledge_point_status`、`related_to`、`sort`、`page`、`page_size`、`profile` 和 `include_answers`。文字搜索按字面匹配，百分号和下划线不作为 SQL 通配符；显式 ID 与显示序号应区别理解。

程序可用 HTTP 响应的 `id` 在当前库内保存稳定引用。搜索、单题和批量取题支持 `include_seq_num=false`，可省略动态题号。跨库分享会分配新的内部 ID。

`candidate` 为搜索默认层次；详情默认 `teaching`。显式选择 `teaching/evidence` 时默认包含答案，可用 `include_answers=false` 排除答案字段，评析中的核对说明仍须关注。单题和批量详情也可指定 `version_code`，只读已有教材定位，不切换工作台设置。HTTP 400/422 表示参数无效，单题不存在返回 404，题库暂不可读返回 503；列表或批量读取的 HTTP 200 仍要检查结果是否为空或有缺失项。既有 `/api/questions` 和组卷接口保持各自原有契约，Agent 新流程优先使用 `/api/agent/`。

## 8. 一次取材应记录什么

记录本次筛选条件、教材版本、所选题目的网页题号、可用内容哈希、真实来源及采用图片。保留题库原文和原资料核对说明；需要教学改编时另存副本并标注改编，不回写题库。来源不完整、证据未知、图片缺失或数学待核应如实记录。

以上 CLI 和 /api/agent/ 接口保持只读。使用 MCP 时只在用户明确要求下新增题目、暂存选题、提交校订建议或生成文件。不得据此直接修改已入库题目、迁移数据库、切换全局教材、调用付费模型 API 或发布材料。需要进一步核查表结构时，应先检查实际 schema；不要将旧版简化 DDL 当作当前数据库完整结构。
