"""把运行目录同步进账本数据库：第一次是导入，之后是刷新。

运行目录（.runtime/projects/<编号>/）里的文件仍是流水线的工作现场；数据库是查询和对比用的账本。
读取的文件：status.json（运行信息、事件）、诊断/诊断.json（小节、篇幅）、
workspace/logs/context-ledger.jsonl（模型调用）、workspace/logs/cassette.jsonl（请求哈希）、
评分/评分.json（评分）。缺哪个就跳过哪部分。

全部产物（Word、图、草稿、诊断与评分报告、日志）同时放进对象存储，见 artifact_files。

编号规则：
- 目录名是新编号（RUN-日期-ULID）就直接用；
- 目录名是 V0.0.1 的 24 位旧编号，就由旧编号确定性地算出新编号，并记进 legacy_id。

刷新规则：运行字段整体覆盖；事件、小节、模型调用、产物按文件重建；
评分只追加（同一份评分文件不会重复记，重评分会多一行）。阶段记录（run_stages）由编排器写，同步不碰。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from presales.domain.pricing import TokenPrice, call_cost
from presales.domain.run_id import is_legacy_id, is_run_dir_name, is_run_id, new_run_id
from presales.settings import Settings
from presales.storage.context_store import sync_context
from presales.storage.ledger_db import (
    Artifact,
    Event,
    ModelCall,
    Run,
    Score,
    SectionDraft,
    make_engine,
    make_sessions,
)
from presales.storage.node_outputs import sync_outputs
from presales.storage.object_store import ObjectStore, open_store

_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_REBUILT = (Event, SectionDraft, Artifact)


class NotARunDirError(ValueError):
    """目录不是一个运行目录。"""


@dataclass(frozen=True)
class SyncResult:
    """一次同步的结果。created=False 表示刷新了已有记录。"""

    run_id: str
    dir_name: str
    created: bool
    counts: dict[str, int]


def legacy_run_id(legacy_id: str, created: datetime) -> str:
    """由旧编号和创建时间算出确定的新编号。

    Args:
        legacy_id: 24 位十六进制旧编号。
        created: 运行创建时间（带时区）。

    Returns:
        RUN-日期-ULID 编号，随机部分取自旧编号的哈希，所以同一个旧运行永远得到同一个编号。
    """
    randomness = hashlib.sha256(legacy_id.encode()).digest()[:10]
    return new_run_id(created, randomness)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text()) if path.is_file() else None


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _time(text: str | None, fallback: datetime) -> datetime:
    return datetime.fromisoformat(text) if text else fallback


def _int(text: str | None) -> int | None:
    digits = (text or "").replace(",", "")
    return int(digits) if digits.isdigit() else None


def _scale(diagnosis: dict[str, Any] | None) -> tuple[int | None, int | None]:
    """从诊断的篇幅量尺取（正文汉字，表数）。"""
    metrics = ((diagnosis or {}).get("scale") or {}).get("metrics") or {}
    chars = _int((metrics.get("正文汉字") or {}).get("实测"))
    parts = ((metrics.get("段:图:表") or {}).get("实测") or "").split(":")
    return chars, (_int(parts[2]) if len(parts) == 3 else None)  # noqa: PLR2004


def _fill_run(run: Run, status: dict[str, Any], diagnosis: Any) -> None:
    chars, tables = _scale(diagnosis)
    finished = (diagnosis or {}).get("finished")
    run.journal_version = status.get("journal_version")
    run.scenario = status.get("name") or "未命名"
    run.customer = status.get("customer")
    run.owner = status.get("owner")
    run.status = status.get("status") or "unknown"
    run.writer_model = status.get("writer")
    run.reviewer_model = status.get("reviewer")
    run.length_target = status.get("length") or (diagnosis or {}).get("length_target")
    run.figure_mode = status.get("figure_mode")
    run.body_chars = chars
    run.figure_count = status.get("figure_count")
    run.table_count = tables
    run.experiment = status.get("experiment") or run.experiment
    run.parent_run_id = status.get("parent_run") or run.parent_run_id
    run.git_commit = status.get("git_commit") or run.git_commit
    run.config_hash = status.get("config_hash") or run.config_hash
    run.brief_sha256 = hashlib.sha256(status.get("brief", "").encode()).hexdigest()
    run.created_at = datetime.fromisoformat(status["created"])
    run.finished_at = datetime.fromisoformat(finished) if finished else run.finished_at


def _calls(run_id: str, logs: Path, created: datetime, price: TokenPrice | None) -> list[ModelCall]:
    shas: dict[str, str] = {}
    for row in _read_jsonl(logs / "cassette.jsonl"):
        if row.get("request_sha"):
            shas.setdefault(row["label"], row["request_sha"])
    calls = []
    for row in _read_jsonl(logs / "context-ledger.jsonl"):
        tokens = row.get("tokens") or {}
        calls.append(
            ModelCall(
                run_id=run_id,
                at=_time(row.get("time"), created),
                label=row["call"],
                role=row.get("role") or "unknown",
                chapter=row.get("chapter"),
                session=row.get("session"),
                continued=bool(row.get("continued")),
                slots=row.get("slots") or {},
                message_chars=row.get("message_chars") or 0,
                input_tokens=tokens.get("input") or 0,
                output_tokens=tokens.get("output") or 0,
                cache_read_tokens=tokens.get("cache_read") or 0,
                seconds=row.get("seconds"),
                exit_code=row.get("exit"),
                replayed=bool(row.get("replayed")),
                request_sha=row.get("request_sha") or shas.get(row["call"]),
                slot_sha=row.get("slot_sha"),
                cost_estimate=_cost(row, price),
            )
        )
    return calls


def _cost(row: dict[str, Any], price: TokenPrice | None) -> float | None:
    """账本行里记了费用就用它；老账本没记时按价目表补算（回放调用记 0）。"""
    if row.get("cost") is not None:
        return float(row["cost"])
    if row.get("replayed"):
        return 0.0
    return call_cost(price, row.get("tokens") or {}) if price else None


def sync_model_calls(
    session: Session, run_id: str, logs: Path, created: datetime, price: TokenPrice | None
) -> int:
    """覆盖式同步模型调用。暂停的运行可以单独同步费用，不依赖对象存储。"""
    calls = _calls(run_id, logs, created, price)
    session.execute(delete(ModelCall).where(ModelCall.run_id == run_id))
    session.add_all(calls)
    return len(calls)


def _sections(run_id: str, diagnosis: Any) -> list[SectionDraft]:
    return [
        SectionDraft(
            run_id=run_id,
            section=row["section"],
            attempt=row.get("attempts") or 1,
            units=row.get("units"),
            target_chars=row.get("target"),
            actual_chars=row.get("han"),
            passed=bool(row.get("passed")),
            rejections=row.get("rejections") or {},
        )
        for row in (diagnosis or {}).get("sections") or []
    ]


def _new_score(session: Session, run_id: str, path: Path) -> Score | None:
    """评分文件对应的评分行；同一份评分（同时间、同总分）已记过就返回 None。"""
    data = _read_json(path)
    if not data or "total" not in data:
        return None
    at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    total = int(data["total"])
    for old in session.scalars(select(Score).where(Score.run_id == run_id)):
        same_time = old.at.replace(tzinfo=old.at.tzinfo or UTC) == at
        if same_time and old.total == total:
            return None
    detail = data.get("scores") or {}
    return Score(
        run_id=run_id,
        at=at,
        model=data.get("model"),
        total=total,
        points={k: v.get("points") for k, v in detail.items()},
        detail=detail,
        issues=data.get("issues") or [],
        verdict=data.get("state"),
        word_sha256=data.get("word_sha256"),
    )


_WORD_DIR = "交付"
# 每条规则依次是：种类、运行目录里的位置、对象存储前缀模板、要收的文件后缀。
# 前缀按保留期分组：runs/ 长期保留，logs/ 按生命周期规则过期。
_ARTIFACT_RULES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("word", _WORD_DIR, "runs/{id}/交付", (".docx",)),
    ("figure", "workspace/project/素材库/AI生图", "runs/{id}/figures", (".png", ".jpg", ".svg")),
    ("draft", "workspace/project/中间件/已审", "runs/{id}/drafts", (".md",)),
    ("report", "诊断", "runs/{id}/reports/诊断", (".md", ".json")),
    ("report", "评分", "runs/{id}/reports/评分", (".md", ".json")),
    (
        "input",
        "input/attachments",
        "runs/{id}/input/attachments",
        (".md", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls", ".txt"),
    ),
    ("input", "input", "runs/{id}/input", (".json", ".md")),
    ("log", "workspace/logs", "logs/{id}", (".json", ".jsonl")),
    ("log", ".", "logs/{id}", (".json", ".jsonl")),
)
_CONTENT_TYPES = {
    ".docx": _DOCX,
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".md": "text/markdown; charset=utf-8",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".txt": "text/plain; charset=utf-8",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def artifact_files(run_dir: Path, run_id: str) -> list[tuple[str, str, Path]]:
    """运行目录里要进对象存储的文件：(种类, 对象键, 本地路径)。只取各目录第一层。"""
    found = []
    for kind, folder, prefix, suffixes in _ARTIFACT_RULES:
        base = run_dir / folder
        if not base.is_dir():
            continue
        for path in sorted(base.iterdir()):
            if path.is_file() and path.suffix in suffixes:
                found.append((kind, f"{prefix.format(id=run_id)}/{path.name}", path))
    return found


def _artifacts(
    run_id: str, run_dir: Path, store: ObjectStore, previous: dict[str, str]
) -> list[Artifact]:
    """上传全部产物（内容没变的不重传），返回产物登记行。"""
    rows = []
    for kind, key, path in artifact_files(run_dir, run_id):
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if previous.get(key) != digest or not store.exists(key):
            store.put(key, data, _CONTENT_TYPES.get(path.suffix, "application/octet-stream"))
        rows.append(Artifact(run_id=run_id, kind=kind, key=key, sha256=digest, size=len(data)))
    return rows


def _resolve_id(session: Session, name: str, status: dict[str, Any]) -> tuple[str, Run | None]:
    if is_run_id(name):
        return name, session.get(Run, name)
    existing = session.scalar(select(Run).where(Run.legacy_id == name))
    if existing:
        return existing.id, existing
    return legacy_run_id(name, datetime.fromisoformat(status["created"])), None


def sync_run(
    session: Session,
    run_dir: Path,
    store: ObjectStore,
    prices: Mapping[str, TokenPrice] | None = None,
) -> SyncResult:
    """把一个运行目录同步进账本。调用方负责提交事务。

    Args:
        session: 数据库会话。
        run_dir: 运行目录，目录名是新编号或 24 位旧编号。
        store: 对象存储，Word 会放进去。
        prices: 各模型单价；老账本没记费用时用它补算，不给就留空。

    Returns:
        同步结果。

    Raises:
        NotARunDirError: 目录名不对或缺 status.json。
    """
    name = run_dir.name
    status = _read_json(run_dir / "status.json")
    if not is_run_dir_name(name) or not status or "created" not in status:
        raise NotARunDirError(f"不是运行目录：{run_dir}")
    run_id, run = _resolve_id(session, name, status)
    created = run is None
    if run is None:
        run = Run(id=run_id, legacy_id=name if is_legacy_id(name) else None)
        session.add(run)
    diagnosis = _read_json(run_dir / "诊断/诊断.json")
    _fill_run(run, status, diagnosis)
    session.flush()
    previous = {
        a.key: a.sha256 for a in session.scalars(select(Artifact).where(Artifact.run_id == run_id))
    }
    for table in _REBUILT:
        session.execute(delete(table).where(table.run_id == run_id))
    started = run.created_at
    events = [
        Event(
            run_id=run_id,
            at=_time(e.get("time"), started),
            run_seq=e.get("seq") if "writer" in e else None,
            writer=e.get("writer"),
            tag=e.get("label") or "",
            message=e.get("message") or "",
            kind=(e.get("ag") or {}).get("type"),
            data=e.get("ag"),
        )
        for e in status.get("events") or []
    ]
    price = (prices or {}).get(status.get("writer") or "")
    call_count = sync_model_calls(session, run_id, run_dir / "workspace/logs", started, price)
    context_counts = sync_context(session, run_id, run_dir)
    sections = _sections(run_id, diagnosis)
    score = _new_score(session, run_id, run_dir / "评分/评分.json")
    artifacts = _artifacts(run_id, run_dir, store, previous)
    outputs = sync_outputs(session, run_id, run_dir)
    extras = [score] if score is not None else []
    session.add_all([*events, *sections, *extras, *artifacts])
    counts = {
        "events": len(events),
        "model_calls": call_count,
        "sections": len(sections),
        "new_scores": int(score is not None),
        "artifacts": len(artifacts),
        "facts": context_counts["facts"],
        "node_outputs": outputs,
    }
    return SyncResult(run_id, name, created, counts)


def sync_all(
    session: Session,
    projects_dir: Path,
    store: ObjectStore,
    prices: Mapping[str, TokenPrice] | None = None,
) -> list[SyncResult]:
    """同步 projects_dir 下全部运行目录（跳过不像运行的目录）。调用方负责提交事务。"""
    results: list[SyncResult] = []
    if not projects_dir.is_dir():
        return results  # 新环境还没跑过任何运行
    for run_dir in sorted(projects_dir.iterdir()):
        if run_dir.is_dir() and is_run_dir_name(run_dir.name):
            try:
                results.append(sync_run(session, run_dir, store, prices))
            except NotARunDirError:
                continue
    return results


def sync_to_ledger(
    settings: Settings, run_dir: Path, prices: Mapping[str, TokenPrice] | None = None
) -> str:
    """打开数据库同步一个运行并提交。数据库没起来时不抛错，只返回提示。

    流水线、评分、诊断结束后调用：账本是附加记录，不能因为它让一轮运行失败。

    Args:
        settings: 运行配置（连接串、对象存储）。
        run_dir: 运行目录。
        prices: 各模型单价，老账本补算费用用。

    Returns:
        一句给人看的结果说明。
    """
    engine = make_engine(settings.database_url)
    try:
        with make_sessions(engine).begin() as session:
            result = sync_run(session, run_dir, open_store(settings), prices)
    except (SQLAlchemyError, NotARunDirError, OSError) as error:
        return f"账本未同步（{type(error).__name__}）：可稍后执行 presales db import {run_dir.name}"
    finally:
        engine.dispose()
    return f"账本已同步：{result.run_id}"
