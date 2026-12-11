"""HTTP API（FastAPI）：提交运行、查看、续跑、下载 Word、用 SSE 实时推进度。

API 只登记和排队，真正干活的是 Worker；所以重启 API 不影响正在跑的运行。
启动：uv run presales serve（默认只监听 127.0.0.1）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from redis.exceptions import RedisError
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from presales import observability
from presales.domain.length import scale_view
from presales.domain.run_id import is_run_dir_name, new_run_id
from presales.intake import extract
from presales.intake.models import Block, Draft
from presales.intake.normalize import IntakeError, uncited_blocks
from presales.pipeline import intake_flow, materials
from presales.pipeline.stages import (
    DELIVERED,
    END_LABEL,
    FAILED,
    TERMINAL,
    NewRun,
    ReplaySource,
    RunFiles,
    StageDeps,
    create_edit_run,
    create_run,
    estimate_cost,
    requeue_failed,
)
from presales.probe.archive import read_archive
from presales.probe.business import BusinessView, input_nodes, intake_canvas
from presales.probe.journal import catch_up
from presales.probe.replay import board_replay
from presales.provenance import stamp
from presales.runtime.sessions import Ledger
from presales.scenario import edits as edit_rules
from presales.service import input_gate
from presales.service.about import about
from presales.service.auth import Accounts
from presales.service.auth_routes import mount_auth
from presales.service.bus import EventBus
from presales.service.llm_service import chosen_for
from presales.service.mcp_tools import build_mcp
from presales.settings import PROJECT_ROOT
from presales.storage import flow_store, stage_store
from presales.storage.accounts import User
from presales.storage.files import read_json
from presales.storage.ledger_db import Run
from presales.storage.llm_confs import Vault
from presales.storage.node_outputs import load_outputs, sync_outputs

_KEEPALIVE_TICKS = 15
_FLOW_PING_TICKS = 5
_MAX_VERSIONS = 50
_LIST_LIMIT = 50
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@dataclass(frozen=True)
class Services:
    """API 依赖：编排依赖、事件总线、排队函数。"""

    deps: StageDeps
    bus: EventBus
    enqueue: Callable[[str], None]
    enqueue_intake: Callable[[str, dict[str, Any]], None] = lambda intake_id, model: None
    accounts: Accounts | None = None
    """账号服务；不传就用 deps.db 建一个。登录拦截始终开着。"""


class ReplayIn(BaseModel):
    """录制回放：source 是录制文件（相对项目根目录）或一个历史运行编号。"""

    source: str = Field(min_length=1, max_length=300)
    nearest: bool = True


class RunIn(BaseModel):
    """提交一轮运行。不带 replay 就是真实运行（会调用模型 API、花钱）。"""

    scenario: dict[str, Any]
    length: int | None = None
    tier: Literal["auto", "简版", "中版", "详版"] | None = None
    outline_gate: bool | None = None
    writer: Literal["doubao", "deepseek"] | None = None
    images: Literal["cache-first", "cache-only", "generate", "placeholder"] | None = None
    experiment: str | None = Field(default=None, max_length=80)
    parent_run: str | None = None
    replay: ReplayIn | None = None
    budget_yuan: float | None = Field(default=None, gt=0, le=1000)


class EstimateIn(BaseModel):
    """提交前预估费用。"""

    length: int = Field(ge=1000, le=60000)
    writer: Literal["doubao", "deepseek"] = "doubao"
    images: Literal["cache-first", "cache-only", "generate", "placeholder"] = "cache-first"


class DraftIn(BaseModel):
    """开始整理：选模型；simulated_reply 是开发用的模拟回复（不调用模型、不花钱）。"""

    writer: Literal["doubao", "deepseek"] = "doubao"
    cassette: str | None = Field(default=None, max_length=300)
    simulated_reply: str | None = Field(default=None, max_length=200_000)
    auto_run: bool = False
    """整理完直接开写初稿（待确认的条目按原样采用），不停下来等人工确认。"""
    tier: Literal["auto", "简版", "中版", "详版"] | None = None
    """自动开写时的档位；不给就是中版。"""
    outline_gate: bool = False
    """自动开写时，规划完先停下等用户确认大纲。"""


class RolesIn(BaseModel):
    """改资料角色：文件名 → 角色。"""

    roles: dict[str, str]


class ConfirmIn(BaseModel):
    """确认草稿并开跑。"""

    length: int | None = None
    tier: Literal["auto", "简版", "中版", "详版"] | None = None
    outline_gate: bool | None = None
    writer: Literal["doubao", "deepseek"] | None = None
    images: Literal["cache-first", "cache-only", "generate", "placeholder"] | None = None
    experiment: str | None = Field(default=None, max_length=80)
    budget_yuan: float | None = Field(default=None, gt=0, le=1000)
    replay: ReplayIn | None = None


class RetryIn(BaseModel):
    """续跑；因预算暂停时要给更高的 budget_yuan。"""

    budget_yuan: float | None = Field(default=None, gt=0, le=1000)
    feedback: str | None = Field(default=None, max_length=4000)
    """等大纲确认时：对大纲的意见；空 = 照原大纲开写。"""
    dropped: list[Annotated[str, Field(pattern=r"^[1-9]{2}$")]] = Field(
        default_factory=list, max_length=81
    )
    """等修改单确认时：用户取消勾选的节号。"""
    plan_token: str | None = Field(default=None, max_length=64)
    """等修改单确认时（可选）：看过的修改单的指纹；修改单已变就拒绝，防止确认的不是用户看过的那份。"""


class EditIn(BaseModel):
    """对已交付的一版提修改意见：开一轮改稿，先拟修改单等确认。"""

    feedback: str = Field(min_length=1, max_length=4000)

    @field_validator("feedback")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("修改意见不能为空")
        return value


def _replay_source(services: Services, replay: ReplayIn) -> ReplaySource:
    if is_run_dir_name(replay.source):
        path = services.deps.settings.projects_dir / replay.source
    else:
        path = (PROJECT_ROOT / replay.source).resolve()
        if not path.is_relative_to(PROJECT_ROOT):
            raise HTTPException(400, "录制文件须在项目目录内。")
    if not path.exists():
        raise HTTPException(404, f"录制来源不存在：{replay.source}")
    return ReplaySource(path, replay.nearest)


def _run_dir(services: Services, run_id: str) -> Path:
    path = services.deps.settings.projects_dir / run_id
    if not is_run_dir_name(run_id) or not (path / "status.json").is_file():
        raise HTTPException(404, "运行不存在。")
    return path


@dataclass(frozen=True)
class Viewer:
    """谁在看，能看、能改哪些任务。

    管理员跑的（以及命令行、老任务这类没记发起人的）所有人可见；成员还看得到自己的；
    管理员看得到全部。改动（续跑、改整理单）只许本人或管理员。
    """

    user: User | None
    admins: frozenset[str]

    def sees(self, owner: str | None) -> bool:
        """能不能看这个人发起的任务。"""
        if owner is None or owner in self.admins:
            return True
        return self.user is not None and (self.user.admin or self.user.username == owner)

    def edits(self, owner: str | None) -> bool:
        """能不能改这个人发起的任务。"""
        return self.user is not None and (self.user.admin or self.user.username == owner)


def _sse(entry: dict[str, Any]) -> str:
    data = json.dumps(entry, ensure_ascii=False)
    return f"id: {entry.get('seq', '')}\nevent: progress\ndata: {data}\n\n"


def _stream(run_dir: Path, after: int) -> Iterator[str]:
    """先补发 after 之后的历史事件，再接实时事件；运行结束就收尾。"""
    last = after
    idle = 0
    terminal_seen = False
    while True:
        job = read_archive(run_dir)
        entries = job["events"]
        for entry in entries[last + 1 :]:
            last = entry.get("seq", last + 1)
            idle = 0
            yield _sse(entry)
        terminal = job["status"] in TERMINAL
        if terminal and (terminal_seen or (entries and entries[-1]["label"] == END_LABEL)):
            yield "event: complete\ndata: {}\n\n"
            return
        terminal_seen = terminal
        idle += 1
        if idle % _KEEPALIVE_TICKS == 0:
            yield ": ping\n\n"
        time.sleep(1.0)


def _flow_sse(envelope: dict[str, Any]) -> str:
    data = json.dumps(envelope, ensure_ascii=False)
    return f"id: {envelope['seq']}\nevent: flow\ndata: {data}\n\n"


def _flow_stream(
    services: Services, flow_id: str, view: BusinessView | None = None
) -> Iterator[str]:
    """容器树事件流：每次连上先发整棵树（快照），再按 seq 发之后的事件。

    浏览器刷新、断线重连都从快照开始，不依赖上次收到哪里；快照几十个节点，代价很小。
    Redis 只用来尽快唤醒；订阅失败或读消息出错就退回每秒查一次库，照样不漏（按 seq 补读）。
    整棵树完成就收尾；失败的树保持连接，续跑后的事件照样推过来。
    """
    db = services.deps.db
    with contextlib.ExitStack() as stack:
        try:
            wake = stack.enter_context(services.bus.subscribe(flow_id))
        except Exception:  # noqa: BLE001 - 总线不可用：只靠查库
            wake = None
        catch_up(db, flow_id)
        first = flow_store.snapshot(db, flow_id)
        if first is None:
            yield "event: missing\ndata: {}\n\n"
            return
        yield _flow_sse(view.render(first) if view else first)
        last, run = first["seq"], first["event"]["snapshot"]["status"]
        idle = 0
        while run != "done":
            catch_up(db, flow_id)
            fresh = flow_store.events_after(db, flow_id, last)
            for envelope in fresh:
                last = envelope["seq"]
                yield _flow_sse(view.render(envelope) if view else envelope)
                run = _run_status_after(envelope["event"], run)
            if fresh:
                idle = 0
                continue
            idle += 1
            if idle % _FLOW_PING_TICKS == 0:
                # 具名心跳（注释行浏览器收不到）：网页据此判断连接是否还活着
                yield "event: ping\ndata: {}\n\n"
            wake = _wait(wake)
        yield "event: complete\ndata: {}\n\n"


def _run_status_after(event: dict[str, Any], current: str) -> str:
    """只在快照或真的改了 /status 的增量里更新整轮状态。"""
    if event["type"] == "STATE_SNAPSHOT":
        return event["snapshot"]["status"]
    for op in event["delta"]:
        if op["path"] == "/status":
            current = op["value"]
    return current


def _wait(wake: Any) -> Any:
    """等一下：有总线就等它的通知（最多 1 秒），总线坏了就睡 1 秒并从此只靠查库。"""
    if wake is not None:
        try:
            wake()
            return wake
        except Exception:  # noqa: BLE001 - 总线读消息出错：降级为查库
            observability.log.warning("flow_bus_degraded")
    time.sleep(1.0)
    return None


def _intake(deps: StageDeps, intake_id: str) -> dict[str, Any]:
    try:
        return intake_flow.load(deps.settings, intake_id)
    except FileNotFoundError as error:
        raise HTTPException(404, "整理单不存在。") from error


def _intake_view(state: dict[str, Any]) -> dict[str, Any]:
    """给网页看的整理单：加上还待确认的条目，以及还没变成事实的原文段落编号。"""
    state = {k: v for k, v in state.items() if k != "owner"}
    inputs = input_nodes(state)
    state = {**state, "input_nodes": inputs, "canvas_tree": intake_canvas(inputs)}
    draft = state.get("draft")
    if not draft:
        return {**state, "open_items": [], "uncited": []}
    parsed = Draft.model_validate(draft)
    blocks = [Block.model_validate(b) for b in state["blocks"]]
    uncited = [b.id for b in uncited_blocks(parsed, blocks, state.get("roles"))]
    return {**state, "open_items": parsed.open_items(), "uncited": uncited}


def _plan_token(path: Path) -> str:
    """修改单的指纹：确认时核对，防止确认的不是看过的那份。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16] if path.is_file() else ""


