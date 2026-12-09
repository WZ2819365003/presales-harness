"""阶段化编排：一轮运行 = 写作 → 发布 → 诊断，每个阶段结束都留检查点。

- 每次只执行“第一个还没完成的阶段”，执行完告诉调用方下一个阶段是什么。
  队列 Worker 就靠这个一段一段往前推；Worker 中途被杀，重新投递后从未完成的阶段接着跑。
- 写作阶段的产出（项目配置、锁定参数、带图位的正文、图片登记）存进
  workspace/logs/checkpoint-write.json，发布阶段只读这个文件，不需要模型。
- 运行可以带 replay（录制回放）：写作阶段用录制代替真实模型，配图用占位图，不花钱。

本模块只做编排，不改写作时的上下文拼装（会话、槽位、预算都沿用 materials 与 runtime）。
"""

from __future__ import annotations

import itertools
import statistics
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import sessionmaker

from presales import observability
from presales.agents import (
    calc_planner,
    corrections,
    editor,
    library,
    outliner,
    planner,
    viking_shelf,
    web_refs,
)
from presales.agents.context import RunContext
from presales.config import AppConfig, token_prices
from presales.domain import length as length_rules
from presales.domain import pricing as pricing_rules
from presales.domain import run_events as ag
from presales.domain.evidence import CUSTOMER_TEXT
from presales.domain.pricing import TokenPrice
from presales.gates import sections as sections_gate
from presales.llm import mini_bridge, openviking
from presales.llm.gateway import StreamObserver, serve_gateway
from presales.llm.local_ark import known_keys, load_local_ark
from presales.pipeline import materials, revision
from presales.publish import assemble
from presales.report import diagnose
from presales.runtime import opencode, replay, sessions
from presales.runtime.budget import (
    BudgetExceededError,
    BudgetMeter,
    DailySpend,
    Limits,
    MemoryDailySpend,
)
from presales.scenario import edits as edit_rules
from presales.scenario import outline as outlines
from presales.settings import Settings
from presales.storage import stage_store
from presales.storage.context_store import load_evidence, sync_context
from presales.storage.files import read_json, write_json
from presales.storage.lessons_store import LessonsStore
from presales.storage.node_outputs import sync_outputs
from presales.storage.object_store import open_store
from presales.storage.run_queries import text_usage_history
from presales.storage.run_sync import sync_model_calls, sync_run

STAGES = ("write", "publish", "diagnose")
BUDGET_HALTED = "budget_halted"
OUTLINE_REVIEW = "outline_review"
EDIT_REVIEW = "edit_review"
STAGE_STATUS = {"write": "writing", "publish": "publishing", "diagnose": "diagnosing"}
QUEUED, DELIVERED, FAILED = "queued", "delivered", "failed"
TERMINAL = (DELIVERED, FAILED, BUDGET_HALTED, OUTLINE_REVIEW, EDIT_REVIEW)
CONTEXT_MODES = ("auto", "library", "full", "openviking")
"""资料用法：auto 资料超过整理上限才建资料库；library 总建；full 不建，整份客户原文。"""
RETRYABLE = (FAILED, BUDGET_HALTED, OUTLINE_REVIEW, EDIT_REVIEW)
END_LABEL = "结束"
REPLAY_CASSETTE = "replay-cassette.jsonl"
_CHECKPOINT = "logs/checkpoint-write.json"
_FILE_LOCKS: dict[str, threading.RLock] = {}
_FILE_LOCKS_GUARD = threading.Lock()


class StageFailedError(RuntimeError):
    """阶段失败，已记录到运行状态和阶段检查点，等人工 retry。"""


def _now() -> datetime:
    return datetime.now().astimezone()


class RunFiles:
    """运行目录里的 status.json：同一进程内多线程写入时加锁，写入是原子替换。"""

    def __init__(self, run_dir: Path) -> None:
        """绑定运行目录。"""
        self.run_dir = run_dir
        self.path = run_dir / "status.json"
        with _FILE_LOCKS_GUARD:
            self._lock = _FILE_LOCKS.setdefault(str(run_dir), threading.RLock())

    @property
    def work(self) -> Path:
        """流水线工作目录。"""
        return self.run_dir / "workspace"

    def load(self) -> dict[str, Any]:
        """读取运行状态。"""
        return read_json(self.path)

    def update(self, **fields: Any) -> dict[str, Any]:
        """改几个字段并保存，返回改后的状态。值为 None 的字段会被删掉。"""
        with self._lock:
            job = self.load()
            for key, value in fields.items():
                if value is None:
                    job.pop(key, None)
                else:
                    job[key] = value
            write_json(self.path, job)
            return job

    def append_event(
        self,
        label: str,
        message: str,
        detail: str = "",
        ag: dict[str, Any] | None = None,
        *,
        writer: str | None = None,
    ) -> dict[str, Any]:
        """追加事件并返回它（带顺序号 seq，从 0 开始）。ag 是结构化事件，补上毫秒时间戳。"""
        with self._lock:
            job = self.load()
            now = _now()
            entry: dict[str, Any] = {
                "label": label,
                "message": message,
                "time": now.isoformat(),
                "writer": writer,
            }
            if detail:
                entry["detail"] = detail[:10000]
            if ag:
                entry["ag"] = {**ag, "timestamp": int(now.timestamp() * 1000)}
            entry["seq"] = len(job["events"])
            job["events"].append(entry)
            write_json(self.path, job)
            return entry


