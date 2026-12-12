"""Consolidate local measurements. Never publish raw logs or absolute paths."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from .baseline import LAB, REVISION, write_json
from .measure import require


def read(path):
    return json.loads(path.read_text("utf-8"))


def suite(path):
    counts = Counter()
    failures = set()
    for entry in ElementTree.parse(path).iter("testcase"):
        status = next(
            (k for k in ("failure", "error", "skipped") if entry.find(k) is not None), "passed"
        )
        counts[status] += 1
        if status in ("failure", "error"):
            failures.add((entry.get("classname"), entry.get("name")))
    return counts, failures


def table(data):
    rows = ["| 指标 | N | P50 | P95 |", "|---|---:|---:|---:|"]
    for name, record in data.items():
        if not name.startswith("first_api_"):
            rows.append(f"| {name} | {record['n']} | {record['p50']:.3f} | {record['p95']:.3f} |")
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--quiet")
    parser.add_argument("--browser")
    parser.add_argument("--fidelity")
    parser.add_argument("--junit", type=Path, nargs="+")
    args = parser.parse_args()
    for name in (args.run, args.browser, args.quiet, args.fidelity):
        require(not name or re.fullmatch(r"[a-z0-9_-]+", name), "expected run name")
    run = LAB / args.run
    require(read(run / "source.json")["revision"] == REVISION, "wrong revision")
    base = read(run / "contract.json")
    paths = read(run / "openapi.json")["paths"]
    registered = {
        f"{method.upper()} {path}"
        for path, methods in paths.items()
        for method in methods
        if method in {"get", "post", "put", "delete", "patch", "head", "options"}
    }
    routes = sorted(set(base["routes"]) | registered)
    require(len([route for route in routes if route.startswith("GET /api/agent/")]) == 7, "Agent API")
    require("GET /healthz" in routes and "GET /api/version" in routes, "service contract")
    write_json(run / "routes.json", routes)
    coverage = read(run / "coverage.json")
    sizes = sorted(int(p.name) for p in run.iterdir() if p.name.isnumeric())
    report = [
        "# MathBank 3.1.1 · Python 基线",
        "",
        f"提交 `{REVISION}`。Schema {base['schema']}，指纹 v{base['fingerprint']}，"
        f"{len(routes)} 个 HTTP 方法与路径组合（包含框架路由），{len(base['config'])} 个示例配置名。",
        "",
        f"原版测试文件 {len(coverage)} 个。按主要迁移阶段归类，详见 coverage.json。",
        "",
        "、".join(f"{k}: {n}" for k, n in sorted(Counter(coverage.values()).items())),
        "",
    ]
    if args.junit:
        for index, path in enumerate(args.junit):
            counts, failures = suite(path)
            report.append(("首轮" if not index else "专项复测") + f" `{path.name}`：{dict(counts)}。")
            if not index:
                outstanding = failures
            else:
                for item in ElementTree.parse(path).iter("testcase"):
                    if not any(item.find(k) is not None for k in ("failure", "error", "skipped")):
                        outstanding.discard((item.get("classname"), item.get("name")))
        report.extend(
            ["", f"仍未通过的原版用例：{len(outstanding)}。详见原始 JUnit，不将复测计作全量通过。", ""]
        )
        write_json(run / "outstanding.json", sorted(outstanding))
    report += [
        "取最近秩百分位；5 轮时 P95 为最大值。时间单位 ms，rss_mib 为后端进程 MiB。",
        "api 为 FastAPI 进程内请求；sql 仅为取首 20 条的简单查询；orm_save 为提交评析。"
        "查重批次含 53 题；分享包导入含预处理，派生同步含 JSON 和 Markdown。",
        "",
    ]
    if args.quiet:
        repeat = LAB / args.quiet
        for name in [
            "source.json",
            "duplicates.json",
            "contract.json",
            "openapi.json",
            *[f"{size}/api.json" for size in sizes],
        ]:
            require(read(run / name) == read(repeat / name), "baseline drift: " + name)
        report.append("接口、SQL、查重与保存取空闲复测，响应与首轮一致；分享与导出取首轮。")
    for size in sizes:
        metrics = read(run / str(size) / "metrics.json")
        if args.quiet:
            metrics.update(read(repeat / str(size) / "metrics.json"))
        report += ["", f"## {size} 题", "", *table(metrics)]
    if args.browser:
        data = read(run / args.browser / "browser.json")
        report += [
            "",
            "## 浏览器",
            "",
            "冷启为新服务进程和新页面上下文，浏览器引擎已启动；bank_ms 到题库 20 张题卡与公式可见。",
            "",
            *table(data),
        ]
    if args.fidelity:
        results = read(LAB / args.fidelity / "results.json")
        report += [
            "",
            "## 保真原型",
            "",
            f"PDF 文本、尺寸及 RGB 哈希一致 {len(results['pdf'])} 页；"
            f"OMML {len(results['word']['omml'])} 式，MTEF 1 式。仅代表这些样本。",
            "",
            *table({"tauri_30_rows_ms": results["render"]["samples_ms"]}),
        ]
    (run / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