def _versions(session: Session, rows: list[Run]) -> tuple[dict[str, int], dict[str, str]]:
    """每轮是第几版（沿上一版往回数，初稿是 1）和它属于哪份方案（初稿的编号）。"""
    parent = {r.id: r.parent_run_id for r in rows}
    missing = {p for p in parent.values() if p and p not in parent}
    while missing:
        found = session.execute(select(Run.id, Run.parent_run_id).where(Run.id.in_(missing))).all()
        parent.update({rid: pid for rid, pid in found})
        missing = {p for _, p in found if p and p not in parent} - missing
        if not found:
            break
    out: dict[str, int] = {}
    roots: dict[str, str] = {}
    for r in rows:
        top, node, depth = r.id, parent.get(r.id), 1
        while node and depth <= _MAX_VERSIONS:
            top, depth, node = node, depth + 1, parent.get(node)
        out[r.id], roots[r.id] = depth, top
    return out, roots


def create_app(services: Services) -> FastAPI:
    """组装 API。测试时传入内存版事件总线和中间人。"""
    holder: dict[str, Any] = {}

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> Any:
        async with holder["mcp"].session_manager.run():
            yield

    app = FastAPI(title="售前方案平台 API", version="0.1.0", lifespan=lifespan)
    deps = services.deps
    people = services.accounts or Accounts(deps.db)
    demo_ids = os.environ.get("PRESALES_DEMO_RUN_IDS")
    published = (
        None
        if demo_ids is None
        else frozenset(
            rid for value in demo_ids.split(",") if is_run_dir_name(rid := value.strip())
        )
    )
    mount_auth(app, people, vault=Vault.beside(deps.settings.projects_dir))
    holder["mcp"], mcp_app = build_mcp(app)
    app.router.routes.extend(mcp_app.routes)

    @app.middleware("http")
    async def no_stale_pages(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """接口和网页入口不让浏览器缓存；带哈希的静态资源照常缓存。"""
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path in ("/", "/index.html"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def viewer(request: Request) -> Viewer:
        return Viewer(getattr(request.state, "user", None), people.admins())

    def demo_scope(who: Viewer) -> frozenset[str] | None:
        return published if who.user is None else None

    def run_visible(who: Viewer, run_id: str, owner: str | None) -> bool:
        scope = demo_scope(who)
        return run_id in scope if scope is not None else who.sees(owner)

    def intake_visible(who: Viewer, state: dict[str, Any]) -> bool:
        scope = demo_scope(who)
        return state.get("run_id") in scope if scope is not None else who.sees(state.get("owner"))

    def seen_dir(request: Request, run_id: str, *, edit: bool = False) -> Path:
        """运行目录；看不到（或改不了）的一律当不存在。"""
        path = _run_dir(services, run_id)
        owner = read_json(path / "status.json").get("owner")
        who = viewer(request)
        if not (who.edits(owner) if edit else run_visible(who, run_id, owner)):
            raise HTTPException(404, "运行不存在。")
        return path

    def editable_run(request: Request, run_id: str) -> Path:
        return seen_dir(request, run_id, edit=True)

    def intake_access(request: Request, intake_id: str, *, edit: bool = False) -> dict[str, Any]:
        state = _intake(deps, intake_id)
        who = viewer(request)
        if not (who.edits(state.get("owner")) if edit else intake_visible(who, state)):
            raise HTTPException(404, "整理单不存在。")
        return state

    def seen_intake(request: Request, intake_id: str) -> dict[str, Any]:
        return intake_access(request, intake_id)

    def editable_intake(request: Request, intake_id: str) -> dict[str, Any]:
        return intake_access(request, intake_id, edit=True)

    def check_flow(request: Request, flow_id: str) -> None:
        """公开演示只提供明确发布的运行，其他场景保留非运行探针。"""
        if demo_scope(viewer(request)) is not None or (
            is_run_dir_name(flow_id) and (deps.settings.projects_dir / flow_id).is_dir()
        ):
            seen_dir(request, flow_id)

    def require_admin(request: Request) -> None:
        user = getattr(request.state, "user", None)
        if user is None or not user.admin:
            raise HTTPException(403, "运行诊断只有管理员能看。")

    read_run = Depends(seen_dir)
    write_run = Depends(editable_run)
    read_intake = Depends(seen_intake)

    def prepare_run(
        body: RunIn,
        run_id: str,
        prepare_input: Callable[[Path], None] | None = None,
        user: User | None = None,
    ) -> dict[str, Any]:
        scenario = dict(body.scenario)
        for key, value in (
            ("length", body.length), ("writer", body.writer),
            ("tier", body.tier), ("outline_gate", body.outline_gate),
        ):  # fmt: skip
            if value is not None:
                scenario[key] = value
        if body.images is not None:
            scenario["figure_mode"] = body.images
        replay = _replay_source(services, body.replay) if body.replay else None
        new = NewRun(
            scenario,
            run_id,
            replay,
            body.experiment,
            body.parent_run,
            body.budget_yuan,
            owner=user.username if user else None,
            llm_conf=chosen_for(deps.db, user),
        )
        try:
            return create_run(deps, new, stamp(deps.config), prepare_input=prepare_input)
        except materials.InvalidPayloadError as error:
            raise HTTPException(400, str(error)) from error

    @app.post("/api/runs", status_code=202)
    def submit(body: RunIn, request: Request) -> dict[str, Any]:
        run_id = new_run_id(datetime.now().astimezone(), os.urandom(10))
        job = prepare_run(body, run_id, user=request.state.user)
        services.enqueue(job["id"])
        return {"id": job["id"], "status": job["status"], "estimate": job.get("estimate")}

    @app.post("/api/runs/estimate")
    def estimate(body: EstimateIn) -> dict[str, Any]:
        guess = estimate_cost(deps, body.writer, body.length, body.images)
        return {
            "yuan": guess.total_yuan,
            "text": guess.text_yuan,
            "images": guess.image_yuan,
            "basis": guess.basis,
            "budget_per_run": deps.config.budget.per_run_yuan,
        }

    @app.get("/api/about")
    def about_project() -> dict[str, str]:
        return about()

    @app.get("/api/runs")
    def list_runs(request: Request) -> list[dict[str, Any]]:
        who = viewer(request)
        query = select(Run).order_by(Run.created_at.desc()).limit(_LIST_LIMIT)
        scope = demo_scope(who)
        if scope is not None:
            query = query.where(Run.id.in_(scope))
        elif who.user is None or not who.user.admin:
            mine = [who.user.username] if who.user else []
            query = query.where(or_(Run.owner.is_(None), Run.owner.in_([*who.admins, *mine])))
        with deps.db() as session:
            rows = list(session.scalars(query))
            version, root = _versions(session, rows)
            return [
                {
                    "id": r.id,
                    "version": version[r.id],
                    "parent": r.parent_run_id,
                    "root": root[r.id],
                    "legacy_id": r.legacy_id,
                    "scenario": r.scenario,
                    "status": r.status,
                    "created": r.created_at.isoformat(),
                    "experiment": r.experiment,
                }
                for r in rows
            ]

    @app.get("/api/runs/{run_id}")
    def detail(run_id: str, request: Request, run_dir: Path = read_run) -> dict[str, Any]:
        job = read_archive(run_dir)
        user = getattr(request.state, "user", None)
        if user is None or user.username != job.get("owner"):
            job.pop("owner", None)
        job["cost"] = {
            "estimate": (job.get("estimate") or {}).get("yuan"),
            "spent": Ledger(run_dir / "workspace").spent(),
            "budget": job.get("budget_yuan") or deps.config.budget.per_run_yuan,
        }
        with deps.db() as session:
            states = stage_store.stage_states(session, run_id)
            job["stages"] = [
                {
                    "stage": s.stage,
                    "status": s.status,
                    "attempts": s.attempts,
                    "checkpoint": s.checkpoint,
                }
                for s in states.values()
            ]
        return job

    def family(request: Request, run_id: str) -> list[dict[str, Any]]:
        """同一份方案的各轮（第一版、每轮修改、没跑完的尝试），按版本和时间排。"""
        who = viewer(request)
        jobs = {}
        for status in deps.settings.projects_dir.glob("*/status.json"):
            job = read_json(status)
            if run_visible(who, status.parent.name, job.get("owner")):
                jobs[status.parent.name] = job
        root, hops = run_id, 0
        while (jobs.get(root) or {}).get("parent_run") in jobs and hops < _MAX_VERSIONS:
            root, hops = str(jobs[root]["parent_run"]), hops + 1
        members = {root}
        grew = True
        while grew:
            more = {k for k, j in jobs.items() if j.get("parent_run") in members} - members
            members |= more
            grew = bool(more)
        rows = [
            {
                "id": key,
                "version": int(jobs[key].get("version") or 1),
                "status": jobs[key].get("status"),
                "created": jobs[key].get("created"),
                "parent_run": jobs[key].get("parent_run"),
                "feedback": (jobs[key].get("edit") or {}).get("feedback"),
                "word": bool(jobs[key].get("filename")),
            }
            for key in members
            if key in jobs
        ]
        return sorted(rows, key=lambda r: (r["version"], str(r["created"] or "")))

    @app.get("/api/runs/{run_id}/versions", dependencies=[Depends(seen_dir)])
    def versions(run_id: str, request: Request) -> list[dict[str, Any]]:
        """同一份方案的各版：版本号、状态、修改意见。没跑完的尝试也列出，但不算正式版本。"""
        return family(request, run_id)

    @app.get("/api/runs/{run_id}/board-replay")
    def replay_board(run_dir: Path = read_run) -> dict[str, Any]:
        job = read_archive(run_dir)
        if job["status"] not in TERMINAL:
            raise HTTPException(409, "本轮结束后可以回放。")
        try:
            return board_replay(run_dir, job["events"])
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get("/api/runs/{run_id}/draft-files")
    def draft_files(run_dir: Path = read_run) -> dict[str, dict[int, str]]:
        logs = run_dir / "workspace/logs"
        files: dict[str, dict[int, str]] = {}
        for path in logs.glob("section-*-attempt-*.md"):
            match = re.fullmatch(r"section-([\w-]+)-attempt-(\d+)\.md", path.name)
            if match and path.is_file():
                files.setdefault(match[1], {})[int(match[2])] = path.name
        return files

    @app.get("/api/runs/{run_id}/outputs")
    def node_outputs(run_id: str, run_dir: Path = read_run) -> dict[str, Any]:
        """工作台 Tab 2：编号节点树和各节点最终原文，从账本 node_outputs 表读。

        老运行还没有这张表的数据时，从运行目录补登一次再读。
        """
        with deps.db() as session:
            rows = load_outputs(session, run_id)
        if not rows:
            with deps.db.begin() as session:
                if session.get(Run, run_id) is not None:
                    sync_outputs(session, run_id, run_dir)
            with deps.db() as session:
                rows = load_outputs(session, run_id)
        return {
            "nodes": [
                {"node": r.node, "parent": r.parent, "title": r.title,
                 "text": r.text, "source": r.source, "card": r.card}
                for r in rows
            ]
        }  # fmt: skip

    @app.get("/api/runs/{run_id}/node-context/{node_id}")
    def node_context(
        node_id: str, draft: int | None = None, run_dir: Path = read_run
    ) -> dict[str, Any]:
        logs = run_dir / "workspace/logs"
        key = node_id.removeprefix("sec:")
        records: list[dict[str, str]] = []

        def add(title: str, text: str | None) -> None:
            if text:
                records.append({"title": title, "text": text})

        output = None
        if node_id == "input":
            archive = run_dir / "input/intake.json"
            if archive.is_file() and (drafted := read_json(archive).get("draft")):
                output = {
                    "title": "资料整理稿 · intake.json",
                    "text": json.dumps(drafted, ensure_ascii=False, indent=2),
                }
            original = run_dir / "input/客户原文.md"
            if original.is_file():
                add("归档客户原文", original.read_text())
            else:
                add("场景交底", RunFiles(run_dir).load().get("brief"))
        elif node_id in ("intake", "brief", "plan"):
            brief = RunFiles(run_dir).load().get("brief")
            if node_id == "brief" and brief:
                output = {"title": "汇总交底 · status.json", "text": brief}
            else:
                add("本轮交底", brief)
        elif node_id == "allocation":
            plan_file = logs / "state-board.json"
            if plan_file.is_file():
                plan = read_json(plan_file).get("plan", {})
                for key, section_plan in plan.get("各节", {}).items():
                    add(f"小节 {key}", "\n".join(section_plan.get("须展开", [])))
        elif node_id.startswith("sec:"):
            evidence_file = logs / "section-context.json"
            evidence = read_json(evidence_file).get(key, {}) if evidence_file.is_file() else {}
            add("本节主述事实", evidence.get("text"))
            add("本章共用材料", evidence.get("shared_text"))
            if not evidence:
                add("本轮交底", RunFiles(run_dir).load().get("brief"))
            plan_file = logs / "state-board.json"
            if plan_file.is_file():
                section = read_json(plan_file).get("plan", {}).get("各节", {}).get(key, {})
                for field in ("须展开", "不写"):
                    add(field, "\n".join(section.get(field, [])))
        if draft is not None and node_id.startswith("sec:") and re.fullmatch(r"[\w-]+", key):
            path = logs / f"section-{key}-attempt-{draft}.md"
            if path.is_file():
                output = {"title": path.name, "text": path.read_text()}
        return {"records": records, "output": output}

    @app.post("/api/runs/{run_id}/retry", status_code=202)
    def retry(
        run_id: str, body: RetryIn | None = None, run_dir: Path = write_run
    ) -> dict[str, Any]:
        budget = body.budget_yuan if body else None
        feedback = body.feedback if body else None
        dropped = body.dropped if body else []
        token = body.plan_token if body else None
        if token and token != _plan_token(run_dir / "workspace" / edit_rules.SAVED):
            raise HTTPException(409, "修改单已经变了；请重新查看修改单，再请用户确认。")
        try:
            job = requeue_failed(deps, run_id, run_dir, budget, feedback, dropped)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        services.enqueue(run_id)
        return {"id": run_id, "status": job["status"]}

    @app.post("/api/runs/{run_id}/edits", status_code=202, dependencies=[Depends(editable_run)])
    def submit_edit(run_id: str, body: EditIn, request: Request) -> dict[str, Any]:
        rows = family(request, run_id)
        busy = [r for r in rows if r["version"] > 1 and r["status"] not in (DELIVERED, FAILED)]
        if busy:
            last = busy[-1]
            msg = f"v{last['version']} 的修改还没结束（{last['status']}）；先确认或等它完成。"
            raise HTTPException(409, msg)
        done = [r for r in rows if r["status"] == DELIVERED and r["word"]]
        if not done:
            raise HTTPException(409, "只有已交付的版本可以提修改意见。")
        base = max(done, key=lambda r: (r["version"], str(r["created"] or "")))
        base_dir = seen_dir(request, base["id"], edit=True)
        if RunFiles(base_dir).load().get("replay"):
            raise HTTPException(409, "录制回放不调用模型，不能改稿。")
        new_id = new_run_id(datetime.now().astimezone(), os.urandom(10))
        try:
            feedback = body.feedback.strip()
            job = create_edit_run(deps, base["id"], new_id, feedback, stamp(deps.config))
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        services.enqueue(new_id)
        asked = next((r["version"] for r in rows if r["id"] == run_id), base["version"])
        note = f"基于最新交付版 v{base['version']} 修改"
        if asked != base["version"]:
            note += f"（你提意见时看的是 v{asked}）"
        return {
            "id": new_id,
            "status": job["status"],
            "version": job["version"],
            "base": base["id"],
            "base_version": base["version"],
            "note": note,
        }

    @app.get("/api/runs/{run_id}/edit-plan")
    def edit_plan(run_dir: Path = read_run) -> dict[str, Any]:
        path = run_dir / "workspace" / edit_rules.SAVED
        if not path.is_file():
            raise HTTPException(404, "这一轮还没有修改单。")
        return {**read_json(path), "plan_token": _plan_token(path)}

    @app.get("/api/runs/{run_id}/events")
    def events(
        after: int = -1,
        last_event_id: str | None = Header(default=None),
        run_dir: Path = read_run,
    ) -> StreamingResponse:
        if last_event_id and last_event_id.isdigit():
            after = max(after, int(last_event_id))
        return StreamingResponse(
            _stream(run_dir, after),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/flows/{flow_id}/snapshot", dependencies=[Depends(check_flow)])
    def flow_snapshot(
        flow_id: str, view: Literal["execution", "business"] = "execution"
    ) -> dict[str, Any]:
        if not deps.settings.probe_enabled:
            raise HTTPException(503, "实时运行探针已关闭。")
        catch_up(deps.db, flow_id)
        found = flow_store.snapshot(deps.db, flow_id)
        if found is None:
            raise HTTPException(404, "没有这棵容器树。")
        if view == "business":
            return BusinessView(_run_dir(services, flow_id)).render(found)
        return found

    @app.get("/api/flows/{flow_id}/stream", dependencies=[Depends(check_flow)])
    def flow_stream(
        flow_id: str, view: Literal["execution", "business"] = "execution"
    ) -> StreamingResponse:
        if not deps.settings.probe_enabled:
            raise HTTPException(503, "实时运行探针已关闭。")
        business = BusinessView(_run_dir(services, flow_id)) if view == "business" else None
        return StreamingResponse(
            _flow_stream(services, flow_id, business),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/intakes", status_code=201)
    async def create_intake(
        request: Request, text: str = Form(default=""), files: list[UploadFile] | None = None
    ) -> dict[str, Any]:
        uploads = [(f.filename or "附件", await f.read()) for f in files or []]
        verdict = await run_in_threadpool(input_gate.screen, text, has_files=bool(uploads))
        if not verdict.ok:
            raise HTTPException(422, verdict.message)
        owner = request.state.user.username
        try:
            state = intake_flow.create(deps.settings, deps.config, text, uploads, owner=owner)
        except extract.ExtractError as error:
            raise HTTPException(400, str(error)) from error
        return _intake_view(state)

    @app.get("/api/intakes")
    def list_intakes(request: Request) -> list[dict[str, Any]]:
        who = viewer(request)
        return intake_flow.recent(deps.settings, visible=lambda state: intake_visible(who, state))

    @app.get("/api/intakes/{intake_id}")
    def get_intake(state: dict[str, Any] = read_intake) -> dict[str, Any]:
        return _intake_view(state)

    @app.put("/api/intakes/{intake_id}/roles", dependencies=[Depends(editable_intake)])
    def set_roles(intake_id: str, body: RolesIn) -> dict[str, Any]:
        try:
            return _intake_view(intake_flow.set_roles(deps.settings, intake_id, body.roles))
        except intake_flow.IntakeStateError as error:
            raise HTTPException(409, str(error)) from error

    @app.post(
        "/api/intakes/{intake_id}/draft", status_code=202, dependencies=[Depends(editable_intake)]
    )
    def start_draft(intake_id: str, body: DraftIn, request: Request) -> dict[str, Any]:
        user = request.state.user
        cassette = None
        if body.cassette:
            cassette = (PROJECT_ROOT / body.cassette).resolve()
            if not cassette.is_relative_to(PROJECT_ROOT) or not cassette.is_file():
                raise HTTPException(400, "录制文件须在项目目录内且存在。")
        model = {"writer": body.writer, "cassette": str(cassette) if cassette else None,
                 "simulated_reply": body.simulated_reply, "auto_run": body.auto_run,
                 "run_options": {"tier": body.tier, "outline_gate": body.outline_gate},
                 "owner": user.username, "llm_conf": chosen_for(deps.db, user)}  # fmt: skip
        try:
            state = intake_flow.begin_drafting(
                deps.settings,
                intake_id,
                lambda: services.enqueue_intake(intake_id, model),
                auto_run=body.auto_run,
            )
        except intake_flow.IntakeStateError as error:
            raise HTTPException(409, str(error)) from error
        except RedisError as error:
            raise HTTPException(503, "整理任务未成功入队，请重试。") from error
        return {"id": intake_id, "status": state["status"]}

    @app.put("/api/intakes/{intake_id}/draft", dependencies=[Depends(editable_intake)])
    def edit_draft(intake_id: str, body: Draft) -> dict[str, Any]:
        try:
            state = intake_flow.update_draft(deps.settings, intake_id, body)
        except intake_flow.IntakeStateError as error:
            raise HTTPException(409, str(error)) from error
        return _intake_view(state)

    @app.post(
        "/api/intakes/{intake_id}/confirm", status_code=202, dependencies=[Depends(editable_intake)]
    )
    def confirm_intake(intake_id: str, body: ConfirmIn, request: Request) -> dict[str, Any]:
        user = request.state.user

        def prepare(scenario: dict[str, Any], run_id: str, attach: Callable[[Path], None]) -> None:
            prepare_run(RunIn(scenario=scenario, **body.model_dump()), run_id, attach, user)

        try:
            run_id = intake_flow.confirm(deps.settings, intake_id, prepare, services.enqueue)
        except (intake_flow.IntakeStateError, IntakeError) as error:
            raise HTTPException(409, str(error)) from error
        except (OSError, RedisError, intake_flow.IntakeQueueError) as error:
            raise HTTPException(503, "确认暂未完成，请重试同一份整理单。") from error
        job = RunFiles(_run_dir(services, run_id)).load()
        return {"id": run_id, "status": job["status"], "estimate": job.get("estimate"),
                "intake": intake_id}  # fmt: skip

    @app.get("/api/length-scale")
    def length_scale() -> dict[str, Any]:
        config = deps.config
        return scale_view(read_json(deps.settings.length_ruler), config.length, config.figures)

    @app.get("/api/runs/{run_id}/download")
    def download(request: Request, run_dir: Path = read_run) -> Response:
        filename = RunFiles(run_dir).load().get("filename")
        word = run_dir / "交付" / str(filename)
        if not filename or not word.is_file():
            raise HTTPException(404, "这轮还没有交付 Word。")
        # 版本指纹 = 修改时间 + 大小：文件没变就回 304，浏览器用缓存；重新出件后指纹变，必然重新下载
        stat = word.stat()
        tag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
        if request.headers.get("if-none-match") == tag:
            return Response(status_code=304, headers=headers)
        return FileResponse(word, media_type=_DOCX, filename=word.name, headers=headers)

    @app.get("/api/runs/{run_id}/figures/{slot}")
    def figure(slot: str, run_dir: Path = read_run) -> FileResponse:
        """一张已生成的图（运行中生成一张就能取一张）；权限同任务可见性。"""
        if not re.fullmatch(r"[\w-]{1,24}", slot):
            raise HTTPException(404, "没有这个图位。")
        folder = run_dir / "workspace/project/素材库/AI生图"
        record = folder / f"fig{slot}.json"
        name = str(read_json(record).get("filename") or "") if record.is_file() else ""
        path = folder / name
        if not name or path.parent != folder or not path.is_file():
            raise HTTPException(404, "这张图还没生成。")
        return FileResponse(path, headers={"Cache-Control": "no-store"})

    @app.get("/api/runs/{run_id}/diagnosis", dependencies=[Depends(require_admin)])
    def diagnosis(run_dir: Path = read_run) -> dict[str, str]:
        """运行诊断报告（稿次、退改原因、篇幅对照）：内部复盘用，只给管理员看。"""
        report = run_dir / "诊断" / "运行诊断.md"
        if not report.is_file():
            raise HTTPException(404, "这轮还没有诊断报告。")
        return {"markdown": report.read_text(encoding="utf-8")}

    if (deps.settings.web_dist / "index.html").is_file():
        # 网页（P7，React）：先 cd frontend && npm run build；路由用 #/…，不需要服务端回退
        app.mount("/", StaticFiles(directory=deps.settings.web_dist, html=True), name="web")
    return app


def create_default_app() -> FastAPI:
    """按本机配置组装（Redis 事件总线 + Redis 中间人）。给 uvicorn --factory 用。"""
    from presales.service.bus import RedisBus  # noqa: PLC0415
    from presales.service.worker import (  # noqa: PLC0415
        default_deps,
        enqueuer,
        intake_enqueuer,
        redis_broker,
        settings_and_client,
    )

    settings, client = settings_and_client()
    observability.configure(settings, "presales-api")
    deps = default_deps(settings, client)
    broker = redis_broker(settings)
    return create_app(Services(deps, RedisBus(client), enqueuer(broker), intake_enqueuer(broker)))
