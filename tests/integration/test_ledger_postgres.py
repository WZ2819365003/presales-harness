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
