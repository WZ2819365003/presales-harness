"""旧运行导入与对比：用内存 SQLite 和手工造的运行目录，不起 Docker、不花钱。"""

import json
import os

import pytest
from sqlalchemy import func, select

from presales.domain.run_id import is_run_id
from presales.storage.ledger_db import Base, ModelCall, Run, Score, make_engine, make_sessions
from presales.storage.object_store import LocalObjectStore
from presales.storage.run_queries import RunNotFoundError, compare, fetch_artifacts, find_run
from presales.storage.run_sync import NotARunDirError, sync_all, sync_run

LEGACY = "0123456789abcdef01234567"  # pragma: allowlist secret


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, list):
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in data) + "\n")
    elif isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(json.dumps(data, ensure_ascii=False))


@pytest.fixture
def run_dir(tmp_path):
    root = tmp_path / "projects" / LEGACY
    _write(root / "status.json", {
        "id": LEGACY, "created": "2026-12-01T14:39:34+09:00", "name": "测试情景",
        "customer": "测试客户", "status": "ready", "writer": "doubao", "reviewer": "doubao",
        "length": 20000, "figure_mode": "cache-first", "brief": "交底", "figure_count": 13,
        "filename": "方案.docx",
        "events": [{"label": "建档", "message": "启动", "time": "2026-12-01T14:39:34+09:00"}],
    })  # fmt: skip
    _write(root / "诊断/诊断.json", {
        "finished": "2026-12-01T14:48:14+09:00", "length_target": 20000,
        "scale": {"metrics": {"正文汉字": {"实测": "19,700"}, "段:图:表": {"实测": "183:13:22"}}},
        "sections": [{"section": "11", "attempts": 2, "rejections": {"篇幅建议": 1},
                      "passed": True, "units": 4, "target": 2412, "han": 2201}],
    })  # fmt: skip
    logs = root / "workspace/logs"
    _write(logs / "context-ledger.jsonl", [
        {"time": "2026-12-01T14:40:17+09:00", "call": "规划-1", "role": "planner",
         "chapter": "plan", "session": "ses_a", "continued": False, "slots": {"标题": 10},
         "message_chars": 11, "tokens": {"input": 100, "output": 20, "cache_read": 0},
         "seconds": 1.5, "exit": 0, "replayed": False},
        {"time": "2026-12-01T14:40:54+09:00", "call": "材料-11-1", "role": "writer",
         "chapter": "1", "session": "ses_b", "slots": {}, "message_chars": 5,
         "tokens": {"input": 300, "output": 50, "cache_read": 200}},
    ])  # fmt: skip
    _write(logs / "cassette.jsonl", [{"label": "规划-1", "request_sha": "ab" * 32}])
    _write(root / "评分/评分.json", {
        "total": 87, "state": "人工复审后可对外", "model": "m", "word_sha256": "cd" * 32,
        "scores": {"facts": {"points": 24}, "writing": {"points": 4}}, "issues": [{"x": 1}],
    })  # fmt: skip
    _write(root / "交付/方案.docx", b"fake-docx")
    return root


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_sessions(engine)() as s:
        yield s
    engine.dispose()


def test_import_fills_every_table_and_stores_word(run_dir, session, tmp_path):
    store = LocalObjectStore(tmp_path / "store")
    result = sync_run(session, run_dir, store)
    session.commit()

    assert result.created
    assert is_run_id(result.run_id)
    assert result.run_id.startswith("RUN-20261201-")
    assert result.counts == {
        "events": 1, "model_calls": 2, "sections": 1, "new_scores": 1, "artifacts": 6, "facts": 0,
        "node_outputs": 10,
    }  # fmt: skip
    run = session.get(Run, result.run_id)
    assert (run.body_chars, run.table_count, run.legacy_id) == (19700, 22, LEGACY)
    planner = session.scalar(select(ModelCall).where(ModelCall.label == "规划-1"))
    assert planner.request_sha == "ab" * 32
    assert store.get(f"runs/{result.run_id}/交付/方案.docx") == b"fake-docx"
    assert sorted(store.list_keys("")) == sorted([
        f"runs/{result.run_id}/交付/方案.docx",
        f"runs/{result.run_id}/reports/诊断/诊断.json",
        f"runs/{result.run_id}/reports/评分/评分.json",
        f"logs/{result.run_id}/context-ledger.jsonl",
        f"logs/{result.run_id}/cassette.jsonl",
        f"logs/{result.run_id}/status.json",
    ])  # fmt: skip


