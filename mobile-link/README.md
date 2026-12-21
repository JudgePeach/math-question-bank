# MathBank Link

macOS 和 Windows x64 在 **系统设置 → 手机连接** 启停。界面和通信组件随 MathBank 4.0.0 桌面版集成，手机端沿用安卓 MathBank Link 或 iPhone 的官方 Tailscale 和 Safari。旧版 Mac 助手请先按 ⌘Q 退出，保留原用户、原路径和手机数据。详见[首次连接与日常使用](首次连接与日常使用.md)、[试用说明](试用说明.md)和[连接方式评估](连接方案评估.md)。

## 运行边界

- **Link 0.2.6 关于与许可**　[关于页](web/phone/about.js)在未配对时也可打开。安卓从 APK 的固定资源按需读取许可，页面可离线搜索并逐层返回。手机网页通过同源 `/licenses.json` 读取网页组件清单，不发送配对凭据。电脑端 Go 组件旁的 `THIRD-PARTY-NOTICES.txt` 另列本机实际依赖。

- **Link 0.2.5 的折叠屏工作区**　[大屏布局](web/phone/fold.js)重用题库列表、单题详情、数学渲染与录题预览。可用宽度至少 600 个 CSS 像素、高度至少 470 个 CSS 像素且适合双栏时自动展开，过扁的横屏保持单栏。切换布局不另建 WebView，不重复写入。双题对比的固定题和草稿纸的笔迹只在当前授权期间保留。笔迹按题目和修订号区分，不发到电脑。断开、换授权、应用退出时会清除。
- **横放半折**　安卓 [FoldPosture.kt](android/src/FoldPosture.kt) 在系统提供铰链角度时监听前台姿态，只向界面转交横放半折状态。按书本式设备的自然朝向判断，横转后角度在 45° 至 140° 间并稳定片刻时进入，越出 30° 至 155° 时退出。普通双栏浏览会切到上题下草稿，其他已选工具保留。未提供信号、旋转被锁定或应用窗口方向与折痕不符时可手动用「上下分栏」和「左右分栏」。无新增系统权限。