@dataclass(frozen=True)
class StageDeps:
    """编排需要的外部依赖。"""

    settings: Settings
    config: AppConfig
    db: sessionmaker
    daily: DailySpend = field(default_factory=MemoryDailySpend)
    preview_factory: Callable[[Path, str | None], AbstractContextManager[StreamObserver]] | None = (
        None
    )
    """可选的正文流观察器，由启动入口装配。"""


@dataclass(frozen=True)
class _Run:
    """正在执行的一轮。"""

    run_id: str
    files: RunFiles
    deps: StageDeps
    attempt: str | None = None
    """执行者标识（如 write#2）：本阶段这次尝试发出的事件都带上它，过期执行者的事件不会改树。"""

    def _held(self) -> tuple[str, int] | None:
        if not self.attempt:
            return None
        stage, _, number = self.attempt.partition("#")
        return stage, int(number)

    def fence(self, session: Any = None) -> None:
        """确认本次尝试仍是当前尝试；锁丢了的旧 Worker 在这里停下，不再写任何业务状态。

        Raises:
            stage_store.StaleAttemptError: 已被新的尝试接管。
        """
        held = self._held()
        if held is None:
            return
        if session is not None:
            stage_store.fence(session, self.run_id, *held)
            return
        with self.deps.db.begin() as own:
            stage_store.fence(own, self.run_id, *held)

    def event(
        self, label: str, message: str, detail: str = "", *, ag: dict[str, Any] | None = None
    ) -> None:
        self._record(label, message, detail, ag)

    def _record(
        self,
        label: str,
        message: str,
        detail: str,
        ag: dict[str, Any] | None,
        status: str | None = None,
    ) -> None:
        # 同一运行按归档序号提交；接管校验和业务写入共享阶段锁。
        with self.files._lock, self.deps.db.begin() as session:
            self.fence(session)
            entry = self.files.append_event(label, message, detail, ag, writer=self.attempt)
            stage_store.add_event(session, self.run_id, _now(), entry)
            if status is not None:
                stage_store.set_status(session, self.run_id, status)

    def terminal(
        self, status: str, label: str, message: str, *, ag: dict[str, Any], **fields: Any
    ) -> None:
        """业务状态和结束事件一起提交，读端随后可独立补算。"""
        self._record(label, message, "", ag, status)
        self.files.update(status=status, **fields)

    def set_status(self, status: str, **fields: Any) -> None:
        self.fence()
        self.files.update(status=status, **fields)
        with self.deps.db.begin() as session:
            self.fence(session)
            stage_store.set_status(session, self.run_id, status)

    def paths(self, job: dict[str, Any]) -> materials.Paths:
        paths = materials.paths_from(self.deps.settings)
        if job.get("replay") is None:
            return paths
        # 回放不读写真实经验库，避免录制数据污染跨运行经验
        return materials.Paths(
            paths.engine, paths.ruler, paths.image_cache, self.files.run_dir / "lessons.json"
        )


@contextmanager
def _writer_pool(
    run: _Run,
    job: dict[str, Any],
    *,
    use_library: bool = False,
    organizing: bool = False,
    viking: openviking.Viking | None = None,
) -> Iterator[tuple[Any, Any]]:
    """写作用的会话池：回放时查录制，真实运行时起网关和 OpenCode。

    use_library 时多留整理资料库的会话，写作代理可以只读 资料库/；
    给了 viking 时写作代理通过 MCP 只读检索 OpenViking（密钥只进 OpenCode 进程环境）。

    Yields:
        (会话池, 生图函数或 None)。
    """
    work, config = run.files.work, run.deps.config
    cap = outlines.MAX_CHAPTERS + materials.PLANNER_SESSIONS
    if use_library or organizing:
        cap += library.MAX_SESSIONS
    readers = frozenset({"writer"}) if use_library or viking is not None else frozenset()
    meter = _meter(run, job)

    def announce(row: dict[str, Any]) -> None:
        tokens = row.get("tokens") or {}
        run.event(
            "调用",
            f"{row.get('call')} 完成，{row.get('seconds') or 0} 秒，"
            f"输入 {tokens.get('input', 0)} / 缓存 {tokens.get('cache_read', 0)} / "
            f"输出 {tokens.get('output', 0)} token",
            ag=ag.model_call(row),
        )

    ledger = sessions.Ledger(work, meter, on_record=announce)
    if job.get("replay") is not None:
        rows = replay.load(run.files.run_dir / REPLAY_CASSETTE)
        pool = replay.ReplaySessions(work, ledger, cap, config.context, rows)
        pool.nearest = bool(job["replay"].get("nearest", True))
        pool.read_agents = readers
        yield pool, None
        return
    local_ark = load_local_ark() if job["writer"] == "doubao" else None
    factory = run.deps.preview_factory
    monitor = (
        observability.optional_observer(lambda: factory(run.files.run_dir, run.attempt))
        if factory
        else nullcontext()
    )
    with monitor as streams, serve_gateway(local_ark=local_ark, streams=streams) as gateway:
        route = opencode.ModelRoute(gateway.url, gateway.token)
        agents = materials.agents(use_library=use_library, viking=viking is not None)
        mcp = openviking.mcp_config(viking) if viking is not None else None
        config_path = opencode.write_config(work, route, job["writer"], agents, mcp)
        extra = {openviking.KEY_ENV: viking.key} if viking is not None else None
        env = opencode.server_env(work, config_path, route, extra)
        with opencode.OpencodeServer(run.deps.settings.opencode_binary, work, env) as server:
            pool = sessions.ChapterSessions(server, work, ledger, cap, config.context)
            if streams is not None:
                pool.watch_draft = streams.bind
            pool.read_agents = readers
            image_ark = load_local_ark("image") if local_ark else None
            generator = image_ark.generate_image if image_ark else mini_bridge.generate_image
            yield pool, _metered(generator, ledger, meter)


