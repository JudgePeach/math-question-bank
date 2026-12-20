# P10 Word 公式对齐：合成 Word 与固定上游差分

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

基线为 `7522ac3aa20f3cfe58eec81697a5934f3568fe8a`，新增参考锁定为 `d63496f1fed2dbcb891cac176ecb3d2d5f0212b3`，不是移动的分支。逐项核对 `ca65b11`、`c2e09d8`、`bd63094` 和 `37b5071` 的实现与相应公式夹具。没有合并 Python 实现或把 Python 加入运行依赖。

- OMML：省略位置的横线按 Word 默认下置。组字符的缺省下括号、公认上下花括号及显式空字符分别处理；不根据位置猜测其它标记。多参数括号分别区分缺省、无值和显式空；只有已确认的分隔符才渲染。根指数、广义运算符及上下限的可见状态独立验证；隐藏却非空、缺算符但仍有限标、未知符号/样式等整段保留待审。未证明的额外布局属性（例如显式不可验证的运算符位置或括号伸缩设置）仍拒绝转换。
- MathType：明确方向的向量和上下标注箭头按具体版本、方向位、槽位及原始字形处理；只有未经过修饰、真实可核验的 CHAR 可以作为方向证据。单侧/双侧括号按源槽位读取；源字形冲突的水平方向花括号保持待审。水平**方**括号、鱼叉、歧义箭头、带指数却缺指数的根式均不会替成一个近似结果。
- 同一组编造的公式分别通过实际 Rust DOCX 提取和 `/api/import/word-source` multipart 入口，与从固定提交独立解包的上游 helper 逐项对照。校验原 DOCX SHA-256、内置 XML 精确字节及每个公式的源区间、MathType 二进制/CFB 原件、被拒绝公式附带的原预览图。未知公式不得出现在公式结果中，相邻原文及证据未移位。不访问真实题库或远程模型。

```powershell
cargo build --locked --offline --manifest-path native/Cargo.toml -p mathbank-document --example p8_word_probe -p mathbank-api --example p8_word_route
python -B -m native.validation.p10_word_upstream --render
python -B -m native.validation.p8_word
cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-document
cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-api --test p8_import_routes
```

`--render` 用仓库随附 KaTeX 对已接受公式实渲，Node 和 Python 仅作为验证工具。上游 helper 会为开放双括号给出 `\left\llbracket …\right\rrbracket`，但本应用的渲染器无法把这两个命令当成可伸缩定界符；此项特意保留待审并验证原对象及预览，没有用普通方括号近似替代。以上不是 Word 或 MathType 全模板的兼容声明，也不是包签收；历史未知公式仍保留并明确提示人工核对。
