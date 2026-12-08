"""队列版运行的命令：serve（起 API）、worker（起 Worker）、run（提交并实时看进度）。

CLI 与 service 同层、互不导入：serve/worker 按模块名启动，run 只走 HTTP。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # noqa: S404 - 只启动本机 dramatiq
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from presales.cli import credentials
from presales.config import AppConfig
from presales.intake import extract, layers
from presales.settings import Settings

_LOCAL = build_opener(ProxyHandler({}))  # 本机 API 不走代理
_END = "结束"


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """注册 serve / worker / run 三个命令。"""
    serve = sub.add_parser("serve", help="启动 HTTP API（FastAPI，默认 127.0.0.1:8770）")
    serve.add_argument("--port", type=int, default=8770)
    serve.add_argument("--host", default="127.0.0.1", help="监听地址；容器里用 0.0.0.0")
    worker = sub.add_parser("worker", help="启动后台 Worker（Dramatiq，需要 Redis）")
    worker.add_argument("--threads", type=int, default=2)
    run = sub.add_parser("run", help="经队列跑一轮；带 --replay 时用录制回放，不花钱")
    run.add_argument("scenario", help="情景 JSON")
    run.add_argument("--replay", metavar="SOURCE", help="录制文件（相对项目根目录）或历史运行编号")
    run.add_argument("--strict", action="store_true", help="严格回放：缺调用就报错")
    run.add_argument("--length", type=int)
    run.add_argument("--writer", choices=("deepseek", "doubao"))
    run.add_argument(
        "--tier", choices=("auto", "简版", "中版", "详版"), help="档位，默认中版；auto 由 AI 选"
    )
    run.add_argument(
        "--outline-gate", action="store_true", help="写之前停下，等确认大纲（retry 确认或提意见）"
    )
    run.add_argument("--experiment", help="实验标签，compare --experiment 用")
    run.add_argument(
        "--budget", type=float, help="单轮预算（元），默认取 config 的 budget.per_run_yuan"
    )
    run.add_argument("--watch", action="store_true", help="实时显示进度直到结束")
    intake = sub.add_parser("intake", help="附件输入：本地预览提取与分层（不花钱）")
    preview = intake.add_subparsers(dest="intake_command", required=True).add_parser(
        "preview", help="列出提取出的每段原文和出处，以及每个文件会给整理模型哪一层"
    )
    preview.add_argument("files", nargs="*", help=".md / .docx / .pptx / .xlsx（旧格式自动转换）")
    preview.add_argument("--text-file", help="当作文本栏内容的文本文件")


def intake_preview(args: argparse.Namespace, config: AppConfig) -> int:
    """本地预览附件提取与分层（不调用模型、不花钱）。"""
    text = Path(args.text_file).read_text() if args.text_file else ""
    files = [(Path(p).name, Path(p).read_bytes()) for p in args.files]
    limits = config.intake
    blocks = extract.extract_all(
        text,
        files,
        extract.Limits(limits.max_files, limits.max_file_mb * 1024 * 1024, limits.max_text_chars),
    )
    for block in blocks:
        snippet = block.text.replace("\n", " ⏎ ")[:70]
        print(f"{block.id}  {block.file} · {block.locator}  [{block.kind}]  {snippet}")
    sources = layers.group_sources(blocks)
    compiled = layers.compile_context(sources, limits.max_context_chars)
    print(f"\n交给整理模型约 {compiled.chars} 字（上限 {limits.max_context_chars}）：")
    for source in sources:
        print(f"  {compiled.manifest[source.file]}  {source.l0}")
    return 0


def serve(args: argparse.Namespace) -> int:
    """启动 API。"""
    import uvicorn  # noqa: PLC0415

    uvicorn.run(
        "presales.service.api:create_default_app",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=False,
    )
    return 0


def worker(args: argparse.Namespace) -> int:
    """启动 Worker（前台运行，Ctrl+C 停止）。"""
    dramatiq = shutil.which("dramatiq", path=str(Path(sys.executable).parent))
    if dramatiq is None:
        print("找不到 dramatiq 命令，请先 uv sync。", file=sys.stderr)
        return 1
    command = [dramatiq, "presales.service.worker_main", "--processes", "1"]
    return subprocess.call([*command, "--threads", str(args.threads)])  # noqa: S603


def _local_url(url: str) -> str:
    """只允许 http(s)：API 地址来自本机配置。"""
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"API 地址须为 http(s)：{url}")
    return url


def _post(url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    request = Request(  # noqa: S310 - 地址已由 _local_url 限定为 http(s)
        _local_url(url),
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with _LOCAL.open(request, timeout=60) as response:
            return json.load(response)
    except HTTPError as error:
        detail = json.loads(error.read() or b"{}").get("detail", error.reason)
        raise RuntimeError(f"API 拒绝（{error.code}）：{detail}") from error


def watch(api_url: str, run_id: str) -> str:
    """读 SSE 事件流并逐条打印，返回最后一条“结束”事件的消息。"""
    request = Request(_local_url(f"{api_url}/api/runs/{run_id}/events"))  # noqa: S310
    final = ""
    with _LOCAL.open(request, timeout=600) as stream:
        for raw in stream:
            line = raw.decode().rstrip("\n")
            if not line.startswith("data: "):
                continue
            entry = json.loads(line[6:])
            if "label" not in entry:
                continue  # SSE 的 complete 控制事件
            print(f"[{entry['label']}] {entry['message']}", flush=True)
            if entry["label"] == _END:
                final = entry["message"]
    return final


def run(args: argparse.Namespace, settings: Settings) -> int:
    """提交一轮运行到 API。"""
    body: dict[str, Any] = {"scenario": json.loads(Path(args.scenario).read_text())}
    for key in ("length", "writer", "experiment", "tier", "outline_gate"):
        if getattr(args, key):
            body[key] = getattr(args, key)
    if args.replay:
        body["replay"] = {"source": args.replay, "nearest": not args.strict}
    if args.budget:
        body["budget_yuan"] = args.budget
    login = credentials.require(settings.api_url)
    created = _post(login.api + "/api/runs", body, login.header())
    print(created["id"], flush=True)
    guess = created.get("estimate") or {}
    if guess:
        print(f"预估约 {guess['yuan']:.2f} 元（{guess['basis']}）", flush=True)
    if not args.watch:
        return 0
    watch(login.api, created["id"])
    detail_url = _local_url(f"{login.api}/api/runs/{created['id']}")
    with _LOCAL.open(detail_url, timeout=30) as response:
        state = json.load(response)
    print(f"状态：{state['status']}", flush=True)
    return 0 if state["status"] == "delivered" else 1


def dispatch(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """分派 serve / worker / run / intake。"""
    if args.command == "intake":
        return intake_preview(args, config)
    if args.command == "serve":
        return serve(args)
    if args.command == "worker":
        return worker(args)
    return run(args, settings)
