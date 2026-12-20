# P10：OCR 原图的本地核对，不是 OCR

> **历史阶段证据。** 本文保留记录时的范围和命令。Python 驱动、旧启动器及相关测试只在[固定历史工作树](README.md#历史-python-报告)复验，不是当前 `main` 可执行的命令，也不表示已迁移。当前入口见[原生验证索引](README.md)。

冻结比较器为 `7522ac3aa20f3cfe58eec81697a5934f3568fe8a` 的 `main.py::ocr_formula`。旧接口用配置后的图文模型识字，返回 `status: success`、`latex`、`confidence`、`provider`、裁边转码后的 `image_path`、图形/版式和核验信息。P7 的明确原生模型入口也不等于离线识别。新入口不制造这些字段的成功结果，不接管旧 `/api/ocr`，也不自动切换到 P7。

Windows 上未找到已安装的 Tesseract。系统的 Windows.Media.Ocr 可枚举中文识别组件，但 [Microsoft 文档要求桌面应用具有包身份](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr)，此裸便携程序没有。没有安装、修改系统设置、添加语言数据、捆绑模型或调用远程服务。后续要支持离线识字，须分别确定可支持的发行方式和图像、正文、公式、图形和多栏的明确界限。

在原生「导入中心 → OCR 原图本地核对（不识字）」选择静态 PNG 或单幅 JPEG。服务器按实际内容完整解码、校验容量并报告修正方向后的尺寸与原图 SHA-256；界面从选择的本机文件显示原图，可人工比对。默认不保存。确认保留时重新核实原文件与刚才查看的一致，逐字节写入试用库私有保留区，而非可直接入题的图目录；原件按校验后的附件回读，重复保留同一原件不会多复制一份。资料不够、动画、可识别的多图 JPEG 或坏文件不伪作识别结果；不裁切、不推断图归属、不重绘、不写题。单图至多 8 MiB/16 MP（也受本库更低规则约束）；保留区至多 64 份或 128 MiB，不为腾出空间而删除原件。

- Rust 验收：`cargo test --locked --offline --manifest-path native/Cargo.toml -p mathbank-api --test p10_ocr_source`。验证实际格式、坏图、动画、摘要审批、无写入预检、重开逐字节读取、原存坏数据不覆盖以及旧地址的诚实拒绝。
- Windows 实际 WebView2：`python -B -m native.validation.p10_ocr_source_ui "<MathBank.exe>"`。真实桌面核对 PNG/JPEG，经同一 Rust 应用取回保留字节并重开只读验证。测试只在最后的系统「另存为」调用位置拦截交付字节，不替换前面的预检、保存或下载接口，不表示已实测系统文件选择器。所有文件和题库都是合成样本。
