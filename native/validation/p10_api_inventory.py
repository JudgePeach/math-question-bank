"""Offline API route audit. No application startup, database, config or network."""
import argparse
import ast
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
P0 = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
REPORT = ROOT / "native/validation/p10_api_inventory.md"
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
SOURCES = {
    "main.py": "", "mathbank/agent_api.py": "/api/agent", "mathbank/paper_api.py": "",
    "mathbank/question_delete_api.py": "", "mathbank/settings_api.py": "",
    "mathbank/document_project_api.py": "",
}
FRAMEWORK = {(m, p) for m in ("GET", "HEAD")
             for p in ("/docs", "/docs/oauth2-redirect", "/openapi.json", "/redoc")}
CORE = {
    "GET /api/settings", "POST /api/settings/save", "GET /api/categories",
    "GET /api/config/curriculum-presets/{version}", "GET /api/config/metadata",
    "POST /api/config/metadata", "GET /api/config/sub-knowledge", "GET /api/knowledge-points",
    "POST /api/knowledge-points", "GET /api/sources", "GET /api/stats",
    "GET /api/paper/reference-exams", "GET /api/paper/questions", "POST /api/paper/save",
    "GET /api/papers", "GET /api/papers/{paper_id}", "DELETE /api/papers/{paper_id}",
    "GET /api/questions", "POST /api/questions", "POST /api/questions/check-duplicates",
    "GET /api/questions/association-candidates", "GET /api/questions/{question_id}",
    "PUT /api/questions/{question_id}", "DELETE /api/questions/{question_id}",
    "GET /api/questions/{question_id}/associated", "DELETE /api/questions/{question_id}/associated",
    "POST /api/questions/{question_id}/associate", "GET /api/questions/{question_id}/delete-impact",
    "POST /api/questions/{question_id}/figure_align", "POST /api/questions/{question_id}/figure_layout",
    "POST /api/format/fractions",
}
AI = {
    "/api/ai/solve": "multipart stream；须测试真正 HTTP SSE、停断和未知不重发，IPC 轮询非同协议",
    "/api/ai/classify": "知识点目录、细分证据和默认思考，需要验证人工修正与模型输出边界",
    "/api/ai/draw_tikz": "图形支持收窄；未知计划保源并拒绝，不可假作同等图形",
    "/api/ai/draw_tikz_from_image": "严格本地引用图片；核对 multipart、输出模式和形状限制",
    "/api/ai/parse-paper": "须验原文与分题；文字分题非 PDF/Word 持久任务",
    "/api/correct_tikz": "安全编译视觉对照或 reference_only，非校正后的源码已渲染",
    "/api/ocr": "仅已核验的裁图自动插入；无旧自动重画/全版式等价",
    "/api/paper/ai-select": "不能把本地抽题当模型成功；校核候选、结论、解释与回执",
}
URL = re.compile(r"""['"\x60](/(?:api/|healthz)[^'"\x60\s]*)""")


def read(path):
    return path.read_text(encoding="utf-8-sig")


def source_routes(root):
    rows = {}
    for file, prefix in SOURCES.items():
        for node in ast.walk(ast.parse(read(root / file), filename=file)):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            host, method = node.func.value, node.func.attr.upper()
            if (not isinstance(host, ast.Name)
                    or host.id not in {"app", "router", "_LIBRARY_TRANSFER_UPLOAD_ROUTER"}
                    or method not in METHODS or not node.args
                    or not isinstance(node.args[0], ast.Constant)
                    or not isinstance(node.args[0].value, str)):
                continue
            pair = method, prefix + node.args[0].value
            if pair in rows:
                raise ValueError(f"duplicate registration: {pair}")
            rows[pair] = file, node.lineno
    return rows


def frontend(paths):
    patterns = {p: re.compile("".join("[^/]+" if part.startswith("{") else re.escape(part)
                                     for part in re.split(r"(\{[^}]+\})", p))) for p in paths}
    rows = defaultdict(list)
    for file in sorted((ROOT / "static/js").glob("*.js")):
        if file.name.endswith(".min.js"):
            continue
        for n, line in enumerate(read(file).splitlines(), 1):
            for url in URL.findall(line):
                url = url.split("?")[0]
                for path, pattern in patterns.items():
                    if pattern.fullmatch(url) and (file.name, n) not in rows[path]:
                        rows[path].append((file.name, n))
    return rows


