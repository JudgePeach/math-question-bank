# 原生验证索引

当前 `main` 只使用原生应用与开发验证入口。以下命令在仓库根目录运行；不访问正式库、不启旧服务、不调用实际供应商。测试数据、打包暂存、截图和诊断输出留在本机隔离目录，不纳入发布包。

## 当前入口

```text
cargo fmt --manifest-path native/Cargo.toml --all --check
cargo test --locked --manifest-path native/Cargo.toml
cargo build --locked --release --manifest-path native/Cargo.toml -p mathbank-desktop --bin mathbank-desktop -p mathbank-cli --bin mathbank
node native/packaging/candidate.mjs verify "<已构建的独立候选目录>"
```

实际操作和包定位见[使用说明](../../README.md)与[打包](../packaging/README.md)。Windows 本机可运行 `node native/validation/no_python_windows_smoke.mjs "<独立候选目录>"`，并结合 [P11 平台门槛](p11_platform_gate.md) 核对实际 EXE、WebView2、绝对隔离库路径、重开与数据边界。宿主隔离检查不能代替干净客体或 macOS Intel/Apple Silicon 的实机验收；验证结果必须绑定实物摘要。

当前 [P10 范围与剩余缺口](p10_status.md) 和 [P11 平台门槛](p11_platform_gate.md) 会引用旧报告作为证据，不代表报告中每支驱动已经迁移。

## 历史 Python 报告

带历史说明的阶段报告保留当时的实测范围、固定样本和复验线索。它们列出的 `python`、`pytest`、旧启动器和旧打包命令，在当前 `main` 已不提供，**不是暂缺依赖，也不表示那些专项已移植**。需执行时，先另建独立历史工作树：

```text
git worktree add --detach ../mathbank-python-history 9ffe3ee54430db0b7055ddc6a61da27410180cff
```

仅在历史工作树按其中的 README、依赖和专项说明运行。不要复制真实库或将已删除的脚本、依赖、运行时装回当前分支。报告中出现的 P0 Python 对照 `7522ac3aa20f3cfe58eec81697a5934f3568fe8a`、某一候选源码或固定上游 SHA 是试验比较对象，不替代上面的历史工作树入口或当前包的来源验证。旧报告通过不转记为新主线、当前二进制或其他平台的通过。