- **安卓 0.2.4 的顶部栏**　安卓容器统一处理状态栏、挖孔、导航栏和键盘。已处理的边距归零后继续分发给 WebView，内置页面从可用区域顶边开始吸附。独立浏览器继续使用 CSS 安全区。参见 [Chromium 的 WebView 窗口边距说明](https://chromium.googlesource.com/chromium/src/+/main/android_webview/docs/insets.md)。回归时在长题详情页滚动，确认返回与翻题栏上方没有题文，切换横屏或收起输入法后仍可正常操作。

- **Link 0.2.3 的题卡与搜索**　列表预览取最多四个排版行。题卡可独立展开、收起和显示答案。详情默认打开答案，单题工具和翻题各有一行。手机通过 `config.keyword_rules` 判断电脑是否支持多条件。每次查询最多 8 条，每条 64 字。沿用电脑端题干、解析、教师评析、来源、标签、全部文本的包含与排除规则，在计数和分页前过滤。列表内容、页码和展开状态只保存在当前页面。
- **重连与后台**　已验证的内置 Tailscale 节点可以与 Android WebView 同时准备。在私网名称、已登记节点和用户一致时，最多发一次 Tailscale 路径探测，不携带应用数据。配对和权限始终向电脑核验。「后台保持连接」默认关闭，只对当前配对生效。用户开启后由 [ConnectionService](android/src/ConnectionService.kt) 保留同一进程，显示可关闭的通知。它不建第二条连接、不写入题库、不唤醒设备。划掉任务或断开时结束保持，系统仍可能回收应用。主动断开时将决定保存在安卓端，即使紧接着关掉进程也不应自动重连。

- **Link 0.2.2 的读取优化**　已配对的手机可在首次状态响应中取得教材配置和首屏。每页最多 12 题，同一读快照返回常规题文与编辑修订号，逐题 64 KiB、整页 256 KiB 的详情预算用尽后回退到摘要。旧版按原有接口工作。两种传输均支持 HTTP/2 和 gzip，测速仍实际往返一次。配对、身份核验、写入与回执不走读取缓存。
- 手机按当前配对和权限在内存里短暂保留查题结果。每条最多复用 15 秒，共保留至多 64 项，序列化内容预算约 6 MiB。切后台、断网、权限变化或手动刷新时清空读取缓存。每页最多预取一张可见配图，编码后超过 192 KiB 的配图在用户查看时传输，接近页底时预读下一页。完成输入后停顿 320 毫秒可向自己的电脑预查关键词，浏览器报告省流量模式或 2G 网络时跳过预读。已保存的选题篮、编辑草稿和回执继续按原规则管理。

- [本机设置](../mathbank/mobile_settings_api.py)核对同源、回环、令牌及实例号。用户开启后，[题库](../mathbank/mobile_runtime.py)启动[内置组件](cmd/desk/component.go)。组件通过[继承管道](internal/probe/bridge.go)接收固定管理指令、转交手机请求。内置模式不开管理端口，不传桌面令牌。父进程退出后关闭网络监听。勾选自动开启仅对该用户和这份项目生效。
- 已配对设备、授权、上次连接方式及节点身份继续保存在 Mac 当前用户的应用支持目录。Windows 使用当前用户的 LocalAppData。两端各自加锁，旧版助手占用时不启动第二份。题库路径摘要沿用旧算法，目录变化不会隐式继承正式库权限。不要把身份目录或回执随安装文件分发。
- 首次选择连接方式。[局域网](internal/lan/lan.go)只绑定用户选择的 IPv4 网卡，限制同网段，使用 TLS 1.3。二维码包含服务端公开证书、地址和一次性邀请，不含私钥。扫码后还要核对手机身份和六位数字。地址变化时重新扫码，原设备身份匹配则保留授权。局域网模式不启动 Tailscale。
- 跨网通过 [tsnet](https://tailscale.com/docs/features/tsnet) 的 HTTPS 443 监听和 [WhoIs](https://tailscale.com/docs/reference/tsnet-server-api) 核对对端，支持安卓内嵌、安卓官方客户端或 iPhone 官方客户端加 Safari。只传输固定的业务请求。内嵌模式记住对端稳定节点 ID 和所属用户，身份异常暂停连接。样题和题库渲染均不执行来自服务器的网页脚本。安卓只加载安装包内的本地界面和数学字体。
- 在每台设备上分别选择演示、查题、组卷、编辑或识图。新旧设备均不自动提升权限。Go 助手通过 [受限本机通道](internal/probe/library.go) 连接同一项目的 [Python 端](../mathbank/mobile_link.py)，不获取桌面令牌，不提供本机网络代理或任意文件访问。只允许 [指定操作](../mathbank/mobile_library.py)。旧版 Mac 助手仍可通过同一项目的私有 Unix 套接字和随机凭据访问。
- 每个写入、识图或导出请求绑定配对、请求编号和内容摘要。先记录已受理再执行，断开后查询原回执。重启时未确认的写入保留未知状态。导出文件仅存内存，20 分钟或超过容量后需重新生成。编辑冲突不自动覆盖，上传只接受当前配对已登记的图片。演示图片回传只存最近 32 条摘要，录题时添加的图片另由题库管理。

## 参考实现

参考了 dsh-go 的[连接异常分类](https://github.com/ccch1mneyyy/dsh-Go/blob/main/packages/dsh_remote/lib/src/state.dart)、[主机身份确认](https://github.com/ccch1mneyyy/dsh-Go/blob/main/packages/dsh_remote/lib/src/account/remote_account.dart)、[有限的在途请求](https://github.com/ccch1mneyyy/dsh-Go/blob/main/packages/dsh_remote/lib/src/channel/rpc_client.dart)和[设备配对流程](https://github.com/ccch1mneyyy/dsh-Go/blob/main/docs/design/desktop.md)。本项目独立实现状态机、配对与回执。没有捆绑 dsh-go 的源代码或连接它的远程服务。仅将临时网络故障交给退避重连。证书、对端身份与协议不匹配时暂停。未知上传结果按原编号查询，禁止自动重放。

## 构建内置通信组件

源码开发时需准备 Go 1.27.5。已有 Mac 试用工具链时可直接复用用户缓存。新安装可将 Go 放入 PATH。在题库根目录执行以下命令，默认只构建本机。Apple 芯片 Mac 可用第二条同时构建 Mac 两种架构和 Windows x64。Windows 源码构建只需第一条。

```bash
python3 -m scripts.build_mobile_link
python3 -m scripts.build_mobile_link all
```

组件输出到被忽略的 `mobile-link/build/runtime/`。内置版使用 `mb_component` 构建标记，运行时只启动匹配平台、已验证的程序。便携包构建会从源码重新生成所需架构到 `mathbank/resources/mobile-link/`。最终用户无需安装 Go、Xcode 或独立电脑助手。组件含依赖许可和摘要清单，Mac 采用本地签名，未经 Apple 公证。安卓 App、旧 Mac App、测试工具和用户数据不进入便携包。

### 电脑端验收

在隔离源码副本运行 `tests/test_mobile_settings.py`、`tests/test_mobile_link.py`、`tests/test_mobile_link_speed.py`、接口归属与发布守卫。以下联测脚本另需测试环境的 Pillow、cryptography、zxing-cpp。浏览器专项需 Playwright 与 Chrome，另可设 `MATHBANK_TEST_ENGINE=webkit` 或 `MATHBANK_TEST_CHANNEL=msedge`。若测试解释器与题库解释器不同，用 `MATHBANK_TEST_PYTHON` 指定题库解释器。脚本创建空账户目录与临时题库，结束时向所属实例发正常关闭请求。

常规验收使用 Go 工具链在临时目录编译专用回环组件。构建标记 `mb_component,mb_loopback` 只提供 `127.0.0.1`，保留真实 TLS、扫码与授权流程，测试结束后清理。回环构建失败时停止，不能自动改用实体网卡。正常组件构建会拒绝测试网卡标识，内容与权限相同的文件不会被重复替换。Mac 防火墙规则与程序签名有关，更新本地签名程序可能需要重新确认。见[使用说明](首次连接与日常使用.md#mac-防火墙提示)。

- `python3 mobile-link/scripts/check_desktop.py` 用测试证书和二维码走通 TLS、配对、含图录题、暂存、重启、权限降级和撤销。
- `python3 mobile-link/scripts/check_settings.py` 用真实浏览器从显示画面识别二维码。验证切页、设置草稿、六种宽度、深色、放大、授权及关闭。
- `python3 mobile-link/scripts/check_migration.py` 仅限 Mac，要求在原试用构建路径中有之前的助手。复制旧程序到临时项目，通过旧管理接口给两台合成设备授权，核对锁、接管、原记录摘要和跨项目权限。

需要验证真实网卡时，先构建当前平台的正常组件，再为 `check_desktop.py` 或 `check_settings.py` 指定 `--lan-ip 本机网卡的IPv4地址`。脚本只使用指定地址，可能触发操作系统防火墙询问。请在可信网络测试，保持系统安全设置不变。回环结果与实体网卡、手机实测结果分开记录。

## 单独构建安卓端和历史 Mac 助手

需要 macOS Apple Silicon、Xcode Command Line Tools、Python 3.10 以上和 JDK 17。Android 需要 SDK Platform 35、Build Tools 35.0.0 和 NDK 28.2.13676358。可通过已安装的 SDK Manager 准备 Android 依赖。设置 `ANDROID_HOME`、`ANDROID_NDK_HOME`、`JAVA_HOME` 指向本机工具即可。本机默认复用 `~/.cache/mathbank-link/` 下的独立工具，Go 1.27.5、Kotlin 2.2.21、D8 8.13.17 和 ZXing 3.5.4 的下载与校验见 [toolchain.py](scripts/toolchain.py)。

在 `mobile-link/` 目录执行以下命令。安卓安装包单独核对版本、签名及资源，不需要附带旧版 Mac 助手。

```bash
python3 scripts/toolchain.py
python3 scripts/license_bundle.py web web/phone/licenses.json
scripts/android.sh
python3 scripts/check_artifacts.py --phone-only --stage
```

生成器按成品本机库或电脑程序读取 Go 模块，核对版本、摘要、版权和嵌套声明。安卓另核对 Kotlin、ZXing、NDK 以及打包后的 DEX 包名。详见[来源与复核说明](licenses/README.md)。脚本将 APK 和 `Android-THIRD-PARTY-NOTICES.txt` 放到 `build/试用/`。在构建时保留许可原文，分发前另核对对应源码、构建步骤与托管服务使用条件。

如需回归旧版独立 Mac 助手，另执行 `scripts/mac.sh`，然后执行 `python3 scripts/check_artifacts.py` 检查两端。集成桌面版使用上面的内置通信组件构建流程。

新版 Android 沿用本机已有原型签名。签名资料位于当前用户的应用支持目录，不进入源码或交付包。Mac 应用使用本地 ad hoc 签名。两者都只供本地验证。构建脚本不调用 MathBank 发布流程，不创建后台服务，不修改系统代理配置。

## 行为测试

```bash
export MC="$HOME/.cache/mathbank-link"
export PATH="$MC/go/bin:$MC/bin:$PATH"
export GOCACHE="$MC/go-cache" GOPATH="$MC/gopath"
export TAGS=ts_omit_logtail,ts_omit_portmapper,linklab
go vet -tags "$TAGS" ./...
go test -race -count=1 -timeout=90s -tags "$TAGS" ./...
```

[隔离联测](mobile/lab_test.go)使用官方测试控制服务、临时 DERP、临时证书和独立节点，手机与助手的真实 HTTPS 请求经过 tsnet。默认运行后自行关闭。测试会生成临时状态，测试数据不进入用户的私网。`linklab` 构建选项只用于测试。

### 交互联测

在上述环境下执行以下命令，并保持第一个终端打开。

```bash
mkdir -p build/lab
MATHBANK_LINK_LAB="$PWD/build/lab" go test -v -count=1 -timeout=155m -tags "$TAGS" ./mobile
```

出现 `live test overlay ready` 后，在第二个终端进入同一目录。浏览器专项需要 Playwright、WebKit 和 Chrome。测试代理只允许到隔离节点的单一 HTTPS 连接。浏览器仅在此临时环境信任测试证书。

```bash
python3 scripts/check_web.py
python3 scripts/check_recovery.py
python3 scripts/check_admin.py
```

安卓测试在通过 ADB 连接的专用 ARM64 模拟器上运行。先运行 `scripts/android.sh lab`，从临时 `build/lab/runtime.json` 读取 `port` 和 `derp` 两个端口。仅对该模拟器将它们分别用 `adb -s 模拟器序号 reverse tcp:端口 tcp:端口` 转到本机。安装 `build/lab/MathBank-Lab.apk`，点击应用内连接，使用该文件的 `host` 字段。`python3 scripts/lab.py open` 开启测试配对窗口，核对模拟器上的数字后执行 `python3 scripts/check_admin.py approve 六位数字`。测试完成后移除对应的两条反向端口规则，运行 `python3 scripts/lab.py stop` 结束临时服务。不要分发测试 APK 和运行参数。

原生窗口专项可用 `scripts/mac.sh smoke` 构建，设置 `MB_SMOKE_HOME` 为独立临时目录后运行生成的检查版程序。它只检查是否拿到登录入口和能否正确处理跳转，不会执行实际登录。另设 `MB_SMOKE_STOP=page` 可检查管理页的退出路径。

## 已验证及待验证

- 0.2.6 在隔离副本构建安卓成品后运行 `python3 scripts/check_about.py`，在 Chrome 和 WebKit 中逐项比对实际清单、搜索结果、全文和返回。安卓桥接在浏览器测试中模拟。另在 Android 17 模拟器关闭 Wi-Fi 和移动数据后从 0.2.5 覆盖安装，核对未配对的版本、Tailscale 全文、ZXing 搜索与系统返回。传输联测的 `check_web.py` 在 WebKit 中先查阅网页许可再配对。

- 在隔离源码副本运行 `scripts/math.sh`、`python3 scripts/check_fold.py` 和 `python3 scripts/check_browse.py`。专项用合成题及模拟的安卓消息验证独立滚动、双题检索、撤销重做、笔迹归属、输入法与降权清理。实际 APK 在 Android 17 模拟器上从 0.2.4 覆盖安装，分别模拟 2156 × 2344 内屏、1060 × 2376 外屏及横放铰链角度，核对原配对、进程、连续输入和显示。模拟器窗口大小由测试显式切换，不能据此确认荣耀 MagicOS 的铰链事件、开合策略或手写笔硬件行为。

- 在隔离副本先执行 `scripts/math.sh`，再运行 `python3 scripts/check_browse.py`。用 Chrome、WebKit 和合成题检查分式和行间公式位于第四或第五行时的排版高度、独立展开、默认答案、异步收起与重试、字段增删、缓存隔离和降权。大库联测用 `check_speed.py` 按合成数据的生成规则独立核对总数和两页题号。`benchmark_phone.py` 分别报告展开、显示答案和收起耗时。
- 集成版在 Windows 11 ARM 虚拟机运行 x64 组件和内嵌 Python 3.10，通过 Edge 扫码与本机网卡 TLS 联测。Apple 芯片 Mac 通过旧版授权兼容和实际组件启停，Chrome 和 WebKit 的完整流程用仅监听回环地址的联测组件。Intel 程序在 Rosetta 下验证启停。Mac 真实网卡联测遇到防火墙确认，未改系统策略。独立的隔离节点用 Go 的真实 tsnet 传输测试。以上不代表不同路由器实机、Intel 硬件、实际私网账号或下载版的系统安全验证。


- [本机裁切](web/phone/crop.js)在编码前按原始像素取景，上传前可以旋转、重新裁切和恢复原图。隔离环境运行 `python3 scripts/check_crop.py`，用 WebKit 和 Chromium 比较最终预览与插图请求的实际字节，识图响应由测试代码模拟。安卓模拟器另用测试相机拍照，确认本机完成裁切前后均不上传，插图后由测试题库读回裁图尺寸。

- Link 0.2.2 的大库测试先在空白的 `/tmp/mbl.XXXXXXXX` 源码副本运行 `scripts/seed_benchmark.py` 生成 134,967 道合成题。使用独立目录和模拟器身份，启动该副本的题库服务，再按上文开启传输联测并指定 `MATHBANK_LINK_FIXTURE`。用 `python3 scripts/benchmark_phone.py --name run1 --delay 120 --runs 9` 测额外加入 120 毫秒往返等待时的手机页面。报告将题文或图片准备时间、两次帧回调时间及请求数分开记录。用 `python3 scripts/check_speed.py` 检查重复读取、失效、输入法、预加载与降权。该合成大库和下方编辑导航测试的少量种子库分别准备。

- Link 0.2.1 增加系统返回、边缘侧滑和页面返回的统一处理。通过 Android 16 手势与三键导航及 Android 11 旧返回路径测试。可在已备好演示题和试卷的隔离联测环境运行 `python3 scripts/check_navigation.py`。它检查 WebKit 返回、翻页、原列表位置、组卷与编辑草稿、配图和嵌套试卷。浏览器历史只存导航标志，切换配对或权限后原页面不再复用。
- 使用实际试用 APK 在 Android 16 模拟器测试从 0.2.0 覆盖安装 0.2.1。关闭配对窗口后，更新仍保留原局域网身份和文字草稿。Android 11 的旧版 WebView 也验证了全屏看图、缩放和收起键盘。
- 真实安卓手机在原通信版已显示跨网通道直连并校验演示题，试用者随后确认能看到「我的题库」和总题数。新版手势、图片回传及识图未在真实手机验证。
- 隔离网络和合成题库测试覆盖 Android 16 模拟器扫码、局域网加密直连、关掉配对窗口后冷启动重连、拍照预览和插图。内置 Tailscale 模式另验证换网、两种传输路径及下载含图和原生公式的 Word、PDF。WebKit 验证手机页面和真实桌面服务间的查题、查重、录入、组卷、暂存、保存、刷新和权限降级。已验证桌面接续手机选题。
- 可在测试时将 `MATHBANK_LINK_FIXTURE` 指向隔离服务的 `/tmp/mbl.*/.system_generated/mobile-link`，运行 `scripts/check_library.py` 需要至少两道合成数学题和首题配图。局域网专项在同一隔离条件下设置 `MATHBANK_LAN_TEST` 为私有测试目录并运行 `go test -run '^TestLocalPhoneLive$' -tags ts_omit_logtail,ts_omit_portmapper -count=1 -timeout 125m ./internal/probe`，只在 Mac 回环地址监听，向安卓模拟器提供主机别名。
- 新版局域网在实际路由器、真实 Android 手机、iPhone Safari、不同运营商以及 Shadowrocket 各模式下仍需实测。未用个人密钥调用付费 OCR。试用版只对接正式库的应用接口，验证数据来自独立临时题库。
