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
4. 要改稿：revise_proposal 提意见（总是基于最新交付版）→ get_revision_plan 拿修改单 →
   把修改单完整展示给用户、问清确认或取消哪些节 → 用户明确同意后 confirm_revision。
   没有用户的明确同意，不要调用 confirm_revision。
list_tasks 列最近的任务（同一份方案的各版合成一条，显示最新版）。"""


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
        latest: dict[str, dict[str, Any]] = {}
        for r in runs:  # 同一份方案的各版只列一条：正在改的那轮优先，否则最新交付版
            key = r.get("root") or r["id"]
            status = r["status"]
            rank = (status not in ("delivered", "failed"), status == "delivered", r["created"])
            if key not in latest or rank > latest[key]["_rank"]:
                latest[key] = {**r, "_rank": rank}
        rows += [
            {
                "kind": "运行",
                "id": r["id"],
                "name": r.get("scenario") or "",
                "status": r["status"],
                "version": r.get("version") or 1,
                "created": r["created"],
            }  # fmt: skip
            for r in latest.values()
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
        """对一份方案提修改意见，开一轮改稿（会花钱，约 1–2 元）。

        run_id 可以是这份方案的任何一版：总是基于最新交付版修改（返回里的 note 写明是哪一版，
        请告诉用户）。AI 先拟修改单，拟好后用 get_revision_plan 拿给用户确认。
        """
        made = await call(ctx, "POST", f"/api/runs/{run_id}/edits", json={"feedback": feedback})
        later = "隔一两分钟用 get_revision_plan 看；修改单拟好后要先给用户确认。"
        return {**made, "next": later}

    @mcp.tool(annotations=read_only)
    async def get_revision_plan(ctx: Context, run_id: str) -> dict[str, Any]:
        """拿改稿轮的修改单和确认状态。修改单拟好时 awaiting_confirmation 为真：

        把 plan 里的改动（节号、动作、要求、理由）完整展示给用户，问用户确认全部、
        还是取消某些节（必做项不能取消）。用户明确同意后，带上 plan_token 调 confirm_revision。
        """
        task = await call(ctx, "GET", f"/api/runs/{run_id}")
        status = task.get("status")
        if status != "edit_review":
            hint = {
                "queued": "排队中，AI 还没开始拟修改单；隔一两分钟再看。",
                "running": "AI 在拟修改单或已在改稿；隔一两分钟再看。",
                "delivered": "这一轮已经改完交付，不需要再确认。",
                "failed": "这一轮没有完成；可以用 get_task 看原因。",
            }.get(str(status), "现在不在等确认。")
            return {
                "run_id": run_id,
                "status": status,
                "awaiting_confirmation": False,
                "hint": hint,
            }
        plan = await call(ctx, "GET", f"/api/runs/{run_id}/edit-plan")
        token = plan.pop("plan_token", "")
        return {
            "run_id": run_id,
            "status": status,
            "awaiting_confirmation": True,
            "plan": plan,
            "plan_token": token,
            "hint": (
                "请把修改单完整展示给用户，等用户明确确认（或指出要取消的节号）后再调用 "
                "confirm_revision(run_id, plan_token, dropped)。不要替用户做决定。"
            ),
        }

    @mcp.tool(annotations=writes)
    async def confirm_revision(
        ctx: Context, run_id: str, plan_token: str, dropped: list[str] | None = None
    ) -> dict[str, Any]:
        """用户确认修改单后开始改稿（会花钱）。只能在用户明确同意之后调用。

        plan_token 来自 get_revision_plan；修改单变了会被拒绝，需要重新给用户看。
        dropped 是用户取消的节号（如 ["31"]），不写就全改。
        """
        if not plan_token:
            raise ValueError("缺 plan_token：先用 get_revision_plan 拿修改单给用户确认。")
        body = {"dropped": dropped or [], "plan_token": plan_token}
        return await call(ctx, "POST", f"/api/runs/{run_id}/retry", json=body)

    sub = mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return mcp, sub
