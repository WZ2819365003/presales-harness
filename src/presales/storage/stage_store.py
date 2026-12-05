"""阶段检查点与运行状态的读写（run_stages、runs.status、events）。

编排器每开始、完成、失败一个阶段都写一行记录；续跑时按记录跳过已完成的阶段。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from presales.storage.ledger_db import Event, Run, RunStage


class StaleAttemptError(Exception):  # noqa: N818 - 结论不是故障：这次尝试已被接管
    """这次阶段尝试已被新的尝试接管（锁丢了的旧 Worker）：不许再写任何业务状态，应当安静退出。

    故意不继承 RuntimeError：插图、规划等处会捕获 RuntimeError 重试，接管绝不能被当成“再试一次”。
    """


DONE = "done"
RUNNING = "running"
FAILED = "failed"


def stage_states(session: Session, run_id: str) -> dict[str, RunStage]:
    """某轮运行的全部阶段记录，键是阶段名。"""
    rows = session.scalars(select(RunStage).where(RunStage.run_id == run_id))
    return {row.stage: row for row in rows}


def begin_stage(session: Session, run_id: str, stage: str, now: datetime) -> int:
    """标记阶段开始，尝试次数加一。

    Returns:
        这是第几次尝试。
    """
    row = stage_states(session, run_id).get(stage)
    if row is None:
        row = RunStage(run_id=run_id, stage=stage, attempts=0)
        session.add(row)
    row.attempts += 1
    row.status = RUNNING
    row.started_at = now
    row.finished_at = None
    return row.attempts


def fence(session: Session, run_id: str, stage: str, attempt: int) -> None:
    """确认第 attempt 次尝试仍是这个阶段的当前尝试（锁住阶段行，与随后的写入同一事务）。

    Raises:
        StaleAttemptError: 已有更新的尝试开始（run_stages.attempts 变大了）。
    """
    row = session.scalar(
        select(RunStage).where(RunStage.run_id == run_id, RunStage.stage == stage).with_for_update()
    )
    if row is None or row.attempts != attempt:
        current = row.attempts if row is not None else 0
        raise StaleAttemptError(f"{stage} 阶段已由第 {current} 次尝试接管，第 {attempt} 次停止写入")


def end_stage(  # noqa: PLR0913 - 加了一个可选的尝试次数
    session: Session,
    run_id: str,
    stage: str,
    now: datetime,
    checkpoint: dict[str, Any],
    attempt: int | None = None,
) -> None:
    """标记阶段结束。checkpoint 里有 "error" 时记为失败，否则记为完成。

    给出 attempt 时先确认它仍是当前尝试，过期的尝试不能改写阶段记录。
    """
    if attempt is not None:
        fence(session, run_id, stage, attempt)
    row = stage_states(session, run_id)[stage]
    row.status = FAILED if "error" in checkpoint else DONE
    row.finished_at = now
    row.checkpoint = checkpoint


def set_status(session: Session, run_id: str, status: str) -> None:
    """更新运行状态。"""
    run = session.get(Run, run_id)
    if run is not None:
        run.status = status


def add_event(session: Session, run_id: str, at: datetime, entry: dict[str, Any]) -> None:
    """追加一条进度事件。

    entry 是运行目录里的事件：label、message，可选 ag（AG-UI 格式的结构化事件）。
    """
    ag = entry.get("ag")
    session.add(
        Event(
            run_id=run_id,
            at=at,
            run_seq=entry.get("seq") if "writer" in entry else None,
            writer=entry.get("writer"),
            tag=entry["label"],
            message=entry["message"],
            kind=ag.get("type") if ag else None,
            data=ag,
        )
    )
