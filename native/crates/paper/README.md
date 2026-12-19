# 原生试卷导出（P9，Windows 隔离实验）

仅供带冻结提交标记的 P5 实验库与显式原生引擎路由使用。旧客户端请求、正式题库、文件对话框均不在这里替换。服务从只读题篮快照获取原题；请求仅携带题号、顺序、分值及卷面设置，不信任客户端传入的替代答案与路径。

- `POST /api/native-engine/paper/export/{tex,pdf,bundle,word}` 保留学生/教师模式、`as_single_docx`、`target: "sheet"`、`exam_19` 固定题号。TeX ZIP 不需要安装排版器；PDF/完整 ZIP 需要本地 XeLaTeX 与完整 TeX Live 字体/宏包。Word 使用本地 Pandoc 3 的沙箱；必要时由 XeLaTeX、pdftocairo 生成局部回退图。没有下载、HTTP 服务器或 Python 排版服务。
- `GET /api/native-engine/paper/export/preflight/{id}` 查询按实验库保存的最后 50 次原生预检。成功的二进制响应带 `X-Export-Preflight-ID`，Word 另带原生/回退公式数量。未安装组件、公式边界不完整、缺字体或缺图会显式失败，不交付不完整的文件，也不重放请求。
- 程序只携带受控模板。TeX 组版支持普通本地题文、Markdown 图与简表、简单 tabular、choices、常见公式环境及受限静态 TikZ 路径，禁用 shell escape，不执行任意 TeX 项目。较复杂图形可使用绑定的已存预览。并非旧排版引擎全部样本的替代品：任意宏/包、复杂合并表格、自由 TikZ 或自定义模板须保留兼容流程；A4 浏览器实测预览控件未替换，不能保证浏览器、TeX 和 Word 逐像素或逐页相同。
- 运行 `cargo test --locked --manifest-path native/Cargo.toml -p mathbank-paper` 和 `cargo test --locked --manifest-path native/Cargo.toml -p mathbank-api --test p9_exports`。运行 `cargo run --locked --manifest-path native/Cargo.toml -p mathbank-paper --example p9_artifacts -- --mixed --symbols` 从零创建合成实验目录，输出同时含表格、图形、可编辑公式和明确回退的试卷、分页样本及现有学校数学符号样本。使用 `python -B -m native.validation.p9_artifacts <输出的目录名> --word` 检查创建的文档与每页渲染。可选 Word 检查只以独立、不可见、禁用宏的真实 Windows Word 实例只读打开本例生成的文档；不附加到用户已有窗口。没有 Word 时省略 `--word`，此时 XML/渲染检查不等于 Word 真机验收。


## P10 原生壳与旧卷面接口

- 新建原生库与冻结 P5 实验库使用同一库标记验证。旧 /api/paper/export/{tex,pdf,bundle,word} 及 /api/paper/export/preflight/{id} 仍走原生实现；原生引擎别名保留。学生/教师 PDF、单个/成对 Word、A3 答题卡、三类 ZIP 和下载名分开检查。
- /api/runtime/pandoc/status 和 /api/runtime/xelatex/status 对本机工具执行有时限的版本探测，不写库、不安装、也不表示所有字体宏包都已配置。可通过进程环境中的绝对 MATHBANK_PANDOC_PATH / MATHBANK_XELATEX_PATH，或命令所在 PATH 配置。安装接口不会联网；旧安装任务不可续跑。
- Word 的默认模式为可编辑公式。只有客户端明确传 formula_mode: "raster" 时才使用不含 Pandoc 的内置 OOXML 兼容路径，正文和表格可编辑、公式用经 XeLaTeX 与 pdftocairo 生成的图片。纯文本及普通图片不需要这些工具。缺失可选组件或出现不兼容语法时明确失败；未自动降级或转交 Python。
- 旧的 /api/render_tikz 仅兼容明确的静态坐标路径，并用原生图像上传验证保存 PNG。题文语境、标签复核/自动调整、任意绘图宏不在此范围。
- 执行 cargo build --locked --manifest-path native/Cargo.toml -p mathbank-api --example p10_paper_contract 后，运行 python -B -m native.validation.p10_paper_contract native/target/debug/examples/p10_paper_contract.exe。从冻结提交的合成源码副本进行差分；不用任何真实数据库或模型。验证无 Pandoc 兼容时传 --raster --component-path 并仅提供 TeX Live、pdftocairo 及系统目录（Windows 需要 System32，不含 Pandoc/Python/Node）。Python 只是验证工具，不是运行组件。
