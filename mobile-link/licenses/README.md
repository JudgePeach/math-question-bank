# MathBank Link 许可材料来源

安卓进入「关于」可在安装包内阅读。手机网页只发送题库主项目、KaTeX 和数学字体文本。每个电脑平台的通信组件另附 `THIRD-PARTY-NOTICES.txt`。构建和验证命令见[上级说明](../README.md)。

| 材料 | 对应版本和依据 |
| --- | --- |
| `kotlin/` | [Kotlin 2.2.21 许可目录](https://github.com/JetBrains/kotlin/tree/v2.2.21/license)及[标准库源码](https://repo.maven.apache.org/maven2/org/jetbrains/kotlin/kotlin-stdlib/2.2.21/kotlin-stdlib-2.2.21-sources.jar)。保留 LICENSE、NOTICE、Boost 和 ThreeTenBP 许可。GWT、Guava 的许可正文与该版本的 Apache 2.0 原文一致。 |
| `zxing/` | [ZXing 3.5.4](https://github.com/zxing/zxing/tree/zxing-3.5.4) 的 LICENSE、NOTICE 和 [Core 源码](https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.4/core-3.5.4-sources.jar)。两个 COPYRIGHT.txt 分别汇集对应标准库和 Core 源文件的版权行，未把其他模块作为 APK 依赖。 |
| KaTeX | [0.16.8 发布文件](https://registry.npmjs.org/katex/-/katex-0.16.8.tgz)及[源码](https://github.com/KaTeX/KaTeX/tree/v0.16.8)。`static/lib/katex/OFL.txt` 汇集内嵌字体名称表的版权和保留字体名，附 OFL 1.1。手机端分发 20 个 WOFF2 文件。 |
| STIX Two Math | [STIX Fonts](https://github.com/stipub/stixfonts) 2.12 b168。使用[构建脚本](../../scripts/build_math_fonts.py)生成四个 WOFF2 子集，与桌面共用样式表，保留上游 OFL 1.1 和 FONTLOG。 |
| Android NDK | r28c，修订号 28.2.13676358。取自本机 SDK 的 NDK NOTICE 和 NOTICE.toolchain 中的 compiler-rt 段，涵盖的开发工具多于应用实际分发的运行代码。 |
| Go 与模块 | 读取最终程序的构建信息、Go SDK 和原模块目录。保留根目录的 LICENSE、COPYING、AUTHORS、PATENTS、NOTICE 等，另含使用到的嵌套声明。跨网模块见 [Tailscale v1.106.7](https://github.com/tailscale/tailscale/tree/v1.106.7)，托管服务适用[独立条款](https://tailscale.com/terms)。 |

## 清单字段

- `inputs.json` 记录已核对的原始 KaTeX、字体和安卓许可输入的 SHA-256。JAR 的受核对摘要在 [license_bundle.py](../scripts/license_bundle.py) 的 `JARS` 中。
- `go-credits.json` 对每个模块保存确切版本、从上游源文件汇集的版权行和各声明的原始字节摘要。某些项目的完整版权已在 LICENSE 内。允许空的额外署名列表，许可原文始终必需。
- 更新版本时按平台用 `go version -m -json 文件名` 核对模块，用与生产程序一致的构建标记和目标运行 `go list -deps`，检查所用源码、汇编、生成的桥接和子目录中单独适用的条款。工具链和模块先运行 `go mod verify`，复核后再更新署名和摘要。WebView 的 Android 桥接会引入 golang.org/x/mobile，单独列举 Go 业务包无法覆盖它。
- 声明随构建和安装包交付。若适用许可还要求提供对应源码，发布方需另备匹配版本的源码、构建说明和实际可用的获取路径。不能用开发分支首页代替这些材料。
