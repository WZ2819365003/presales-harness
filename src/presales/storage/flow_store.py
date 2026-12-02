"""容器树的唯一提交入口：Postgres 是权威来源（flow_states、flow_events、flow_sources）。

两种写法，都在一个数据库事务里完成，任何一步失败整个事务回滚：

- ``record``：业务发来一条来源事件 → 锁住这棵树 → 按序记进 flow_sources（发件箱）→ 投影成改树操作 →
  写回新树并追加一条带 seq 的树事件。树是来源事件的推导结果，投影出错时来源照记、树标“落后”，
  之后 ``rebuild`` 从第一条来源事件起重算整棵树。
- ``commit``：直接提交改树操作（不经业务事件的工作流，例如模拟流水线）。

加锁：先“没有就插入”这棵树的状态行（并发插入只会成功一个），再 ``SELECT … FOR UPDATE`` 行锁；
查重、分配序号、投影都在锁里，所以同一棵树的提交在 Postgres 上跨进程排队。同进程多线程再加一把线程锁
（SQLite 测试库没有行锁，也靠它）。Redis 只用来唤醒订阅者。
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session, sessionmaker

from presales.flowtree import core
from presales.storage.ledger_db import FlowEvent, FlowSource, FlowState

Envelope = dict[str, Any]
"""发给订阅者的一条：{"flow": 编号, "seq": 序号, "event": 快照或增量}。"""

Projector = Callable[[core.State, Mapping[str, Any], str | None], list[core.Op]]
"""投影：(当前树副本, 来源事件, 执行者) → 改树操作；过期执行者抛 Rejected。"""

_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()
_ERROR_CHARS = 500


class Rejected(Exception):  # noqa: N818 - 这是结论不是故障：来源事件被拒收
    """来源事件来自过期的执行者（已被新的尝试接管），记下但不改树。"""


def _lock(flow_id: str) -> threading.Lock:
    with _GUARD:
        return _LOCKS.setdefault(flow_id, threading.Lock())


def _now() -> datetime:
    return datetime.now().astimezone()


def _row(session: Session, flow_id: str, *, create: bool) -> FlowState | None:
    """锁住这棵树的状态行；create 时没有就先建（并发建只会成功一个，其余等锁后读到它）。"""
    if create:
        values = {"flow_id": flow_id, "version": 0, "state": core.empty(), "updated_at": _now(),
                  "source_seq": 0}  # fmt: skip
        dialect = session.get_bind().dialect.name
        insert = (postgresql if dialect == "postgresql" else sqlite).insert
        session.execute(insert(FlowState).values(**values).on_conflict_do_nothing())
    return session.scalar(select(FlowState).where(FlowState.flow_id == flow_id).with_for_update())


def _write(session: Session, row: FlowState, new: core.State, event: dict[str, Any]) -> Envelope:
    now = _now()
    row.version, row.state, row.updated_at = new["version"], new, now
    session.add(FlowEvent(flow_id=row.flow_id, seq=new["version"], kind=event["type"],
                          body=event, at=now))  # fmt: skip
    return {"flow": row.flow_id, "seq": new["version"], "event": event}


def _begin(db: sessionmaker, session: Session | None) -> Any:
    """有外层事务就并进去（终态和业务状态一起提交），没有就自己开一个。"""
    if session is not None:
        from contextlib import nullcontext

        return nullcontext(session)
    return db.begin()


def record(  # noqa: PLR0913 - 来源事件的各要素都要显式给出
    db: sessionmaker,
    flow_id: str,
    source: Mapping[str, Any],
    project: Projector,
    *,
    event_id: str,
    writer: str | None = None,
    create: bool = False,
    settle: bool = False,
    session: Session | None = None,
) -> Envelope | None:
    """收下一条来源事件并投影。

    Args:
        db: 会话工厂。
        flow_id: 树的编号。
        source: 来源事件（售前就是 AG-UI 结构化事件）。
        project: 投影函数。
        event_id: 来源事件的唯一编号；已收过就什么也不做。
        writer: 执行者（尝试标识）。
        create: 还没有这棵树时是否新建（只有建基线的事件为 True；历史运行不会被半路建树）。
        settle: 树落后时是否趁这条事件尝试整棵重建（阶段边界、终态事件用）。
        session: 外层事务；给出时并入它一起提交。

    Returns:
        新的树事件；没有变化、重复或还没有这棵树时为 None。
    """
    with _lock(flow_id), _begin(db, session) as s:
        row = _row(s, flow_id, create=create)
        if row is None:
            return None
        if (
            s.scalar(
                select(FlowSource.id).where(
                    FlowSource.flow_id == flow_id, FlowSource.event_id == event_id
                )
            )
            is not None
        ):
            return None
        row.source_seq += 1
        src = FlowSource(
            flow_id=flow_id,
            src_seq=row.source_seq,
            event_id=event_id,
            writer=writer,
            body=dict(source),
            outcome="pending",
            at=_now(),
        )
        s.add(src)
        state = row.state
        if state.get("sync", {}).get("status") == "behind":
            s.flush()
            return _rebuild_locked(s, row, project) if settle else None
        try:
            ops = project(copy.deepcopy(state), source, writer)
            new, event = core.apply(state, ops)
            src.outcome = "applied" if event else "unchanged"
        except Rejected as error:
            src.outcome, src.error = "rejected", str(error)[:_ERROR_CHARS]
            return None
        except Exception as error:  # noqa: BLE001 - 投影出错不能丢来源：记下、树标落后，等重建
            src.outcome, src.error = "failed", f"{type(error).__name__}: {error}"[:_ERROR_CHARS]
            new, event = core.apply(state, [core.sync("behind", at=row.source_seq,
                                                      error=src.error)])  # fmt: skip
        return _write(s, row, new, event) if event else None


def rebuild(db: sessionmaker, flow_id: str, project: Projector) -> Envelope | None:
    """从第一条来源事件起重算整棵树（跳过被拒收的）。成功就发一张新快照，失败保持“落后”。"""
    with _lock(flow_id), db.begin() as s:
        row = _row(s, flow_id, create=False)
        return None if row is None else _rebuild_locked(s, row, project)


def _rebuild_locked(s: Session, row: FlowState, project: Projector) -> Envelope | None:
    sources = s.scalars(
        select(FlowSource)
        .where(FlowSource.flow_id == row.flow_id, FlowSource.outcome != "rejected")
        .order_by(FlowSource.src_seq)
    ).all()  # fmt: skip
    state = core.empty()
    outcomes: list[tuple[FlowSource, str, str | None]] = []
    for src in sources:
        try:
            ops = project(copy.deepcopy(state), src.body, src.writer)
            state, event = core.apply(state, ops)
            outcomes.append((src, "applied" if event else "unchanged", None))
        except Rejected as error:
            outcomes.append((src, "rejected", str(error)[:_ERROR_CHARS]))
        except Exception as error:  # noqa: BLE001 - 仍然算不出：保持落后，记下原因
            src.error = f"{type(error).__name__}: {error}"[:_ERROR_CHARS]
            return None
    for src, outcome, error in outcomes:
        src.outcome, src.error = outcome, error
    state["version"] = row.version + 1
    state.pop("sync", None)
    return _write(s, row, state, {"type": "STATE_SNAPSHOT", "snapshot": state})


def commit(
    db: sessionmaker,
    flow_id: str,
    build: Callable[[core.State], list[core.Op]],
    *,
    key: str | None = None,
) -> Envelope | None:
    """直接提交一批改树操作（不经业务来源事件的工作流用）。

    Args:
        db: 会话工厂。
        flow_id: 树的编号（没有就新建）。
        build: 拿到当前状态（副本）后给出要做的操作；在锁内调用，看到的就是最新状态。
        key: 幂等键；已提交过同一个 key 时什么也不做（无变化的提交也会记住这个 key）。

    Raises:
        core.FlowError: 操作不合法（事务回滚，树不变）。
    """

    def project(
        state: core.State, _source: Mapping[str, Any], _writer: str | None
    ) -> list[core.Op]:
        return build(state)

    if key is None:
        import uuid

        key = uuid.uuid4().hex
    with _lock(flow_id), db.begin() as s:
        row = _row(s, flow_id, create=True)
        assert row is not None  # noqa: S101 - create=True 后必然存在
        if (
            s.scalar(
                select(FlowSource.id).where(
                    FlowSource.flow_id == flow_id, FlowSource.event_id == key
                )
            )
            is not None
        ):
            return None
        new, event = core.apply(row.state, project(copy.deepcopy(row.state), {}, None))
        row.source_seq += 1
        s.add(FlowSource(flow_id=flow_id, src_seq=row.source_seq, event_id=key, writer=None,
                         body={"direct": True}, outcome="applied" if event else "unchanged",
                         at=_now()))  # fmt: skip
        return _write(s, row, new, event) if event else None


def snapshot(db: sessionmaker, flow_id: str) -> Envelope | None:
    """当前整棵树，作为一条快照事件（seq 等于当前版本）；还没有这棵树时为 None。"""
    with db() as session:
        row = session.get(FlowState, flow_id)
        if row is None or row.version == 0:
            return None
        return {
            "flow": flow_id,
            "seq": row.version,
            "event": {"type": "STATE_SNAPSHOT", "snapshot": row.state},
        }


def events_after(db: sessionmaker, flow_id: str, seq: int, limit: int = 500) -> list[Envelope]:
    """Seq 之后的树事件，按序。"""
    with db() as session:
        rows = session.scalars(
            select(FlowEvent)
            .where(FlowEvent.flow_id == flow_id, FlowEvent.seq > seq)
            .order_by(FlowEvent.seq)
            .limit(limit)
        )
        return [{"flow": flow_id, "seq": r.seq, "event": r.body} for r in rows]


def sources(db: sessionmaker, flow_id: str) -> list[dict[str, Any]]:
    """全部来源事件（排查、验收用）。"""
    with db() as session:
        rows = session.scalars(
            select(FlowSource).where(FlowSource.flow_id == flow_id).order_by(FlowSource.src_seq)
        )
        return [{"src_seq": r.src_seq, "writer": r.writer, "outcome": r.outcome, "error": r.error,
                 "body": r.body} for r in rows]  # fmt: skip