def _meter(run: _Run, job: dict[str, Any]) -> BudgetMeter:
    """这一轮的计费表：按写作模型取单价，已花的从账本累加（续跑不重复计）。"""
    pricing, budget = run.deps.config.pricing, run.deps.config.budget
    model = pricing.models[job["writer"]]
    price = TokenPrice(model.input, model.cache_read, model.output)
    limits = Limits(float(job.get("budget_yuan") or budget.per_run_yuan), budget.per_day_yuan)
    spent = sessions.Ledger(run.files.work).spent()
    return BudgetMeter((price, pricing.image_yuan), limits, run.deps.daily, spent)


def _metered(generator: Any, ledger: sessions.Ledger, meter: BudgetMeter) -> Any:
    """给生图函数套上记账：每生成一张记一行（role=image）。缓存命中不经过这里。

    - 发起前先按单价占住预算，放不下就不发起（并发的图互相计入，不会一起越过上限）；
    - 已经生成的图一定交还给调用方（随后存进素材库和缓存）：即使记账这一笔正好越过上限，
      钱已经花了，图不能丢；越过上限后，下一张图在占位时就会停下。
    - 调用编号接着账本里已有的生图条数往下编，续跑不会和上一次尝试重名。
    """
    counter = itertools.count(ledger.count(role="image") + 1)

    def generate(prompt: str) -> tuple[bytes, dict[str, Any]]:
        price = meter.image_price
        meter.reserve(price)
        started = time.time()
        try:
            data, meta = generator(prompt)
        finally:
            meter.release(price)
        try:
            ledger.record(
                call=f"生图-{next(counter)}", role="image", chapter=None, session=None,
                continued=False, slots={}, message_chars=len(prompt), tokens={}, tools=[],
                seconds=round(time.time() - started, 1), exit=0, replayed=False, cost=price,
            )  # fmt: skip
        except BudgetExceededError:
            observability.log.warning("budget_crossed_by_paid_image")
        return data, meta

    return generate


def _web_ask(run: _Run, job: Mapping[str, Any]) -> Any:
    """大纲后补公开参考用的联网搜索，每次调用按写作模型单价记账。

    回放、没配豆包、或本轮关掉（job["web_refs"] 为 False）时返回 None。
    """
    if job.get("replay") is not None or job["writer"] != "doubao" or not job.get("web_refs", True):
        return None
    try:
        ark = load_local_ark()
    except ValueError:
        return None
    if ark is None:
        return None
    work = run.files.work
    meter = _meter(run, dict(job))
    ledger = sessions.Ledger(work, meter)
    counter = itertools.count(ledger.count(role="web") + 1)
    lock = threading.Lock()

    def ask(prompt: str) -> Mapping[str, Any]:
        started = time.time()
        answer = ark.web_answer(prompt, max_keyword=4)
        usage = answer.get("usage") or {}
        tokens = {"input": int(usage.get("input_tokens") or 0),
                  "output": int(usage.get("output_tokens") or 0)}  # fmt: skip
        with lock:
            number = next(counter)
        try:
            ledger.record(
                call=f"联网补充-{number}", role="web", chapter=None, session=None,
                continued=False, slots={}, message_chars=len(prompt), tokens=tokens, tools=[],
                seconds=round(time.time() - started, 1), exit=0, replayed=False,
            )  # fmt: skip
        except BudgetExceededError:
            observability.log.warning("budget_crossed_by_web_search")
        return answer

    return ask