def test_import_is_idempotent_and_id_is_stable(run_dir, session, tmp_path):
    store = LocalObjectStore(tmp_path / "store")
    first = sync_run(session, run_dir, store)
    session.commit()
    again = sync_all(session, run_dir.parent, store)

    assert [(r.run_id, r.created) for r in again] == [(first.run_id, False)]
    assert session.scalar(select(func.count(ModelCall.id))) == 2
    assert session.scalar(select(func.count(Score.id))) == 1, "同一份评分不重复记"


def test_resync_refreshes_status_and_appends_rescore(run_dir, session, tmp_path):
    store = LocalObjectStore(tmp_path / "store")
    first = sync_run(session, run_dir, store)
    session.commit()
    status = json.loads((run_dir / "status.json").read_text())
    status["events"].append({"label": "评分", "message": "重评", "time": None})
    status["git_commit"] = "abc123"
    _write(run_dir / "status.json", status)
    score_file = run_dir / "评分/评分.json"
    rescored = {**json.loads(score_file.read_text()), "total": 90}
    _write(score_file, rescored)
    os.utime(score_file, (2_000_000_000, 2_000_000_000))

    again = sync_run(session, run_dir, store)
    session.commit()

    assert (again.run_id, again.counts["events"], again.counts["new_scores"]) == (
        first.run_id, 2, 1,
    )  # fmt: skip
    assert session.get(Run, first.run_id).git_commit == "abc123"
    assert compare(session, [LEGACY])[0].total == 90, "对比取最新一次评分"


def test_new_style_run_dir_keeps_its_own_id(run_dir, session, tmp_path):
    new_id = "RUN-20261201-01M8R1V4FGVM5P53V89Y82PSQG"
    target = run_dir.parent / new_id
    run_dir.rename(target)

    result = sync_run(session, target, LocalObjectStore(tmp_path / "store"))

    assert (result.run_id, session.get(Run, new_id).legacy_id) == (new_id, None)


def test_import_rejects_non_run_dir(tmp_path, session):
    (tmp_path / "not-a-run").mkdir()
    with pytest.raises(NotARunDirError):
        sync_run(session, tmp_path / "not-a-run", LocalObjectStore(tmp_path / "s"))


def test_compare_sums_usage_and_takes_latest_score(run_dir, session, tmp_path):
    result = sync_run(session, run_dir, LocalObjectStore(tmp_path / "store"))
    session.commit()

    by_suffix = compare(session, [result.run_id[-8:]])
    by_legacy = compare(session, [LEGACY])
    assert compare(session, [LEGACY[:8]]) == by_legacy, "旧编号可以只写开头"

    assert by_suffix == by_legacy
    row = by_suffix[0]
    assert (row.total, row.points["facts"], row.calls) == (87, 24, 2)
    assert (row.input_tokens, row.output_tokens, row.cache_read_tokens) == (400, 70, 200)
    assert compare(session, []) == by_suffix


def test_find_run_reports_unknown_reference(session):
    with pytest.raises(RunNotFoundError, match="db import"):
        find_run(session, "nothing-here")


def test_fetch_restores_all_artifacts_by_id_and_reports_expired(run_dir, session, tmp_path):
    store = LocalObjectStore(tmp_path / "store")
    result = sync_run(session, run_dir, store)
    session.commit()
    store.delete(f"logs/{result.run_id}/cassette.jsonl")  # 模拟：日志已过保留期被删

    fetched = fetch_artifacts(session, store, result.run_id[-8:], tmp_path / "out")

    names = sorted(p.relative_to(tmp_path / "out").as_posix() for p in fetched.saved)
    assert names == sorted([
        "交付/方案.docx", "reports/诊断/诊断.json", "reports/评分/评分.json",
        "logs/context-ledger.jsonl", "logs/status.json",
    ])  # fmt: skip
    assert fetched.missing == [f"logs/{result.run_id}/cassette.jsonl"]
    assert (tmp_path / "out/交付/方案.docx").read_bytes() == b"fake-docx"


def test_unchanged_artifacts_are_not_uploaded_again(run_dir, session, tmp_path):
    store = LocalObjectStore(tmp_path / "store")
    sync_run(session, run_dir, store)
    session.commit()
    puts = []
    original = store.put
    store.put = lambda key, data, content_type="": puts.append(key) or original(key, data)

    sync_run(session, run_dir, store)

    assert puts == [], "内容没变的产物不重传"


def test_sync_all_on_a_fresh_environment_is_a_no_op(tmp_path, session):
    assert sync_all(session, tmp_path / "还没有", LocalObjectStore(tmp_path / "store")) == []
