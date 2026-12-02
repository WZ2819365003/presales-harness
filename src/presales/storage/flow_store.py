"""容器树的唯一提交入口：Postgres 是权威来源（flow_states + flow_events）。

一次提交在同一个数据库事务里做三件事：锁住这棵树的当前行 → 在副本上应用操作并校验 →
写回新状态并追加一条带 seq 的事件。任何一步失败整个事务回滚，树和事件表都不变。

- 跨进程：Postgres 上 ``SELECT … FOR UPDATE`` 行锁让同一棵树的提交排队；
- 同进程多线程：再加一把按树分的线程锁（SQLite 测试库没有行锁，也靠它）；
- 重复事件：带 ``key`` 的提交，同一个 key 只记一次；操作没带来变化也不记事件。

Redis 只用来唤醒订阅者，丢了不要紧：订阅端按 seq 从这里补。
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from presales.flowtree import core
from presales.storage.ledger_db import FlowEvent, FlowState

Envelope = dict[str, Any]
"""发给订阅者的一条：{"flow": 编号, "seq": 序号, "event": 快照或增量}。"""

_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


def _lock(flow_id: str) -> threading.Lock:
    with _GUARD:
        return _LOCKS.setdefault(flow_id, threading.Lock())


def commit(
    db: sessionmaker,
    flow_id: str,
    build: Callable[[core.State], list[core.Op]],
    *,
    key: str | None = None,
) -> Envelope | None:
    """提交一批改树操作。

    Args:
        db: 会话工厂。
        flow_id: 树的编号。
        build: 拿到当前状态（副本）后给出要做的操作；在锁内调用，看到的就是最新状态。
        key: 来源事件的幂等键；已提交过同一个 key 时什么也不做。

    Returns:
        新事件；没有变化或重复时为 None。

    Raises:
        core.FlowError: 操作不合法（事务回滚，树不变）。
    """
    with _lock(flow_id), db.begin() as session:
        if (
            key is not None
            and session.scalar(
                select(FlowEvent.seq).where(
                    FlowEvent.flow_id == flow_id, FlowEvent.source_key == key
                )
            )
            is not None
        ):
            return None
        row = session.scalar(
            select(FlowState).where(FlowState.flow_id == flow_id).with_for_update()
        )
        state = row.state if row is not None else core.empty()
        new, event = core.apply(state, build(copy.deepcopy(state)))
        if event is None:
            return None
        now = datetime.now().astimezone()
        if row is None:
            row = FlowState(flow_id=flow_id, version=0, state={}, updated_at=now)
            session.add(row)
        row.version, row.state, row.updated_at = new["version"], new, now
        session.add(
            FlowEvent(
                flow_id=flow_id,
                seq=new["version"],
                kind=event["type"],
                body=event,
                source_key=key,
                at=now,
            )  # fmt: skip
        )
    return {"flow": flow_id, "seq": new["version"], "event": event}


def snapshot(db: sessionmaker, flow_id: str) -> Envelope | None:
    """当前整棵树，作为一条快照事件（seq 等于当前版本）；还没有这棵树时为 None。"""
    with db() as session:
        row = session.get(FlowState, flow_id)
        if row is None:
            return None
        return {
            "flow": flow_id,
            "seq": row.version,
            "event": {"type": "STATE_SNAPSHOT", "snapshot": row.state},
        }


def events_after(db: sessionmaker, flow_id: str, seq: int, limit: int = 500) -> list[Envelope]:
    """Seq 之后的事件，按序。"""
    with db() as session:
        rows = session.scalars(
            select(FlowEvent)
            .where(FlowEvent.flow_id == flow_id, FlowEvent.seq > seq)
            .order_by(FlowEvent.seq)
            .limit(limit)
        )
        return [{"flow": flow_id, "seq": r.seq, "event": r.body} for r in rows]