def _stage_write(run: _Run) -> dict[str, Any]:
    job = run.files.load()
    work, config = run.files.work, run.deps.config
    paths = run.paths(job)
    store = LessonsStore(paths.lessons, config.lessons)
    # 事实以数据库为准；运行目录里的 facts.json 是快照，两边对不上就报错
    with run.deps.db() as session:
        evidence = load_evidence(session, run.run_id, run.files.run_dir / "input/facts.json")
    original = run.files.run_dir / "input" / CUSTOMER_TEXT
    customer_text = original.read_text() if evidence is not None and original.is_file() else None
    blocks = library.load_blocks(run.files.run_dir / "input") if evidence is not None else []
    mode = job.get("context_mode") or "auto"
    use_library = library.wanted(mode, blocks, config.intake.max_context_chars)
    viking = None
    if mode == "openviking" and blocks:
        viking = openviking.load_viking()
        if viking is None:
            raise RuntimeError(
                "资料用法是 openviking，但本机 .env 没有 OPENVIKING_URL / OPENVIKING_API_KEY。"
            )
    # 资料不多、不建资料库时，也从原文列具体要求交给规划（可按轮关掉做对照）
    list_requirements = bool(blocks) and not use_library and job.get("requirements", True)
    with _writer_pool(
        run, job, use_library=use_library, organizing=use_library or list_requirements,
        viking=viking,
    ) as (pool, generator):  # fmt: skip
        ctx = RunContext(
            work, job, _saving_event(run), pool, config, paths.engine,
            image_generator=generator, evidence=evidence, customer_text=customer_text,
            web_ask=_web_ask(run, job),
        )  # fmt: skip
        roles = (
            read_json(run.files.run_dir / "input/intake.json").get("roles") or {} if blocks else {}
        )
        cases = [f for f, role in roles.items() if role == "历史案例"]
        write_json(work / sections_gate.OTHER_CUSTOMERS, sections_gate.case_customer_names(cases))
        if use_library:
            ctx.library = library.build(ctx, blocks, roles)
            ctx.requirements = ctx.library.requirements
        elif list_requirements:
            ctx.requirements = library.extract_requirements(ctx, blocks, roles)
        if (use_library or list_requirements) and blocks:
            corrections.find(ctx, blocks, roles)
        if viking is not None:
            files = viking_shelf.source_files(run.files.run_dir / "input")
            ctx.library = viking_shelf.build(ctx, viking, run.run_id, files)
        # 先定大纲（含 Auto 选档），再按大纲建项目、取材
        shelf = getattr(ctx, "library", None)
        brief = shelf.planner_brief() if shelf is not None else customer_text or job["brief"]
        asks = [str(row.get("text") or "") for row in ctx.requirements or []]
        chosen = outliner.make_outline(ctx, brief, [a for a in asks if a])
        if job.get("edit"):
            chosen = _edit(run, ctx, chosen, job)
        _apply_tier(run, job, chosen.tier)
        # 大纲定了测算项和缺口：联网补公开参考（单价、系数、客户点名要的行业资料），再取参
        refs = web_refs.search(ctx, chosen, brief, [a for a in asks if a], ctx.web_ask)
        ctx.web_refs = web_refs.text(refs or {})
        answer = calc_planner.plan(ctx, chosen, refs)
        calc = None
        if answer is not None:
            source = customer_text or str(job.get("brief") or "")
            source = calc_planner.with_notes(source, job)  # 历次测算意见也算出处
            calc = {"rows": chosen.calc, "answer": answer, "source": source,
                    "reference": ctx.web_refs}  # fmt: skip
        prepared = materials.prepare(work, job, run.event, paths.engine, chosen.chapters, calc)
        if (job.get("edit") or {}).get("calc_added"):  # 本轮改了测算：核对意见落到了参数上
            record = prepared.project_config.get("测算") or {}
            cited = calc_planner.cited(record, calc_planner.calc_notes(job)[-1])
            run.event(
                "测算",
                f"本次测算意见已落到参数：{'、'.join(cited)}"
                if cited
                else "注意：没有参数引用本次测算意见，修改可能没有生效，请核对测算章",
            )
        written = materials.write_all(ctx, store, paths, prepared)
    write_json(
        work / _CHECKPOINT,
        {
            "project_config": prepared.project_config,
            "locked": prepared.locked,
            "sections": written.sections,
            "figures": written.figures,
        },
    )
    return {"file": f"workspace/{_CHECKPOINT}", "sections": len(written.sections)}


def _stage_publish(run: _Run) -> dict[str, Any]:
    job = run.files.load()
    work = run.files.work
    saved = read_json(work / _CHECKPOINT)
    parts = assemble.Assembly(
        saved["project_config"], saved["locked"], saved["sections"], saved["figures"]
    )
    approved = assemble.finalize(work, job, parts, run.event)
    result = assemble.publish(
        work, saved["project_config"], approved, saved["figures"], run.event,
        tier=job.get("tier_planned"),
    )  # fmt: skip
    # 下载接口靠 status.json 里的文件名：先写好，再宣布“Word 可下载”
    run.files.update(**result)
    run.event(
        "交付",
        f"Word 已放入 交付/{result['filename']}",
        ag=ag.custom("delivered", {"filename": result["filename"],
                                   "figures": result["figure_count"]}),
    )  # fmt: skip
    paths = run.paths(job)
    materials.learn(LessonsStore(paths.lessons, run.deps.config.lessons), work, run.event)
    return {"word": f"交付/{result['filename']}", "figures": result["figure_count"]}


def _stage_diagnose(run: _Run) -> dict[str, Any]:
    report = diagnose.write(run.files.run_dir, run.deps.config.diagnose.shingle_chars)
    return {"report": str(report.relative_to(run.files.run_dir))}


_STAGE_FUNCS: dict[str, Callable[[_Run], dict[str, Any]]] = {
    "write": _stage_write,
    "publish": _stage_publish,
    "diagnose": _stage_diagnose,
}


def _redact(message: str) -> str:
    for key in known_keys():
        message = message.replace(key, "[密钥已隐藏]")
    return message


def pending_stages(deps: StageDeps, run_id: str) -> list[str]:
    """还没完成的阶段，按执行顺序。"""
    with deps.db() as session:
        states = stage_store.stage_states(session, run_id)
    return [s for s in STAGES if s not in states or states[s].status != stage_store.DONE]


