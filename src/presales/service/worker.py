"""后台 Worker：一条消息推进一轮运行的一个阶段，做完再给自己发下一条。

可靠性靠三件事：
1. 消息处理完才确认；Worker 被杀后，Redis 中间人在心跳超时后把未确认的消息重新投递。
2. 阶段检查点在数据库里：重新投递时跳过已完成的阶段，只重跑没做完的那一段。
3. 每轮运行一把带过期时间的锁：同一轮不会被两个 Worker 同时推进；持锁的 Worker 死了，锁自动过期。

阶段失败不自动重试（真实运行会花钱），记成 failed 等人工 retry；只有“这轮正被别人推进”才稍后重试。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import dramatiq
import redis
from dramatiq.broker import Broker
from dramatiq.message import Message
from dramatiq.middleware import TimeLimitExceeded
from redis.exceptions import LockError

from presales import observability
from presales.config import load_config
from presales.domain.run_id import is_run_dir_name
from presales.llm import local_ark
from presales.pipeline import intake_flow
from presales.pipeline.stages import (
    NewRun,
    RunFiles,
    StageDeps,
    StageFailedError,
    create_run,
    run_next_stage,
)
from presales.provenance import stamp
from presales.service.llm_service import task_conf
from presales.settings import Settings, load_settings
from presales.storage.ledger_db import make_engine, make_sessions
from presales.storage.llm_confs import Vault
from presales.storage.stage_store import StaleAttemptError

QUEUE = "runs"
ACTOR = "advance_run"
INTAKE_QUEUE = "intakes"
INTAKE_ACTOR = "draft_intake"
LOCK_SECONDS = 45
_BUSY_RETRIES = 40
_STAGE_TIME_LIMIT_MS = 3 * 60 * 60 * 1000
_BUSY_BACKOFF_MS = 5_000


class RunBusyError(RuntimeError):
    """这轮运行正被另一个 Worker 推进。"""


class RunLocks(Protocol):
    """每轮运行一把锁。"""

    def hold(self, run_id: str) -> Any:
        """拿锁的上下文管理器；拿不到抛 RunBusyError。"""
        ...


class RedisLocks:
    """Redis 锁：带过期时间，后台线程定期续期；持锁进程死了锁会自动过期。"""

    def __init__(self, client: redis.Redis) -> None:
        """绑定 Redis 客户端。"""
        self._client = client

    @contextmanager
    def hold(self, run_id: str) -> Iterator[None]:
        """拿锁并在持有期间续期。"""
        lock = self._client.lock(
            f"presales:lock:run:{run_id}", timeout=LOCK_SECONDS, thread_local=False
        )
        if not lock.acquire(blocking=False):
            raise RunBusyError(run_id)
        stop = threading.Event()

        def renew() -> None:
            while not stop.wait(LOCK_SECONDS / 3):
                try:
                    lock.reacquire()
                except LockError:
                    observability.log.warning("run_lock_lost", run_id=run_id)
                    return
                except redis.RedisError:
                    observability.log.warning("run_lock_renew_failed", run_id=run_id)

        keeper = threading.Thread(target=renew, daemon=True)
        keeper.start()
        try:
            yield
        finally:
            stop.set()
            keeper.join()
            try:
                lock.release()
            except redis.RedisError as error:
                # 已完成的阶段有检查点，重新投递时从该检查点接着推进。
                raise RunBusyError(run_id) from error


class MemoryLocks:
    """进程内锁，测试用。"""

    def __init__(self) -> None:
        """创建空锁表。"""
        self._held: set[str] = set()
        self._guard = threading.Lock()

    @contextmanager
    def hold(self, run_id: str) -> Iterator[None]:
        """拿锁。"""
        with self._guard:
            if run_id in self._held:
                raise RunBusyError(run_id)
            self._held.add(run_id)
        try:
            yield
        finally:
            with self._guard:
                self._held.discard(run_id)


def _retry_when(retries: int, error: Exception) -> bool:
    return isinstance(error, RunBusyError) and retries < _BUSY_RETRIES


def make_actor(broker: Broker, deps: StageDeps, locks: RunLocks) -> dramatiq.Actor:
    """在指定中间人上声明“推进一轮运行”的任务。"""

    def advance_run(run_id: str) -> None:
        if not is_run_dir_name(run_id):
            return
        run_dir = deps.settings.projects_dir / run_id
        with locks.hold(run_id), local_ark.using_conf(_run_conf(deps, run_dir)):
            try:
                following = run_next_stage(deps, run_id, run_dir)
            except StageFailedError:
                return
            except StaleAttemptError:
                # 锁丢了期间别的 Worker 已接管这一阶段：本次执行作废，确认消息、不再往下推进
                return
            finally:
                observability.clear_run()
        if following is not None:
            actor.send(run_id)

    actor = dramatiq.Actor(
        advance_run,
        broker=broker,
        actor_name=ACTOR,
        queue_name=QUEUE,
        priority=0,
        options={
            "retry_when": _retry_when,
            "min_backoff": _BUSY_BACKOFF_MS,
            "max_backoff": _BUSY_BACKOFF_MS * 6,
            "time_limit": _STAGE_TIME_LIMIT_MS,
        },
    )
    return actor


def _run_conf(deps: StageDeps, run_dir: Path) -> local_ark.PersonalConf | None:
    """这轮发起人当时选的个人 LLM 配置；没选或读不到运行目录就用默认配置。"""
    try:
        job = RunFiles(run_dir).load()
    except (OSError, ValueError):
        return None
    vault = Vault.beside(deps.settings.projects_dir)
    return task_conf(deps.db, vault, job.get("owner"), job.get("llm_conf"))


def make_intake_actor(broker: Broker, deps: StageDeps) -> dramatiq.Actor:
    """声明“整理附件”任务：调用模型把提取块整理成交底草稿。失败记在整理单里，不自动重试。"""

    def draft_intake(intake_id: str, model: dict[str, Any]) -> None:
        cassette = model.get("cassette")
        chosen = intake_flow.IntakeModel(
            writer=model.get("writer") or "doubao",
            cassette=Path(cassette) if cassette else None,
            simulated_reply=model.get("simulated_reply"),
        )
        observability.bind_run(intake_id=intake_id)
        owner, conf_id = model.get("owner"), model.get("llm_conf")
        vault = Vault.beside(deps.settings.projects_dir)
        try:
            with local_ark.using_conf(task_conf(deps.db, vault, owner, conf_id)):
                state = intake_flow.draft(deps.settings, deps.config, intake_id, chosen)
            if model.get("auto_run") and state.get("status") == intake_flow.DRAFTED:
                start_run = enqueuer(broker)

                def prepare(
                    scenario: dict[str, Any], run_id: str, attach: Callable[[Path], None]
                ) -> None:
                    options = {k: v for k, v in (model.get("run_options") or {}).items() if v}
                    new = NewRun({**scenario, **options}, run_id, owner=owner, llm_conf=conf_id)
                    create_run(deps, new, stamp(deps.config), prepare_input=attach)

                intake_flow.adopt_and_confirm(deps.settings, intake_id, prepare, start_run)
        except TimeLimitExceeded:
            intake_flow.fail_drafting(deps.settings, intake_id, "整理超时，请重新整理。")
        finally:
            observability.clear_run()

    return dramatiq.Actor(
        draft_intake,
        broker=broker,
        actor_name=INTAKE_ACTOR,
        queue_name=INTAKE_QUEUE,
        priority=0,
        options={"max_retries": 0, "time_limit": _STAGE_TIME_LIMIT_MS},
    )


def intake_enqueuer(broker: Broker) -> Callable[[str, dict[str, Any]], None]:
    """给 API 用：把“整理附件”放进队列。"""
    broker.declare_queue(INTAKE_QUEUE)

    def enqueue(intake_id: str, model: dict[str, Any]) -> None:
        broker.enqueue(
            Message(
                queue_name=INTAKE_QUEUE, actor_name=INTAKE_ACTOR,
                args=(intake_id, model), kwargs={}, options={},
            )
        )  # fmt: skip

    return enqueue


def enqueuer(broker: Broker) -> Callable[[str], None]:
    """给 API 用的“排队”函数：不声明任务本身，只把消息放进队列。"""
    broker.declare_queue(QUEUE)

    def enqueue(run_id: str) -> None:
        message: Message = Message(
            queue_name=QUEUE, actor_name=ACTOR, args=(run_id,), kwargs={}, options={}
        )
        broker.enqueue(message)

    return enqueue


class RedisDailySpend:
    """当天累计花费，跨 Worker 共享：键按日期分，三天后自动过期。"""

    def __init__(self, client: redis.Redis) -> None:
        """绑定 Redis 客户端。"""
        self._client = client

    def add(self, yuan: float) -> float:
        """累加并返回当天累计。Redis 不可用时只返回这一笔（单轮预算照常生效）。"""
        key = f"presales:spend:{datetime.now().astimezone():%Y%m%d}"
        try:
            total = float(self._client.incrbyfloat(key, yuan))  # pyright: ignore[reportArgumentType]
            self._client.expire(key, 3 * 24 * 3600)
        except redis.RedisError:
            return yuan
        return total


def default_deps(settings: Settings, client: redis.Redis) -> StageDeps:
    """按本机配置组装编排依赖（数据库、事件总线、当天花费计数）。"""
    preview_factory = None
    if settings.probe_enabled:
        from presales.probe.preview import capture_drafts  # noqa: PLC0415

        preview_factory = capture_drafts
    engine = make_engine(settings.database_url)
    db = make_sessions(engine)
    from presales.service.auth import install_key_source  # noqa: PLC0415

    install_key_source(db)
    return StageDeps(
        settings,
        load_config(),
        db,
        daily=RedisDailySpend(client),
        preview_factory=preview_factory,
    )


def redis_broker(settings: Settings) -> Broker:
    """Redis 中间人：心跳 60 秒；每次取消息都顺带检查有没有死掉的 Worker 留下的消息。"""
    from dramatiq.brokers.redis import MAINTENANCE_SCALE, RedisBroker  # noqa: PLC0415

    return RedisBroker(
        url=settings.redis_url,
        namespace="presales",
        heartbeat_timeout=60_000,
        maintenance_chance=MAINTENANCE_SCALE,
    )


def settings_and_client() -> tuple[Settings, redis.Redis]:
    """本机配置与 Redis 客户端。"""
    settings = load_settings()
    return settings, redis.Redis.from_url(settings.redis_url)
