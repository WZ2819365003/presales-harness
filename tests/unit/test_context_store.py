"""上下文存储：资料、原文、事实、每节清单进数据库；以数据库为准、核对快照；调用能对上它看到的上下文。"""

import json
from datetime import datetime

import pytest
from sqlalchemy import func, select

from presales.domain.evidence import Evidence, Fact, compile_sections
from presales.runtime.sessions import _slot_sha
from presales.storage.context_store import (
    EvidenceMismatchError,
    context_report,
    load_evidence,
    sync_context,
)
from presales.storage.ledger_db import (
    Base,
    ContextManifest,
    Document,
    FactRow,
    Run,
    SourceBlock,
    make_engine,
    make_sessions,
)
from presales.storage.object_store import LocalObjectStore
from presales.storage.run_sync import sync_run

RUN_ID = "RUN-20261201-01M8R1V4FGVM5P53V89Y82PSQG"
TOPICS = {"11": "资源现状。空压站总表", "31": "收益测算。迁移电量", "41": "风险。暂停"}
EVIDENCE = Evidence(
    facts=(
        Fact(id="F001", kind="现状", text="空压站已有总表", sources=("S002",)),
        Fact(id="F002", kind="边界", text="平台只读采集", sources=("S003",)),
        Fact(
            id="F003", kind="测算", text="年迁移电量", value=480000, unit="kWh", sources=("S004",)
        ),
    )
)


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))


@pytest.fixture
def run_dir(tmp_path):
    root = tmp_path / RUN_ID
    _write(
        root / "status.json",
        {
            "created": "2026-12-01T10:00:00+09:00",
            "name": "试点",
            "status": "queued",
            "writer": "doubao",
        },
    )
    blocks = [
        {"id": "S001", "file": "文本栏", "locator": "第 1 段", "kind": "text", "text": "虚构情景"},
        {
            "id": "S002",
            "file": "交底.docx",
            "locator": "第 1 段",
            "kind": "text",
            "text": "空压站已有总表",
        },
        {
            "id": "S003",
            "file": "交底.docx",
            "locator": "第 2 段",
            "kind": "text",
            "text": "平台只读采集",
        },
        {
            "id": "S004",
            "file": "参数.xlsx",
            "locator": "工作表",
            "kind": "table",
            "text": "年迁移电量 | 480000 | kWh",
        },
    ]
    _write(
        root / "input/intake.json",
        {
            "blocks": blocks,
            "roles": {"文本栏": "客户交底", "交底.docx": "客户交底", "参数.xlsx": "测算表"},
            "context": {"layers": {"文本栏": "L2", "交底.docx": "L2", "参数.xlsx": "L2"}},
        },
    )
    _write(root / "input/facts.json", json.loads(EVIDENCE.model_dump_json()))
    routed = compile_sections(EVIDENCE, TOPICS)
    _write(
        root / "workspace/logs/section-context.json",
        {k: r.model_dump() for k, r in routed.items()},
    )
    return root


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_sessions(engine)() as s:
        yield s
    engine.dispose()


def _count(session, table):
    return session.scalar(select(func.count()).select_from(table).where(table.run_id == RUN_ID))


def test_sync_fills_context_tables_and_is_idempotent(run_dir, session, tmp_path):
    result = sync_run(session, run_dir, LocalObjectStore(tmp_path / "store"))
    session.commit()
    sync_run(session, run_dir, LocalObjectStore(tmp_path / "store"))
    session.commit()

    assert result.counts["facts"] == 3
    counts = {
        t.__tablename__: _count(session, t)
        for t in (Document, SourceBlock, FactRow, ContextManifest)
    }
    assert counts == {"documents": 3, "source_blocks": 4, "facts": 3, "context_manifests": 3}
    manifest = session.scalar(select(ContextManifest).where(ContextManifest.section == "31"))
    assert manifest.shared_sha256 and manifest.shared_chars > manifest.chars, "两个槽位都记下了"
    doc = session.scalar(select(Document).where(Document.file == "参数.xlsx"))
    assert (doc.role, doc.layer, doc.blocks) == ("测算表", "L2", 1)


def test_database_is_the_source_and_snapshot_must_agree(run_dir, session, tmp_path):
    session.add(Run(id=RUN_ID, scenario="试点", status="queued", created_at=datetime.now()))
    sync_context(session, RUN_ID, run_dir)
    session.commit()

    assert load_evidence(session, RUN_ID, run_dir / "input/facts.json") == EVIDENCE
    tampered = json.loads(EVIDENCE.model_dump_json())
    tampered["facts"][2]["value"] = 1
    _write(run_dir / "input/facts.json", tampered)
    with pytest.raises(EvidenceMismatchError):
        load_evidence(session, RUN_ID, run_dir / "input/facts.json")


def test_old_runs_without_facts_fall_back_to_snapshot_or_none(tmp_path, session):
    assert load_evidence(session, RUN_ID) is None
    snapshot = tmp_path / "facts.json"
    _write(snapshot, json.loads(EVIDENCE.model_dump_json()))
    assert load_evidence(session, RUN_ID, snapshot) == EVIDENCE


def test_report_finds_unused_facts_and_sources(run_dir, session, tmp_path):
    sync_run(session, run_dir, LocalObjectStore(tmp_path / "store"))
    session.commit()
    report = context_report(session, RUN_ID)
    assert set(report.sections) == {"11", "31", "41"}
    assert "F003" in report.sections["31"] and "F003" not in report.sections["11"]
    assert report.unrouted_facts == ["F002"], "共享边界不进任何主述清单，只在本章全部事实里"
    assert report.unused_sources == ["S001"], "文本栏那段没有被任何事实引用"


def test_a_call_can_be_matched_to_the_context_it_saw():
    routed = compile_sections(EVIDENCE, TOPICS)
    slots = {"_head": "写 31", "小节事实": routed["31"].text, "交底": "", "样板": "骨架"}
    sizes = {"小节事实": len(routed["31"].text), "样板": 2}
    seen = _slot_sha(slots, sizes)
    assert seen["小节事实"] == routed["31"].sha256, "账本里的槽位哈希对得上上下文清单"
    assert "交底" not in seen and "_head" not in seen
    assert "样板" in _slot_sha(slots, sizes) and "样板" not in _slot_sha(slots, {"样板": 0})