def run_next_stage(deps: StageDeps, run_id: str, run_dir: Path) -> str | None:
    """执行第一个未完成的阶段。

    Args:
        deps: 外部依赖。
        run_id: 运行编号。
        run_dir: 运行目录。

    Returns:
        下一个要执行的阶段名；全部完成时返回 None。

    Raises:
        StageFailedError: 阶段失败（已记录状态、事件和检查点）。
    """
    pending = pending_stages(deps, run_id)
    run = _Run(run_id, RunFiles(run_dir), deps)
    if run.files.load()["status"] in TERMINAL:
        return None
    if not pending:
        # 全部阶段已完成但收尾被打断（如 Worker 恰好在收尾时被杀）：补做收尾
        _finish(run, run_dir)
        return None
    stage = pending[0]
    with deps.db.begin() as session:
        attempt = stage_store.begin_stage(session, run_id, stage, _now())
    if run.files.load()["status"] == QUEUED:
        # 新开的或续跑重新排队的一轮：在 AG-UI 里各算一次运行
        run.event("开始", "运行开始。", ag=ag.run_started(run_id))
    run.set_status(STAGE_STATUS[stage], error=None)
    run = replace(run, attempt=f"{stage}#{attempt}")
    run.event(
        "阶段",
        f"开始{stage}阶段（第 {attempt} 次）",
        ag=ag.step_started(ag.STAGE + stage, attempt=attempt),
    )
    observability.bind_run(run_id=run_id, stage=stage, attempt=attempt)
    observability.log.info("stage_started")
    started = time.time()
    attributes = {"presales.run_id": run_id, "presales.stage": stage, "presales.attempt": attempt}
    try:
        with observability.tracer.start_as_current_span(f"stage {stage}", attributes=attributes):
            checkpoint = _STAGE_FUNCS[stage](run)
    except stage_store.StaleAttemptError:
        # 已被新的尝试接管：什么都不写（不记失败、不改状态），交给 Worker 安静退出
        observability.log.warning("stale_attempt_stopped", stage=stage, attempt=attempt)
        raise
    except materials.OutlineReviewError as error:  # 大纲确认闸、改稿修改单：停下等用户确认
        message, status = error.message, error.status
        with deps.db.begin() as session:
            stage_store.end_stage(
                session, run_id, stage, _now(), {"error": message, status: True}, attempt
            )
        _sync_paused_calls(run)
        run.terminal(
            status, END_LABEL, message,
            ag=ag.run_error(message, status), error=message, retry_phase=stage,
        )  # fmt: skip
        raise StageFailedError(message) from error
    except BudgetExceededError as error:
        message = str(error)
        observability.log.warning("budget_halted", reason=message)
        with deps.db.begin() as session:
            stage_store.end_stage(
                session, run_id, stage, _now(), {"error": message, "budget": True}, attempt
            )
        _sync_paused_calls(run)
        run.event("预算", f"{message}；已停在{stage}阶段。", message)
        run.terminal(
            BUDGET_HALTED, END_LABEL, "运行因预算暂停：提高预算后 retry 会从检查点接着跑。",
            ag=ag.run_error(message, "budget"), error=message, retry_phase=stage,
        )  # fmt: skip
        raise StageFailedError(message) from error
    except Exception as error:  # noqa: BLE001 - 任何失败都要落进检查点，再交给人工续跑
        message = _redact(str(error) or type(error).__name__)[:6600]
        observability.log.error("stage_failed", error=message[:500])
        with deps.db.begin() as session:
            stage_store.end_stage(session, run_id, stage, _now(), {"error": message}, attempt)
        _sync_paused_calls(run)
        run.event("失败", f"{stage}阶段失败，可从检查点续跑。", message)
        run.terminal(
            FAILED, END_LABEL, "运行暂停：修好原因后 retry 会从这个阶段接着跑。",
            ag=ag.run_error(message, stage), error=message, retry_phase=stage,
        )  # fmt: skip
        raise StageFailedError(message) from error
    with deps.db.begin() as session:
        stage_store.end_stage(session, run_id, stage, _now(), checkpoint, attempt)
    spent = sessions.Ledger(run.files.work).spent()
    observability.log.info("stage_finished", seconds=round(time.time() - started, 1), spent=spent)
    run.event("阶段", f"{stage}阶段完成", ag=ag.step_finished(ag.STAGE + stage, attempt=attempt))
    _sync_outputs(run)
    if len(pending) > 1:
        return pending[1]
    _finish(run, run_dir)
    return None


_SAVE_AFTER = ("wave.done",)


def _saving_event(run: _Run) -> Callable[..., None]:
    """写作阶段的事件：每批小节定稿后顺手把节点结果存一次，详情页不必等整段写完。"""

    def event(
        label: str, message: str, detail: str = "", *, ag: dict[str, Any] | None = None
    ) -> None:
        run.event(label, message, detail, ag=ag)
        if ag and ag.get("name") in _SAVE_AFTER:
            _sync_outputs(run)

    return event


def _sync_outputs(run: _Run) -> None:
    """阶段结束把各节点最终原文写进账本，工作台 Tab 2 直接从库里读。失败不影响出件。"""
    try:
        with run.deps.db.begin() as session:
            sync_outputs(session, run.run_id, run.files.run_dir)
    except Exception:  # noqa: BLE001 - 账本是附加记录，收尾同步会再补
        observability.log.error("node_outputs_sync_failed", run_id=run.run_id)


def _sync_paused_calls(run: _Run) -> None:
    """暂停时同步本地调用账本，供 compare 比较失败轮次的费用。"""
    job = run.files.load()
    price = token_prices(run.deps.config).get(job["writer"])
    try:
        with run.deps.db.begin() as session:
            sync_model_calls(
                session, run.run_id, run.files.work / "logs",
                datetime.fromisoformat(job["created"]), price,
            )  # fmt: skip
            sync_context(session, run.run_id, run.files.run_dir)
    except Exception:  # noqa: BLE001 - 保留原始失败原因和本地账本，后续同步仍可补录
        observability.log.error("paused_calls_sync_failed", run_id=run.run_id)


