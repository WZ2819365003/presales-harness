"""上下文存储：一轮运行的资料、原文、事实和每节上下文清单进 PostgreSQL。

PostgreSQL 是唯一的权威来源；运行目录里的 input/facts.json 是快照，录制回放离线时还要用它。
两边内容由哈希对齐：写作阶段读事实时核对快照，不一致直接报错，不会悄悄用错的版本。

来源文件（缺哪个就跳过哪部分，老流程的运行没有这些文件）：
- input/intake.json：提取块（L2 原文）、资料角色、整理时每个文件给到的层；
- input/facts.json：确认时冻结的事实；
- workspace/logs/section-context.json：每节实际注入的事实清单。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from presales.domain.evidence import Evidence, Fact
from presales.storage.ledger_db import ContextManifest, Document, FactRow, SourceBlock

_TABLES = (Document, SourceBlock, FactRow, ContextManifest)


class EvidenceMismatchError(RuntimeError):
    """数据库里的事实和运行目录里的快照对不上。"""


def evidence_sha(evidence: Evidence) -> str:
    """整份事实集的指纹。"""
    return hashlib.sha256(evidence.model_dump_json().encode()).hexdigest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text()) if path.is_file() else None


def _documents(run_id: str, intake: dict[str, Any]) -> list[Document]:
    layers = (intake.get("context") or {}).get("layers") or {}
    by_file: dict[str, list[dict[str, Any]]] = {}
    for block in intake.get("blocks") or []:
        by_file.setdefault(block["file"], []).append(block)
    return [
        Document(
            run_id=run_id,
            file=file,
            role=(intake.get("roles") or {}).get(file) or "其他",
            layer=layers.get(file),
            blocks=len(blocks),
            chars=sum(len(b["text"]) for b in blocks),
        )
        for file, blocks in by_file.items()
    ]


def _blocks(run_id: str, intake: dict[str, Any]) -> list[SourceBlock]:
    return [
        SourceBlock(
            run_id=run_id,
            block_id=b["id"],
            file=b["file"],
            locator=b["locator"],
            kind=b["kind"],
            text=b["text"],
        )
        for b in intake.get("blocks") or []
    ]


def _facts(run_id: str, evidence: Evidence) -> list[FactRow]:
    digest = evidence_sha(evidence)
    return [
        FactRow(
            run_id=run_id,
            fact_id=f.id,
            kind=f.kind,
            text=f.text,
            value=f.value,
            unit=f.unit,
            quote=f.quote,
            sources=list(f.sources),
            confirmed_by_user=f.confirmed_by_user,
            evidence_sha256=digest,
        )
        for f in evidence.facts
    ]


def _manifests(run_id: str, sections: dict[str, Any]) -> list[ContextManifest]:
    return [
        ContextManifest(
            run_id=run_id,
            section=key,
            fact_ids=list(row.get("fact_ids") or []),
            source_ids=list(row.get("source_ids") or []),
            text_sha256=row["sha256"],
            chars=len(row.get("text") or ""),
            shared_sha256=row.get("shared_sha256") or None,
            shared_chars=len(row.get("shared_text") or ""),
        )
        for key, row in sections.items()
    ]


def sync_context(session: Session, run_id: str, run_dir: Path) -> dict[str, int]:
    """把运行目录里的上下文文件同步进数据库（覆盖式重建，可重复执行）。调用方负责提交。

    Returns:
        各表写入的行数。
    """
    for table in _TABLES:
        session.execute(delete(table).where(table.run_id == run_id))
    intake = _read(run_dir / "input/intake.json") or {}
    facts = _read(run_dir / "input/facts.json")
    sections = _read(run_dir / "workspace/logs/section-context.json") or {}
    rows: dict[str, list[Any]] = {
        "documents": _documents(run_id, intake),
        "source_blocks": _blocks(run_id, intake),
        "facts": _facts(run_id, Evidence.model_validate(facts)) if facts else [],
        "context_manifests": _manifests(run_id, sections),
    }
    for items in rows.values():
        session.add_all(items)
    return {name: len(items) for name, items in rows.items()}


def load_evidence(session: Session, run_id: str, snapshot: Path | None = None) -> Evidence | None:
    """从数据库读这一轮的事实；给了快照就核对两边一致。

    Returns:
        事实集；数据库和快照都没有时返回 None（老流程的运行）。

    Raises:
        EvidenceMismatchError: 数据库与快照内容不同。
    """
    rows = session.scalars(
        select(FactRow).where(FactRow.run_id == run_id).order_by(FactRow.fact_id)
    ).all()
    saved = _read(snapshot) if snapshot is not None else None
    if not rows:
        return Evidence.model_validate(saved) if saved else None
    evidence = Evidence(
        facts=tuple(
            Fact(
                id=r.fact_id,
                kind=r.kind,
                text=r.text,
                sources=tuple(r.sources),
                confirmed_by_user=r.confirmed_by_user,
                value=r.value,
                unit=r.unit,
                quote=r.quote,
            )
            for r in rows
        )
    )
    expected = rows[0].evidence_sha256
    if saved is not None and evidence_sha(Evidence.model_validate(saved)) != expected:
        raise EvidenceMismatchError(f"{run_id} 的事实在数据库和快照里不一致，请先重新同步。")
    return evidence


@dataclass(frozen=True)
class ContextReport:
    """一轮的上下文情况：每节主述了哪些事实，哪些事实没有节主述，哪些原文没被任何事实引用。

    每节都能看到本章全部事实，这里的“主述”指分进本节重点清单的那部分。
    """

    sections: dict[str, list[str]]
    chars: dict[str, int]
    unrouted_facts: list[str]
    unused_sources: list[str]


def context_report(session: Session, run_id: str) -> ContextReport:
    """汇总一轮的上下文清单。"""
    manifests = session.scalars(
        select(ContextManifest).where(ContextManifest.run_id == run_id)
    ).all()
    facts = session.scalars(select(FactRow).where(FactRow.run_id == run_id)).all()
    blocks = session.scalars(select(SourceBlock).where(SourceBlock.run_id == run_id)).all()
    routed = {f for m in manifests for f in m.fact_ids}
    cited = {s for f in facts for s in f.sources}
    return ContextReport(
        sections={m.section: list(m.fact_ids) for m in sorted(manifests, key=lambda m: m.section)},
        chars={m.section: m.chars for m in manifests},
        unrouted_facts=sorted(f.fact_id for f in facts if f.fact_id not in routed),
        unused_sources=sorted(b.block_id for b in blocks if b.block_id not in cited),
    )
