"""阶段检查点与运行状态的读写（run_stages、runs.status、events）。

编排器每开始、完成、失败一个阶段都写一行记录；续跑时按记录跳过已完成的阶段。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from presales.storage.ledger_db import Event, Run, RunStage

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


def end_stage(
    session: Session, run_id: str, stage: str, now: datetime, checkpoint: dict[str, Any]
) -> None:
    """标记阶段结束。checkpoint 里有 "error" 时记为失败，否则记为完成。"""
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
            tag=entry["label"],
            message=entry["message"],
            kind=ag.get("type") if ag else None,
            data=ag,
        )
    )