def _finish(run: _Run, run_dir: Path) -> None:
    """收尾：先把运行目录同步进账本，再标记已交付。顺序不能反：

    状态一旦是 delivered，就不会再有阶段去补同步；所以同步成功之前状态必须还不是 delivered。
    收尾可以重复执行（同步是覆盖式的）。
    """
    run.event("收尾", "开始归档：同步运行目录进账本。", ag=ag.step_started("finish"))
    try:
        _register_run(run.deps, run_dir)
    except Exception as error:  # noqa: BLE001 - 失败时允许只续跑收尾
        message = _redact(str(error) or type(error).__name__)[:6600]
        observability.log.error("final_sync_failed", error=message[:500])
        _sync_paused_calls(run)
        run.event("失败", "交付归档失败，可从收尾续跑。", message)
        run.terminal(
            FAILED, END_LABEL, "运行暂停：修好归档问题后可续跑。",
            ag=ag.run_error(message, "finish"), error=message, retry_phase="finish",
        )  # fmt: skip
        raise StageFailedError(message) from error
    job = run.files.load()
    run.terminal(
        DELIVERED, END_LABEL, "运行完成，Word 已交付并已写入账本。",
        ag=ag.run_finished(
            run.run_id,
            filename=job.get("filename"),
            cost=round(sessions.Ledger(run.files.work).spent(), 4),
        ),
        retry_phase=None, error=None,
    )  # fmt: skip


@dataclass(frozen=True)
class ReplaySource:
    """录制来源：录制文件路径，或一个历史运行目录（从它的调用记录还原录制）。"""

    path: Path
    nearest: bool = True


@dataclass(frozen=True)
class NewRun:
    """一轮新运行的入参。scenario 是情景 JSON（名称、客户、交底、测算参数等）。"""

    scenario: dict[str, Any]
    run_id: str
    replay: ReplaySource | None = None
    experiment: str | None = None
    parent_run: str | None = None
    budget_yuan: float | None = None
    owner: str | None = None
    """发起人账号；空 = 命令行或老任务（所有人可见）。"""
    llm_conf: str | None = None
    """发起人当时在用的个人 LLM 配置编号；空 = 默认配置。"""


_TEXT_LIMITS = (
    ("name", 60, "项目名称"),
    ("customer", 100, "客户名称"),
    ("brief", 12000, "客户交底"),
)


def _required_text(scenario: dict[str, Any]) -> dict[str, str]:
    fields = {}
    for key, size, label in _TEXT_LIMITS:
        value = scenario.get(key)
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > size:
            raise materials.InvalidPayloadError(f"{label}须填写，最多 {size} 个字符。")
        fields[key] = value.strip()
    return fields


def estimate_cost(
    deps: StageDeps, writer: str, length: int, figure_mode: str
) -> pricing_rules.Estimate:
    """提交前预估一轮的费用：文字按同模型历史真实运行的每千字中位费用，图按图下限里要新生成的张数。"""
    pricing = deps.config.pricing
    model = pricing.models[writer]
    price = TokenPrice(model.input, model.cache_read, model.output)
    with deps.db() as session:
        history = text_usage_history(session, writer)
    per_kchar = [
        pricing_rules.call_cost(
            price,
            {"input": h.input_tokens, "cache_read": h.cache_read_tokens, "output": h.output_tokens},
        )
        / h.body_chars
        * 1000
        for h in history
    ]
    if per_kchar:
        unit = statistics.median(per_kchar)
        basis = f"按 {len(per_kchar)} 轮 {writer} 真实运行的每千字中位费用 {unit:.3f} 元"
    else:
        unit = pricing.fallback_yuan_per_kchar
        basis = f"没有 {writer} 的历史真实运行，按兜底每千字 {unit:.3f} 元"
    figures = deps.config.figures
    ruler = read_json(deps.settings.length_ruler)
    new_images = 0
    if figure_mode in ("cache-first", "generate"):
        # 付费的图 = 技术图 + 正文插图（规划张数 + 余量，也是生成上限）；测算图本地绘制不花钱
        inline = max(0, length_rules.figure_floor(length, ruler, figures) - figures.fixed)
        inline += figures.inline_extra
        technical = len(figures.technical_slots)
        new_images = technical + inline
        how = "最多" if figure_mode == "cache-first" else "约"
        basis += (
            f"；新生成图{how} {new_images} 张（技术图 {technical} + 正文插图 {inline}）"
            f" × {pricing.image_yuan:.2f} 元"
        )
        if figure_mode == "cache-first":
            basis += "，缓存里已有同提示词的图不再付费"
    if not (model.verified and pricing.image_verified):
        basis += f"（价目表未全部核对，核对日期 {pricing.checked}）"
    return pricing_rules.estimate_run(length, unit, new_images, pricing.image_yuan, basis=basis)


