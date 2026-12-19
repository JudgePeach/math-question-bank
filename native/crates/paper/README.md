# 原生试卷导出（P9，Windows 隔离实验）

仅供带冻结提交标记的 P5 实验库与显式原生引擎路由使用。旧客户端请求、正式题库、文件对话框均不在这里替换。服务从只读题篮快照获取原题；请求仅携带题号、顺序、分值及卷面设置，不信任客户端传入的替代答案与路径。

- `POST /api/native-engine/paper/export/{tex,pdf,bundle,word}` 保留学生/教师模式、`as_single_docx`、`target: "sheet"`、`exam_19` 固定题号。TeX ZIP 不需要安装排版器；PDF/完整 ZIP 需要本地 XeLaTeX 与完整 TeX Live 字体/宏包。Word 使用本地 Pandoc 3 的沙箱；必要时由 XeLaTeX、pdftocairo 生成局部回退图。没有下载、HTTP 服务器或 Python 排版服务。
- `GET /api/native-engine/paper/export/preflight/{id}` 查询按实验库保存的最后 50 次原生预检。成功的二进制响应带 `X-Export-Preflight-ID`，Word 另带原生/回退公式数量。未安装组件、公式边界不完整、缺字体或缺图会显式失败，不交付不完整的文件，也不重放请求。
- 程序只携带受控模板。TeX 组版支持普通本地题文、Markdown 图与简表、简单 tabular、choices、常见公式环境及受限静态 TikZ 路径，禁用 shell escape，不执行任意 TeX 项目。较复杂图形可使用绑定的已存预览。并非旧排版引擎全部样本的替代品：任意宏/包、复杂合并表格、自由 TikZ 或自定义模板须保留兼容流程；A4 浏览器实测预览控件未替换，不能保证浏览器、TeX 和 Word 逐像素或逐页相同。
- 运行 `cargo test --locked --manifest-path native/Cargo.toml -p mathbank-paper` 和 `cargo test --locked --manifest-path native/Cargo.toml -p mathbank-api --test p9_exports`。运行 `cargo run --locked --manifest-path native/Cargo.toml -p mathbank-paper --example p9_artifacts -- --mixed --symbols` 从零创建合成实验目录，输出同时含表格、图形、可编辑公式和明确回退的试卷、分页样本及现有学校数学符号样本。使用 `python -B -m native.validation.p9_artifacts <输出的目录名> --word` 检查创建的文档与每页渲染。可选 Word 检查只以独立、不可见、禁用宏的真实 Windows Word 实例只读打开本例生成的文档；不附加到用户已有窗口。没有 Word 时省略 `--word`，此时 XML/渲染检查不等于 Word 真机验收。