def assess(method, path):
    """Manual classification pinned to f1f9a7f, not runtime or a coverage claim."""
    if (method, path) in FRAMEWORK:
        return "框架", "FastAPI 自动文档/重定向，不等于 P10 核心。"
    if f"{method} {path}" in CORE:
        details = {
            "/api/questions/{question_id}": "核对题号/ID、revision、写后派生/删除回执及错误响应。",
            "/api/settings": "校对 JSON 字段和密钥掩码；避免凭据入响应。",
            "/api/settings/save": "旧 IPC 保存时刷新 sidecar；需验证原生后续请求使用新配置。",
            "/api/questions": "搜索分页、题目事务与派生已有；表单/JSON 与成功/错误状态待对照。",
            "/api/config/metadata": "校验版本冲突、教材切换不丢关系。",
            "/api/paper/save": "验证版本、模板、顺序和题目关联实际保存回读。",
            "/api/format/fractions": "校验 Form text、空串、长度及换行。",
        }
        return "同址", "library.rs::handles/request；" + details.get(path, "P5 IPC；HTTP 方法、状态、错误和数据形状待对照。")
    if path.startswith("/api/library-transfer/"):
        return "同址", ("transfer/tasks.rs：ZIP Content-Disposition 和摘要；IPC 另存非 HTTP 下载。"
                        if path.endswith("/download") else
                        "transfer/tasks.rs：校对确认、204/冲突、重复 SHA-256、同步/异步、上限及未知不重放。")
    if path in ("/api/upload", "/api/upload/batch"):
        return "同址", "transport.rs multipart file/files、413/400、归一化与保留区恢复。"
    if path in ("/api/upload/tex-source", "/api/upload/markdown-source"):
        return "同址", "p8.rs：对照源文件编码、上传 JSON、原文保真、损坏包与无模型发送。"
    if path.startswith("/api/agent/"):
        return "仅库", "search::reader/details/catalog + CLI；缺 HTTP 默认、错误 422/400/404/503、强制隐去本地路径。"
    if path in AI:
        return "别名", "transport.rs 的 /api/native-engine/...；" + AI[path] + "。"
    if path.startswith("/api/paper/export/"):
        return "别名", "p9.rs；PDF/Word/TEX ZIP/整包的 MIME、附件名、预检头、公式/版式与可选组件错误须验。"
    if path in ("/", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico", "/favicon.svg"):
        return "无", "main.py；desktop build.rs 静态壳不等于 HTTP 的启动配置、缓存和图标。"
    if path in ("/healthz", "/api/heartbeat", "/api/shutdown"):
        return "无", "Listener 仅地址解析。保留就绪形状、轮询/心跳与安全关闭；不能照搬 IPC 退出。"
    if path.startswith("/api/version"):
        return "无", "保持版本和更新错误形状；只离线 mock，禁真实发布/下载。"
    if path == "/api/storage/status":
        return "部分", "assets::tiered 已有维护能力，无 legacy 状态聚合；查询须只读脱敏，不自动迁出/回填。"
    if path.startswith("/api/runtime/pandoc"):
        return "部分", "paper::word 可用可选 Pandoc，无安装/轮询旧任务；明确组件缺失，不暗连。"
    if path.startswith("/api/document-projects"):
        return "部分", "document 解析/预览与 lease 并非持久项目 API；ID、修订冲突、复开/分叉、来源和安全删除待验。"
    if path.startswith("/api/tasks/") or path in {
            "/api/upload/docx-task", "/api/upload/pdf-task", "/api/ai/manual-crop-pdf", "/api/ai/clear-temp-crops"}:
        return "部分", "p8 新协议不兼容旧 task_id/by-request/source/cancel/retain/resume 与坐标裁图；不得重发未知任务。"
    if path == "/api/render_tikz":
        return "部分", "paper::tikz_preview 仅安全静态子集；旧 multipart、实际 PNG URL 与完整编译诊断待补。"
    raise ValueError(f"unclassified {(method, path)}")


def baseline(name):
    if not re.fullmatch(r"p0-[A-Za-z0-9_-]+", name):
        raise ValueError("Use the exact p0-* run name, not a path")
    root = ROOT / ".system_generated/native-validation"
    run = root / name
    if run.resolve().parent != root.resolve() or run.is_symlink():
        raise ValueError("P0 directory must stay in the validation root")
    if json.loads(read(run / "source.json"))["revision"] != P0:
        raise ValueError("frozen Python revision does not match")
    rows = [tuple(row.split(" ", 1)) for row in json.loads(read(run / "routes.json"))]
    if len(rows) != len(set(rows)) or any(len(row) != 2 or row[0] not in METHODS for row in rows):
        raise ValueError("invalid frozen route list")
    return set(rows), json.loads(read(run / "openapi.json"))


def wire_shape(spec, method, path):
    operation = spec["paths"].get(path, {}).get(method.lower())
    if not operation:
        return "未声明"
    formats = {
        "application/json": "JSON",
        "application/x-www-form-urlencoded": "Form",
        "multipart/form-data": "Multipart",
    }
    incoming = []
    for mime, content in operation.get("requestBody", {}).get("content", {}).items():
        name = formats.get(mime, mime)
        schema = content.get("schema", {})
        ref = schema.get("$ref", "")
        if ref.startswith("#/components/schemas/"):
            schema = spec["components"]["schemas"][ref.rsplit("/", 1)[1]]
        properties = list(schema.get("properties", {}))
        if properties:
            required = set(schema.get("required", []))
            fields = [key + ("*" if key in required else "") for key in properties[:4]]
            if len(properties) > 4:
                fields.append(f"+{len(properties)-4}")
            name += " " + "、".join(fields)
        incoming.append(name)
    parameters = [f"{p['name']}{'*' if p.get('required') else ''}" for p in operation.get("parameters", [])]
    if parameters:
        incoming.append("params " + "、".join(parameters[:4] + ([f"+{len(parameters)-4}"] if len(parameters)>4 else [])))
    statuses = "、".join(operation.get("responses", {}))
    return ("；".join(incoming) + " → " if incoming else "") + statuses


def generate(run, rows, sources, front, spec):
    counts = Counter(assess(*pair)[0] for pair in rows)
    text = [
        "# P10 API 逐方法对照", "",
        f"审计截点：Windows 隔离工作树 f1f9a7f。冻结 P0 {run}/routes.json，Python {P0}。",
        "",
        "**截点没有 Axum HTTP。** native/crates/api/src/lib.rs 的 Listener::resolve 只解析地址。"
        "Library::dispatch 是 Rust IPC 分派；native/client/src/bridge.rs::start/send 仍启动并检查 sidecar.py，"
        "缺口由 Python ASGI 提供；网页原 HTTP 仍由 FastAPI 服务。以下“同址”不是 HTTP 验收。",
        "",
        f"P0 共 {len(rows)} 个方法与路径；" + "、".join(f"{k} {v}" for k,v in sorted(counts.items())) + "。",
        "",
        "* **同址**：Rust 相同路径及方法；请求/响应、错误码、并发与副作用待验。",
        "* **别名**：仅原生实验 URL。**部分／仅库**：可复用，不是旧 HTTP 契约。**无**：没有原生对应。",
        "* 前端列提供实际 JS 字面量引用，每路最多 3 条；不等于实测。相同路径不同方法需核对请求选项。"
        "无字面引用不等于未使用：工程与任务后缀常由 [document-import-session.js](../../static/js/document-import-session.js)、"
        "[document-import-queue.js](../../static/js/document-import-queue.js)、[import.js](../../static/js/import.js) "
        "动态拼接；Agent 是外部客户端契约。",
        "* OpenAPI 列为冻结静态声明（* 为必填）；SSE/二进制等实际返回不一定被自动文档描述，差异以处理器和客户端回放为准。",
        "",
        "| P0 方法与路径 | Legacy 声明 | P0 OpenAPI 输入/状态 | 前端 JS 例证 | Rust | 差异／测试风险 |",
        "|---|---|---|---|---|---|",
    ]

    def link(file, n, prefix=""):
        return f"[{file}:{n}](../../{prefix}{file}#L{n})"

    for method, path in sorted(rows, key=lambda row: (row[1],row[0])):
        state, note = assess(method, path)
        legacy = link(*sources[method,path]) if (method,path) in sources else "FastAPI 自动注册"
        refs = "、".join(link(f,n,"static/js/") for f,n in front[path][:3]) or "—"
        text.append(f"| \x60{method} {path}\x60 | {legacy} | {wire_shape(spec,method,path)} | {refs} | {state} | {note} |")
    text += [
        "", "## 原桥与原生 HTTP 的传输差异", "",
        "| 项目 | P0 FastAPI / f1f9a7f sidecar | P10 适配验收要求 |",
        "|---|---|---|",
        "| 请求身份 | 网页由 Host/Origin/本地 token 管理；旧 sidecar 注入 loopback ASGI 请求头 | IPC 不应代替 HTTP 安全检查；跨来源写入拒绝，健康探针不泄露绝对路径。 |",
        "| 持久化 | 旧网页写 Python；P5 Rust 写入时 Python 仅只读 | 原生 HTTP 与 IPC 复用同一写入权限与 RuntimeLock；禁止混开第二写入方。 |",
        "| 传输与导出 | 旧网页直接 HTTP；sidecar 二进制 Base64、限制单帧、转发有限响应头 | 区分 JSON、SSE、ZIP/Word/PDF、图片 GET/HEAD；保留分片顺序、Content-Disposition、预检与授权。 |",
        "| 异常与重开 | Python 路由校验返回实际 4xx，后台可按原任务 ID 查询 | 未实现应明确 501，而不是成功或外部回退；曾发送但未知不得重开后重放。 |",
        "| 运行依赖 | Bridge::start 总是生成侧车进程，Bridge::send 先检查其存活 | 独立桌面和 Axum 不能附带 Python 子进程；收集无 Python/pip/Node 的实测证据。 |",
        "", "## 不在冻结清单的边界与优先级", "",
        "1. /static 是 mount，不在 P0 方法表。原生 HTTP 仍需 GET/HEAD、正确 MIME、标准资源、"
        "受保护的 /static/uploads/... 与安全恢复。Origin/Host/安全头、缓存、关闭和运行锁属于 HTTP 适配，"
        "当前 IPC 健康与 Python 仍耦合；不能仅删子进程就视作独立。",
        "2. /api/desktop/*、/api/native/pdf*、/api/import/{source-draft,word-source,word-draft}、"
        "/api/paper/local-select 与 /api/native-engine/* 是新增，不能冒充 P0 同形接口。优先补只读 Agent、"
        "导入/工程的持久任务、SSE、未知不重发及真实出件证据。",
        "3. 不得接触正式库、凭据或真实付费模型；Windows HTTP 与桌面入口实际操作、自足打包和无 Python/pip/Node "
        "依赖、macOS 实机，均另行验收。",
        "",
        "复核：\x60python -B -m native.validation.p10_api_inventory " + run + " --check\x60"
        " 对比冻结清单、Python AST 及逐方法表，不启动应用。--write 刷新行号；覆盖分类仍固定在 f1f9a7f。",
        "",
    ]
    return "\n".join(text)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows, spec = baseline(args.run)
    sources = source_routes(ROOT)
    if rows != sources.keys() | FRAMEWORK:
        raise ValueError(f"frozen/source mismatch: missing={sorted(rows-FRAMEWORK-sources.keys())}; extra={sorted(sources.keys()-rows)}")
    for path, methods in spec["paths"].items():
        for method in methods.keys():
            if method.upper() in METHODS and (method.upper(), path) not in rows:
                raise ValueError(f"OpenAPI operation absent from frozen list: {method} {path}")
    if args.write:
        result = generate(args.run, rows, sources, frontend({path for _,path in rows}), spec)
        REPORT.write_text(result, encoding="utf-8", newline="\n")
    elif args.check:
        listed = [tuple(pair.split(" ",1)) for pair in re.findall(r"(?m)^\| \x60([A-Z]+ /[^\x60]*)\x60 \|", read(REPORT))]
        if len(listed) != len(set(listed)) or set(listed) != rows:
            raise ValueError("Frozen method/path must occur exactly once in the report")
    print(f"P0/legacy: {len(rows)} methods matched; native review: {dict(sorted(Counter(assess(*pair)[0] for pair in rows).items()))}")


if __name__ == "__main__":
    main()