def create_run(
    deps: StageDeps,
    new: NewRun,
    stamp: dict[str, Any],
    *,
    prepare_input: Callable[[Path], None] | None = None,
) -> dict[str, Any]:
    """校验情景、建运行目录、写 status.json、登记进账本，状态为 queued。

    Args:
        deps: 外部依赖。
        new: 新运行入参。
        stamp: 可复现字段（代码版本、配置指纹）。
        prepare_input: 附件确认时先落盘输入；同一预留编号允许恢复未完成的登记。

    Returns:
        运行状态（即 status.json 内容）。

    Raises:
        materials.InvalidPayloadError: 情景不完整或越界。
        FileNotFoundError: 录制来源不存在。
    """
    run_dir = deps.settings.projects_dir / new.run_id
    files = RunFiles(run_dir)
    if prepare_input is not None and files.path.is_file():
        # 输入和初始状态都已落盘，上一次可能只剩账本登记未完成。
        _register_run(deps, run_dir)
        return files.load()
    scenario = dict(new.scenario)
    if new.replay is not None:
        scenario["figure_mode"] = "placeholder"  # 回放不花钱：配图只画占位图
    writer = scenario.get("writer") or "doubao"
    if writer not in ("doubao", "deepseek"):
        raise materials.InvalidPayloadError("写作模型须为 doubao 或 deepseek。")
    context_mode = scenario.get("context_mode") or "auto"
    list_requirements = scenario.get("requirements", True)
    if not isinstance(list_requirements, bool):
        raise materials.InvalidPayloadError("requirements 须为 true 或 false。")
    if context_mode not in CONTEXT_MODES:
        raise materials.InvalidPayloadError("资料用法须为 auto、library 或 full。")
    job: dict[str, Any] = {
        "id": new.run_id,
        "journal_version": 1,
        "created": _now().isoformat(timespec="seconds"),
        "events": [],
        **stamp,
        **_required_text(scenario),
        **materials.validate_payload(scenario, deps.config),
        "chapter": "四章售前决策方案",
        "workflow": "materials",
        "writer": writer,
        "reviewer": writer,
        "context_mode": context_mode,
        "requirements": list_requirements,
        "status": QUEUED,
        "experiment": new.experiment,
        "parent_run": new.parent_run,
        "budget_yuan": new.budget_yuan,
        "owner": new.owner,
        "llm_conf": new.llm_conf,
    }
    run_dir.mkdir(parents=True, mode=0o700, exist_ok=prepare_input is not None)
    if new.replay is not None:
        source = new.replay.path
        rows = replay.load(source) if source.is_file() else replay.from_run_traces(source)
        if not rows:
            raise FileNotFoundError(f"录制来源里没有可回放的调用：{source}")
        replay.save(rows, run_dir / REPLAY_CASSETTE)
        job["replay"] = {"nearest": new.replay.nearest, "source": source.name}
    if new.replay is not None:
        guess = pricing_rules.Estimate(0.0, 0.0, "录制回放：不调用任何模型")
    else:
        guess = estimate_cost(deps, writer, job["length"], job["figure_mode"])
    job["estimate"] = {"yuan": guess.total_yuan, "text": guess.text_yuan,
                       "images": guess.image_yuan, "basis": guess.basis}  # fmt: skip
    if prepare_input is not None:
        prepare_input(run_dir)
    write_json(files.path, {k: v for k, v in job.items() if v is not None})
    _register_run(deps, run_dir)
    return files.load()


_PARENT_ONLY = (
    "id", "created", "events", "status", "error", "retry_phase", "filename", "material_path",
    "figure_count", "minimums", "tier_delivered", "estimate", "edit", "experiment",
)  # fmt: skip
"""只属于上一版这一轮的字段：改稿轮不继承。"""


def create_edit_run(
    deps: StageDeps, parent_id: str, run_id: str, feedback: str, stamp: dict[str, Any]
) -> dict[str, Any]:
    """按修改意见开一轮改稿：复制上一版的运行目录，挂在上一版下面，排队等拟修改单。

    Raises:
        ValueError: 上一版还没交付（没有可改的 Word）。
    """
    parent_dir = deps.settings.projects_dir / parent_id
    parent = RunFiles(parent_dir).load()
    if parent.get("status") != DELIVERED or not parent.get("filename"):
        raise ValueError("只有已交付的版本可以提修改意见。")
    taken = revision.holder(parent_dir)
    if taken and not _released(deps)(taken):  # 省一次拟单：已被确认的版本直接指到那一轮
        raise ValueError(f"这一版已经按修改单 {taken} 在改或改完了；请在那一版上提意见。")
    run_dir = deps.settings.projects_dir / run_id
    revision.copy_parent(parent_dir, run_dir)
    job = {k: v for k, v in parent.items() if k not in _PARENT_ONLY}
    job.update(
        id=run_id,
        created=_now().isoformat(timespec="seconds"),
        events=[],
        status=QUEUED,
        parent_run=parent_id,
        version=int(parent.get("version") or 1) + 1,
        edit={
            "feedback": feedback,
            "history": revision.history(parent),
            "calc_notes": calc_planner.calc_notes(parent),  # 上一版有效的测算意见继续有效
        },
        **stamp,
    )
    write_json(RunFiles(run_dir).path, job)
    _register_run(deps, run_dir)
    return RunFiles(run_dir).load()


def _register_run(deps: StageDeps, run_dir: Path) -> None:
    with deps.db.begin() as session:
        sync_run(session, run_dir, open_store(deps.settings), token_prices(deps.config))


def requeue_failed(  # noqa: PLR0913
    deps: StageDeps,
    run_id: str,
    run_dir: Path,
    budget_yuan: float | None = None,
    feedback: str | None = None,
    dropped: Sequence[str] = (),
) -> dict[str, Any]:
    """把失败、因预算暂停、等大纲确认或等修改单确认的运行重新排队（从未完成的阶段续跑）。

    Args:
        deps: 外部依赖。
        run_id: 运行编号。
        run_dir: 运行目录。
        budget_yuan: 新的单轮预算；因预算暂停的运行要提高它才能接着跑。
        feedback: 对大纲的意见（只在等大纲确认时有用）；空 = 照原大纲开写。
        dropped: 等修改单确认时，用户取消勾选的节号。

    Raises:
        ValueError: 运行不在可续跑的状态，或上一版已被别的修改单改过。
    """
    files = RunFiles(run_dir)
    status = files.load()["status"]
    if status not in RETRYABLE:
        raise ValueError("只有失败、因预算暂停、等大纲或修改单确认的运行可以续跑。")
    run = _Run(run_id, files, deps)
    if status == OUTLINE_REVIEW:
        _confirm_outline(run, (feedback or "").strip())
    if status == EDIT_REVIEW:
        _confirm_edit(run, dropped)
    elif (files.load().get("edit") or {}).get("confirmed"):  # 失败后续跑：这一版可能已被别人接手
        parent = deps.settings.projects_dir / str(files.load()["parent_run"])
        if revision.holder(parent) != run_id:
            raise ValueError(
                "上一版已经按另一份修改单改了，这一轮不能再续跑；请在最新一版上提意见。"
            )
    if budget_yuan is not None:
        files.update(budget_yuan=budget_yuan)
        run.event("预算", f"单轮预算调整为 {budget_yuan:.2f} 元")
    run.set_status(QUEUED, error=None)
    pending = pending_stages(deps, run_id)
    run.event("续跑", f"重新排队，从{pending[0] if pending else '收尾'}阶段继续。")
    return files.load()


