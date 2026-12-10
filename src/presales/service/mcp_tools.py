"""给 AI 客户端（Claude Code、Claude Desktop、Cursor 等）用的 MCP 接口：/mcp。

AI 客户端带着命令行令牌连进来（请求头 Authorization: Bearer psc_…），
就能查任务、看进度、读成稿、拿 Word 下载地址，也能提交新方案。
每个工具都是在进程内转调现有的 /api 接口，权限和网页一样：令牌是谁，就以谁的身份做事。
"""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.applications import Starlette

from presales.domain.run_id import is_intake_id

MCP_PATH = "/mcp"
_LIST = 20
_TEXT_CAP = 20_000

_INSTRUCTIONS = """售前方案生成平台。先用 about_project 了解平台。常用顺序：
1. create_proposal 交一段需求（会花钱，按篇几元），拿到整理单编号；
2. get_task 隔几分钟看一次进度（整理 → 写作 → 质检 → 出 Word，一般 10–30 分钟）；
3. 完成后 get_task_outputs 读各章节正文，get_word_download_url 拿 Word 下载地址；
4. 要改稿：revise_proposal 提意见 → get_revision_plan 看修改单 → confirm_revision 确认开改。
list_tasks 列最近的任务。"""


def build_mcp(app: FastAPI) -> tuple[MCPServer, Starlette]:
    """建 MCP 服务；返回（服务, 它的 HTTP 子应用）。调用方负责在生命周期里运行 session_manager。"""
    mcp = MCPServer("presales", instructions=_INSTRUCTIONS)
    read_only = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    writes = ToolAnnotations(readOnlyHint=False, openWorldHint=True)

    async def call(ctx: Context, method: str, path: str, **kwargs: Any) -> Any:
        headers = {}
        auth = (ctx.headers or {}).get("authorization")
        if auth:
            headers["Authorization"] = auth
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://presales") as client:
            response = await client.request(method, path, headers=headers, timeout=60, **kwargs)
        if response.status_code >= 400:  # noqa: PLR2004
            detail = response.json().get("detail") if response.content else ""
            raise ValueError(f"{response.status_code}：{detail or '请求失败'}")
        return response.json()

    @mcp.tool(annotations=read_only)
    async def list_tasks(ctx: Context, limit: int = _LIST) -> list[dict[str, Any]]:
        """列最近的方案任务：整理单（还在整理需求）和运行（在写或已写完），新的在前。"""
        limit = max(1, min(limit, 50))
        intakes = await call(ctx, "GET", "/api/intakes")
        runs = await call(ctx, "GET", "/api/runs")
        rows = [
            {
                "kind": "整理单",
                "id": i["id"],
                "name": i["name"],
                "status": i["status"],
                "run_id": i["run_id"],
                "created": i["created"],
            }  # fmt: skip
            for i in intakes
            if not i.get("run_id")
        ]
        rows += [
            {
                "kind": "运行",
                "id": r["id"],
                "name": (r.get("scenario") or {}).get("name", ""),
                "status": r["status"],
                "created": r["created"],
            }  # fmt: skip
            for r in runs
        ]
        rows.sort(key=lambda row: row["created"], reverse=True)
        return rows[:limit]

    @mcp.tool(annotations=read_only)
    async def get_task(ctx: Context, task_id: str) -> dict[str, Any]:
        """看一个任务的进度。task_id 可以是整理单编号，也可以是运行编号。

        整理单整理完会自动开写，这时返回里的 run_id 就是运行编号。
        """
        if is_intake_id(task_id):
            state = await call(ctx, "GET", f"/api/intakes/{task_id}")
            return {
                "kind": "整理单",
                "id": state["id"],
                "status": state["status"],
                "run_id": state.get("run_id"),
                "error": state.get("error"),
                "open_items": state.get("open_items", []),
            }
        job = await call(ctx, "GET", f"/api/runs/{task_id}")
        keep = ("id", "status", "phase", "stage", "error", "filename", "created", "cost")
        return {"kind": "运行", **{k: job[k] for k in keep if job.get(k) is not None}}

    @mcp.tool(annotations=read_only)
    async def get_task_outputs(ctx: Context, run_id: str) -> dict[str, Any]:
        """读一个运行写出来的各章节正文（太长会截断）。"""
        data = await call(ctx, "GET", f"/api/runs/{run_id}/outputs")
        text = str(data)
        if len(text) > _TEXT_CAP:
            return {"truncated": True, "preview": text[:_TEXT_CAP]}
        return data

    @mcp.tool(annotations=read_only)
    async def get_word_download_url(ctx: Context, run_id: str) -> dict[str, str]:
        """写完的方案的 Word 下载地址（打开就能下载，不用登录）。"""
        job = await call(ctx, "GET", f"/api/runs/{run_id}")
        if not job.get("filename"):
            raise ValueError("这轮还没有交付 Word。")
        headers = ctx.headers or {}
        host = headers.get("x-forwarded-host") or headers.get("host") or "127.0.0.1:8771"
        scheme = headers.get("x-forwarded-proto") or "http"
        return {"filename": job["filename"], "url": f"{scheme}://{host}/api/runs/{run_id}/download"}

    @mcp.tool(annotations=writes)
    async def create_proposal(
        ctx: Context, requirement: str, writer: str = "doubao"
    ) -> dict[str, Any]:
        """提交一份新方案：requirement 写清客户、项目、要点。会调用大模型，按篇花钱。

        整理完需求后自动开写初稿；用 get_task 看进度。writer 可选 doubao 或 deepseek。
        """
        if not requirement.strip():
            raise ValueError("需求不能为空。")
        if writer not in ("doubao", "deepseek"):
            raise ValueError("writer 只能是 doubao 或 deepseek。")
        intake = await call(ctx, "POST", "/api/intakes", data={"text": requirement})
        body = {"writer": writer, "simulated_reply": None, "auto_run": True}
        started = await call(ctx, "POST", f"/api/intakes/{intake['id']}/draft", json=body)
        return {
            "task_id": intake["id"],
            "status": started["status"],
            "next": "隔几分钟用 get_task 看进度；整理完会自动开写。",
        }

    @mcp.tool(annotations=read_only)
    async def about_project(ctx: Context) -> str:
        """平台介绍：做什么、怎么写出一份方案、怎么改稿、命令行和接口怎么用。"""
        return (await call(ctx, "GET", "/api/about"))["markdown"]

    @mcp.tool(annotations=writes)
    async def revise_proposal(ctx: Context, run_id: str, feedback: str) -> dict[str, Any]:
        """对已交付的一版提修改意见，开一轮改稿（会花钱，约 1–2 元）。

        返回新一版的运行编号；AI 先拟修改单，状态变成 edit_review 后用 get_revision_plan 看。
        """
        made = await call(ctx, "POST", f"/api/runs/{run_id}/edits", json={"feedback": feedback})
        later = "隔一两分钟用 get_task 看，状态为 edit_review 时用 get_revision_plan。"
        return {**made, "next": later}

    @mcp.tool(annotations=read_only)
    async def get_revision_plan(ctx: Context, run_id: str) -> dict[str, Any]:
        """看改稿轮 AI 拟的修改单：要改哪些节（节号）、怎么改。"""
        return await call(ctx, "GET", f"/api/runs/{run_id}/edit-plan")

    @mcp.tool(annotations=writes)
    async def confirm_revision(
        ctx: Context, run_id: str, dropped: list[str] | None = None
    ) -> dict[str, Any]:
        """确认修改单开始改稿；dropped 是不想改的节号（如 ["31"]），不写就全改。"""
        body = {"dropped": dropped or []}
        return await call(ctx, "POST", f"/api/runs/{run_id}/retry", json=body)

    sub = mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return mcp, sub
