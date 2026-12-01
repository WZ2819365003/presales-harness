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

from presales.settings import Settings

_LOCAL = build_opener(ProxyHandler({}))  # 本机 API 不走代理
_END = "结束"


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """注册 serve / worker / run 三个命令。"""
    serve = sub.add_parser("serve", help="启动 HTTP API（FastAPI，默认 127.0.0.1:8770）")
    serve.add_argument("--port", type=int, default=8770)
    worker = sub.add_parser("worker", help="启动后台 Worker（Dramatiq，需要 Redis）")
    worker.add_argument("--threads", type=int, default=2)
    run = sub.add_parser("run", help="经队列跑一轮；带 --replay 时用录制回放，不花钱")
    run.add_argument("scenario", help="情景 JSON")
    run.add_argument("--replay", metavar="SOURCE", help="录制文件（相对项目根目录）或历史运行编号")
    run.add_argument("--strict", action="store_true", help="严格回放：缺调用就报错")
    run.add_argument("--length", type=int)
    run.add_argument("--writer", choices=("deepseek", "doubao"))
    run.add_argument("--experiment", help="实验标签，compare --experiment 用")
    run.add_argument(
        "--budget", type=float, help="单轮预算（元），默认取 config 的 budget.per_run_yuan"
    )
    run.add_argument("--watch", action="store_true", help="实时显示进度直到结束")


def serve(args: argparse.Namespace) -> int:
    """启动 API。"""
    import uvicorn  # noqa: PLC0415

    uvicorn.run(
        "presales.service.api:create_default_app", factory=True, host="127.0.0.1", port=args.port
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


def _post(url: str, body: dict[str, Any]) -> dict[str, Any]:
    request = Request(  # noqa: S310 - 地址已由 _local_url 限定为 http(s)
        _local_url(url),
        data=json.dumps(body, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json"},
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
            print(f"[{entry['label']}] {entry['message']}", flush=True)
            if entry["label"] == _END:
                final = entry["message"]
    return final


def run(args: argparse.Namespace, settings: Settings) -> int:
    """提交一轮运行到 API。"""
    body: dict[str, Any] = {"scenario": json.loads(Path(args.scenario).read_text())}
    for key in ("length", "writer", "experiment"):
        if getattr(args, key):
            body[key] = getattr(args, key)
    if args.replay:
        body["replay"] = {"source": args.replay, "nearest": not args.strict}
    if args.budget:
        body["budget_yuan"] = args.budget
    created = _post(settings.api_url + "/api/runs", body)
    print(created["id"], flush=True)
    guess = created.get("estimate") or {}
    if guess:
        print(f"预估约 {guess['yuan']:.2f} 元（{guess['basis']}）", flush=True)
    if not args.watch:
        return 0
    watch(settings.api_url, created["id"])
    detail_url = _local_url(f"{settings.api_url}/api/runs/{created['id']}")
    with _LOCAL.open(detail_url, timeout=30) as response:
        state = json.load(response)
    print(f"状态：{state['status']}", flush=True)
    return 0 if state["status"] == "delivered" else 1


def dispatch(args: argparse.Namespace, settings: Settings) -> int:
    """分派 serve / worker / run。"""
    if args.command == "serve":
        return serve(args)
    if args.command == "worker":
        return worker(args)
    return run(args, settings)
