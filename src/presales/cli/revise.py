"""命令行：项目介绍（about）和改稿（edit、edit-confirm），都走 HTTP API。"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from presales.cli import credentials
from presales.cli.queue import watch
from presales.service.about import ABOUT
from presales.settings import Settings

_LOCAL = build_opener(ProxyHandler({}))
_POLL = 5
_PLAN_WAIT = 600


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """注册 about / edit / edit-confirm。"""
    about = sub.add_parser("about", help="项目介绍：给 AI 和新接手的人看（不用登录）")
    about.add_argument("--json", action="store_true", help="输出 JSON")
    edit = sub.add_parser("edit", help="对已交付的一版提修改意见，等 AI 拟好修改单（会花钱）")
    edit.add_argument("target", help="已交付的运行编号")
    edit.add_argument("feedback", help="修改意见")
    edit.add_argument("--no-wait", action="store_true", help="提交后不等修改单")
    confirm = sub.add_parser("edit-confirm", help="确认修改单，开始改稿")
    confirm.add_argument("target", help="改稿轮的运行编号（edit 打印的新编号）")
    confirm.add_argument("--drop", nargs="*", default=[], metavar="节号", help="不改的节，如 31")
    confirm.add_argument("--watch", action="store_true", help="跟到改完")


def _request(url: str, headers: dict[str, str], body: Any = None) -> Any:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"API 地址须为 http(s)：{url}")
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    request = Request(url, data=data, headers={"Content-Type": "application/json", **headers})  # noqa: S310
    try:
        with _LOCAL.open(request, timeout=60) as response:
            return json.load(response)
    except HTTPError as error:
        detail = json.loads(error.read() or b"{}").get("detail", error.reason)
        raise RuntimeError(f"{error.code}：{detail}") from None


def about(args: argparse.Namespace, settings: Settings) -> int:
    """打印项目介绍：先问服务器（内容跟部署的版本一致），连不上就用本机这份。"""
    saved = credentials.load(settings.api_url)
    api = saved.api if saved else settings.api_url
    try:
        text = _request(api.rstrip("/") + "/api/about", {})["markdown"]
    except (URLError, RuntimeError, ValueError, OSError):
        text = ABOUT
    print(json.dumps({"markdown": text}, ensure_ascii=False) if args.json else text)
    return 0


def _plan_text(plan: dict[str, Any]) -> str:
    lines = [f"修改意见：{plan.get('意见', '')}", f"概要：{plan.get('摘要', '')}"]
    for item in plan.get("改动") or []:
        must = "（必做）" if item.get("必做") else ""
        lines.append(f"  {item.get('节')} {item.get('动作')}{must}：{item.get('要求')}")
    for section in plan.get("删除") or []:
        lines.append(f"  {section} 删除")
    if plan.get("测算"):
        lines.append(f"测算：{plan['测算']}")
    return "\n".join(lines)


def edit(args: argparse.Namespace, settings: Settings) -> int:
    """提修改意见；默认等到修改单拟好并打印。"""
    login = credentials.require(settings.api_url)
    api, headers = login.api.rstrip("/"), login.header()
    made = _request(f"{api}/api/runs/{args.target}/edits", headers, {"feedback": args.feedback})
    note = made.get("note") or "基于最新交付版修改"
    print(f"新一版：{made['id']}（v{made['version']}，{note}）", flush=True)
    if args.no_wait:
        return 0
    deadline = time.monotonic() + _PLAN_WAIT
    while time.monotonic() < deadline:
        status = _request(f"{api}/api/runs/{made['id']}", headers)["status"]
        if status == "edit_review":
            print(_plan_text(_request(f"{api}/api/runs/{made['id']}/edit-plan", headers)))
            print(f"\n确认开改：presales edit-confirm {made['id']}（不改的节加 --drop 节号）")
            return 0
        if status in ("failed", "budget_halted", "delivered"):
            print(f"改稿轮状态：{status}", file=sys.stderr)
            return 1
        time.sleep(_POLL)
    print("修改单还没拟好，稍后用 presales logs 或网页查看。", file=sys.stderr)
    return 1


def edit_confirm(args: argparse.Namespace, settings: Settings) -> int:
    """确认修改单开始改稿。"""
    login = credentials.require(settings.api_url)
    api, headers = login.api.rstrip("/"), login.header()
    done = _request(f"{api}/api/runs/{args.target}/retry", headers, {"dropped": args.drop})
    print(f"{done['id']} 开始改稿（{done['status']}）", flush=True)
    if not args.watch:
        return 0
    watch(api, args.target)
    final = _request(f"{api}/api/runs/{args.target}", headers)["status"]
    print(f"状态：{final}")
    return 0 if final == "delivered" else 1


def run(args: argparse.Namespace, settings: Settings) -> int:
    """分派。"""
    return {"about": about, "edit": edit, "edit-confirm": edit_confirm}[args.command](
        args, settings
    )
