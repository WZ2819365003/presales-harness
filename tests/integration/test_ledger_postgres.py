"""真实 PostgreSQL 上跑迁移：建一个临时库 → alembic 升到最新 → 导入 → 对比 → 降级 → 删库。"""

import secrets

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

from presales.settings import PROJECT_ROOT, load_settings
from presales.storage.ledger_db import make_engine, make_sessions
from presales.storage.object_store import LocalObjectStore
from presales.storage.run_queries import compare
from presales.storage.run_sync import sync_run

pytestmark = pytest.mark.integration
TABLES = {
    "runs",
    "run_stages",
    "sections",
    "events",
    "model_calls",
    "artifacts",
    "scores",
    "lessons",
    "flow_states",
    "flow_events",
}


@pytest.fixture
def temp_db_url():
    base = make_url(load_settings().database_url)
    admin = make_engine(base.render_as_string(hide_password=False))
    name = f"presales_test_{secrets.token_hex(4)}"
    try:
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    except OperationalError:
        admin.dispose()
        pytest.skip("PostgreSQL 未启动")
    yield base.set(database=name).render_as_string(hide_password=False)
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def _alembic(url):
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    config.attributes["configure_logger"] = False
    return config


def test_migrate_import_compare_downgrade(temp_db_url, tmp_path):
    from tests.unit.test_run_sync import LEGACY, _write  # 复用造目录的小工具

    command.upgrade(_alembic(temp_db_url), "head")
    engine = make_engine(temp_db_url)
    assert set(inspect(engine).get_table_names()) >= TABLES

    root = tmp_path / LEGACY
    _write(root / "status.json", {"created": "2026-12-01T10:00:00+09:00", "name": "情景",
                                  "status": "ready"})  # fmt: skip
    with make_sessions(engine).begin() as session:
        result = sync_run(session, root, LocalObjectStore(tmp_path / "store"))
    with make_sessions(engine)() as session:
        rows = compare(session, [LEGACY])
    assert [r.run_id for r in rows] == [result.run_id]
    engine.dispose()

    command.downgrade(_alembic(temp_db_url), "base")
    engine = make_engine(temp_db_url)
    assert not TABLES & set(inspect(engine).get_table_names())
    engine.dispose()


def _commit_many(url, worker, count):
    """另一个进程里提交：进程内的线程锁管不到这里，全靠 Postgres 行锁排队。"""
    from presales.flowtree.core import message, note
    from presales.storage import flow_store

    engine = make_engine(url)
    db = make_sessions(engine)
    for i in range(count):
        flow_store.commit(db, "P", lambda s, i=i: [note("n", message("t", f"{worker}-{i}"))])
    engine.dispose()


def test_concurrent_processes_get_contiguous_seq(temp_db_url):
    from concurrent.futures import ProcessPoolExecutor

    from presales.flowtree.core import declare
    from presales.storage import flow_store

    command.upgrade(_alembic(temp_db_url), "head")
    engine = make_engine(temp_db_url)
    db = make_sessions(engine)
    flow_store.commit(db, "P", lambda s: [declare("n", "N")])
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(_commit_many, [temp_db_url] * 4, range(4), [25] * 4))
    events = flow_store.events_after(db, "P", 0, limit=1000)
    assert [e["seq"] for e in events] == list(range(1, 102))
    bases = [e["event"]["base"] for e in events[1:]]
    assert bases == list(range(1, 101)), "每条增量都基于前一个版本，没有基于旧树的覆盖"
    assert flow_store.snapshot(db, "P")["seq"] == 101
    engine.dispose()


def _create_and_send(url, worker):
    """各进程同时第一次写同一棵还不存在的树，并且都发同一个幂等键。"""
    from presales.flowtree.core import declare, message, note
    from presales.storage import flow_store

    engine = make_engine(url)
    db = make_sessions(engine)
    flow_store.commit(db, "NEW", lambda s: [] if s["nodes"] else [declare("n", "N")], key="base")
    flow_store.commit(db, "NEW", lambda s: [note("n", message("t", "同一条"))], key="same")
    flow_store.commit(db, "NEW", lambda s, w=worker: [note("n", message("t", f"{w}"))])
    engine.dispose()


def test_concurrent_first_creation_and_same_key(temp_db_url):
    from concurrent.futures import ProcessPoolExecutor

    from presales.storage import flow_store

    command.upgrade(_alembic(temp_db_url), "head")
    with ProcessPoolExecutor(4) as pool:
        list(pool.map(_create_and_send, [temp_db_url] * 4, range(4)))
    engine = make_engine(temp_db_url)
    db = make_sessions(engine)
    events = flow_store.events_after(db, "NEW", 0, limit=100)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    sources = flow_store.sources(db, "NEW")
    keyed = [s for s in sources if s["body"] == {"direct": True}]
    assert len(sources) == 1 + 1 + 4, "建树一次、同键一次、各自的一次"
    assert len(keyed) == len(sources)
    assert events[0]["event"]["type"] == "STATE_SNAPSHOT"
    engine.dispose()