def _confirm_outline(run: _Run, feedback: str) -> None:
    """确认大纲。有意见时把原规划挪成“上一版”、丢掉写作检查点，续跑时规划代理按意见改一次。"""
    work = run.files.work
    if feedback:
        for current, previous in (
            ("logs/state-board.json", planner.PREVIOUS_BOARD),
            (outlines.SAVED, outlines.PREVIOUS),
        ):
            if (work / current).is_file():
                (work / current).replace(work / previous)
        (work / materials.WAVE_CHECKPOINT).unlink(missing_ok=True)
        (work / calc_planner.SAVED).unlink(missing_ok=True)
        run.event("大纲", "收到对大纲的意见，续跑时按意见改一次大纲再开写", feedback)
    else:
        run.event("大纲", "大纲已确认，照原大纲开写")
    run.files.update(outline_confirmed=True, outline_feedback=feedback or None)


def _released(deps: StageDeps) -> Callable[[str], bool]:
    """占住上一版的那一轮已经停在失败或预算暂停：别的修改单可以接手这一版。"""

    def check(run_id: str) -> bool:
        path = deps.settings.projects_dir / run_id
        return RunFiles(path).load().get("status") in (FAILED, BUDGET_HALTED)

    return check


def _confirm_edit(run: _Run, dropped: Sequence[str]) -> None:
    """确认修改单：占住上一版（同一版只认一份修改单），记下生效的取消勾选（重复确认以第一次为准）。"""
    job = run.files.load()
    parent = run.deps.settings.projects_dir / str(job["parent_run"])
    plan = read_json(run.files.work / edit_rules.SAVED)
    optional = {i["节"] for i in plan["改动"] if not i.get("必做")}
    chosen = [key for key in dict.fromkeys(dropped) if key in optional]
    if not edit_rules.selected(plan, chosen) and not plan.get("测算") and not plan.get("结构"):
        raise ValueError("全部取消后这份修改单什么都不改；请至少保留一项，或重新提意见。")
    chosen = revision.claim(parent, run.run_id, chosen, _released(run.deps))  # 先核对，再占位
    edit = {**job["edit"], "confirmed": True, "dropped": chosen}
    run.files.update(edit=edit)
    note = f"，取消 {len(dropped)} 项" if dropped else ""
    run.event("改稿", f"修改单已确认{note}，开始改稿")


def _edit(
    run: _Run, ctx: RunContext, chosen: outlines.Outline, job: dict[str, Any]
) -> outlines.Outline:
    """改稿轮：没确认就拟修改单并停下等确认；确认了就把修改单落到工作目录，返回（可能调整过的）大纲。"""
    edit, work = job["edit"], run.files.work
    saved = read_json(work / revision.WAVES) if (work / revision.WAVES).is_file() else {}
    plan_session = (saved.get("sessions") or {}).get(planner.PLAN_SESSION)
    if plan_session:  # 在上一版的规划会话里接着问：客户资料、大纲都在缓存里
        ctx.sessions.sessions.setdefault(planner.PLAN_SESSION, plan_session)
        sent = (saved.get("sent") or {}).get(planner.PLAN_SESSION) or []
        ctx.sessions.sent.setdefault(planner.PLAN_SESSION, set(sent))
    if not edit.get("confirmed"):
        cards = saved.get("cards") or {}
        editor.plan(ctx, chosen, cards, edit["feedback"], edit.get("history") or [])
        raise materials.EditReviewError(materials.EditReviewError.message)
    plan = read_json(work / edit_rules.SAVED)
    parent_work = run.deps.settings.projects_dir / str(job["parent_run"]) / "workspace"
    items = revision.apply(work, parent_work, plan, edit.get("dropped") or [])
    if plan.get("测算"):
        if not edit.get("calc_added"):  # 本轮意见原话追加在最后（覆盖更早的）；续跑不重复追加
            notes = [*calc_planner.calc_notes(job), edit["feedback"]]  # 用原话，不用 AI 的转述
            edit = {**edit, "calc_notes": notes, "calc_added": True}
            run.files.update(edit=edit)
        job["edit"] = edit  # 取参按意见重取（ctx.job 就是这个 job）
    run.event("改稿", f"按修改单改 {len(items)} 节：{'、'.join(i['节'] for i in items) or '无'}")
    return outlines.load(work) or chosen


def _apply_tier(run: _Run, job: dict[str, Any], tier: str) -> None:
    """大纲定下的档位（Auto 时由 AI 选）决定篇幅目标；用户自己给了篇幅就不动。"""
    if job.get("tier_planned") == tier:
        return
    job["tier_planned"] = tier
    if not job.get("length_given"):
        job["length"] = length_rules.tier_target(tier, run.deps.config.length)
    run.files.update(tier_planned=tier, length=job["length"])
