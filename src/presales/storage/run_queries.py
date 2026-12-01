"""账本查询：找运行、对比多轮运行。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from presales.storage.ledger_db import Artifact, ModelCall, Run, Score
from presales.storage.object_store import ObjectNotFoundError, ObjectStore, check_key

SCORE_DIMENSIONS = ("facts", "decision", "delivery", "finance", "visuals", "writing")


class RunNotFoundError(LookupError):
    """找不到运行。"""


@dataclass(frozen=True)
class CompareRow:
    """对比表的一行：一轮运行的得分、篇幅、图表数、调用量。"""

    run_id: str
    legacy_id: str | None
    scenario: str
    writer_model: str | None
    length_target: int | None
    body_chars: int | None
    figure_count: int | None
    table_count: int | None
    total: int | None
    points: dict[str, Any] = field(default_factory=dict)
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_yuan: float | None = None


def find_run(session: Session, ref: str) -> Run:
    """按新编号、旧编号、新编号末尾片段或旧编号开头片段（至少 6 位）找运行。

    Raises:
        RunNotFoundError: 找不到，或片段匹配到多轮运行。
    """
    exact = session.scalar(select(Run).where(or_(Run.id == ref, Run.legacy_id == ref)))
    if exact:
        return exact
    min_suffix = 6
    if len(ref) >= min_suffix:
        matches = session.scalars(
            select(Run).where(or_(Run.id.endswith(ref.upper()), Run.legacy_id.startswith(ref)))
        ).all()
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise RunNotFoundError(f"编号片段 {ref} 匹配到 {len(matches)} 轮运行，请写长一点")
    raise RunNotFoundError(f"账本里没有运行 {ref}（旧运行先执行 presales db import）")


def compare(session: Session, refs: list[str], experiment: str | None = None) -> list[CompareRow]:
    """对比多轮运行。refs 为空且未指定 experiment 时，对比最近 10 轮。

    Args:
        session: 数据库会话。
        refs: 运行编号（新、旧或片段）。
        experiment: 实验标签，指定时把同标签运行一并纳入。

    Returns:
        按创建时间排序的对比行。
    """
    runs = {run.id: run for run in (find_run(session, ref) for ref in refs)}
    if experiment:
        runs.update(
            {r.id: r for r in session.scalars(select(Run).where(Run.experiment == experiment))}
        )
    if not refs and not experiment:
        latest = session.scalars(select(Run).order_by(Run.created_at.desc()).limit(10))
        runs = {r.id: r for r in latest}
    rows = []
    for run in sorted(runs.values(), key=lambda r: r.created_at):
        score = session.scalars(
            select(Score).where(Score.run_id == run.id).order_by(Score.at.desc()).limit(1)
        ).first()
        usage = session.execute(
            select(
                func.count(ModelCall.id),
                func.coalesce(func.sum(ModelCall.input_tokens), 0),
                func.coalesce(func.sum(ModelCall.output_tokens), 0),
                func.coalesce(func.sum(ModelCall.cache_read_tokens), 0),
                func.sum(ModelCall.cost_estimate),
            ).where(ModelCall.run_id == run.id)
        ).one()
        cost = usage[4]
        rows.append(
            CompareRow(
                run_id=run.id,
                legacy_id=run.legacy_id,
                scenario=run.scenario,
                writer_model=run.writer_model,
                length_target=run.length_target,
                body_chars=run.body_chars,
                figure_count=run.figure_count,
                table_count=run.table_count,
                total=score.total if score else None,
                points=dict(score.points) if score else {},
                calls=usage[0],
                input_tokens=usage[1],
                output_tokens=usage[2],
                cache_read_tokens=usage[3],
                cost_yuan=None if cost is None else round(float(cost), 2),
            )
        )
    return rows


@dataclass(frozen=True)
class Fetched:
    """按编号取回产物的结果。"""

    run_id: str
    saved: list[Path]
    missing: list[str]


def _local_name(run_id: str, key: str) -> str:
    """对象键去掉编号前缀：runs/{编号}/X → X；logs/{编号}/X → logs/X。"""
    for prefix, replacement in ((f"runs/{run_id}/", ""), (f"logs/{run_id}/", "logs/")):
        if key.startswith(prefix):
            return replacement + key[len(prefix) :]
    return key


def fetch_artifacts(session: Session, store: ObjectStore, ref: str, dest: Path) -> Fetched:
    """一个编号取齐全部产物，按原目录结构写进 dest。已过期（被生命周期删掉）的记为缺失。

    Raises:
        RunNotFoundError: 账本里没有这轮。
    """
    run = find_run(session, ref)
    keys = session.scalars(select(Artifact.key).where(Artifact.run_id == run.id)).all()
    root = dest.resolve()
    saved, missing = [], []
    for key in sorted(keys):
        target = (root / check_key(_local_name(run.id, key))).resolve()
        if not target.is_relative_to(root):
            missing.append(key)
            continue
        try:
            data = store.get(key)
        except ObjectNotFoundError:
            missing.append(key)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        saved.append(target)
    return Fetched(run.id, saved, missing)


@dataclass(frozen=True)
class TextUsage:
    """一轮真实运行的文字用量（不含回放、不含生图），用来推历史单价。"""

    run_id: str
    body_chars: int
    input_tokens: int
    cache_read_tokens: int
    output_tokens: int


def text_usage_history(session: Session, writer: str, limit: int = 20) -> list[TextUsage]:
    """同一写作模型最近几轮真实运行的文字用量。"""
    runs = session.scalars(
        select(Run)
        .where(Run.writer_model == writer, Run.body_chars.is_not(None))
        .order_by(Run.created_at.desc())
        .limit(limit)
    ).all()
    rows = []
    for run in runs:
        usage = session.execute(
            select(
                func.coalesce(func.sum(ModelCall.input_tokens), 0),
                func.coalesce(func.sum(ModelCall.cache_read_tokens), 0),
                func.coalesce(func.sum(ModelCall.output_tokens), 0),
            ).where(
                ModelCall.run_id == run.id,
                ModelCall.replayed.is_(False),
                ModelCall.role != "image",
            )
        ).one()
        if usage[2] > 0 and run.body_chars:
            rows.append(TextUsage(run.id, run.body_chars, usage[0], usage[1], usage[2]))
    return rows
