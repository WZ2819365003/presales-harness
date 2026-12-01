"""中间件连通性测试。需要先 docker compose up -d；中间件没起来时自动跳过。"""

from time import sleep
from uuid import uuid4

import pytest
import redis
from dramatiq import Worker
from dramatiq.brokers.stub import StubBroker
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from tests.support.runs import make_deps, scenario

from presales.domain.run_id import new_run_id
from presales.pipeline import stages
from presales.service import worker
from presales.settings import Settings, StorageKind
from presales.storage.object_store import S3ObjectStore

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings():
    return Settings(storage=StorageKind.S3)


def test_postgres_roundtrip(settings):
    engine = create_engine(settings.database_url, connect_args={"connect_timeout": 3})
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TEMP TABLE probe (n int)"))
            connection.execute(text("INSERT INTO probe VALUES (42)"))
            assert connection.execute(text("SELECT n FROM probe")).scalar_one() == 42
    except OperationalError:
        pytest.skip("PostgreSQL 未启动")
    finally:
        engine.dispose()


def test_redis_roundtrip(settings):
    client = redis.Redis.from_url(settings.redis_url, socket_timeout=3)
    try:
        client.set("presales:test:probe", "ok", ex=10)
    except redis.ConnectionError:
        pytest.skip("Redis 未启动")
    assert client.get("presales:test:probe") == b"ok"
    client.delete("presales:test:probe")


def test_redis_lease_outlives_initial_ttl_and_worker_advances(settings, tmp_path, monkeypatch):
    client = redis.Redis.from_url(settings.redis_url, socket_timeout=3)
    try:
        client.ping()
    except redis.ConnectionError:
        pytest.skip("Redis 未启动")
    monkeypatch.setattr(worker, "LOCK_SECONDS", 0.6)
    deps = make_deps(tmp_path)
    run_id = new_run_id(stages._now(), uuid4().bytes[:10])
    stages.create_run(deps, stages.NewRun(scenario(), run_id), {})
    locks = worker.RedisLocks(client)
    observed = []

    def write(run):
        sleep(0.9)
        with pytest.raises(worker.RunBusyError), locks.hold(run.run_id):
            pytest.fail("初始租期后锁依旧应被原 Worker 持有")
        observed.append(run.run_id)
        return {}

    monkeypatch.setattr(
        stages,
        "_STAGE_FUNCS",
        {"write": write, "publish": lambda run: {}, "diagnose": lambda run: {}},
    )
    broker = StubBroker()
    broker.emit_after("process_boot")
    actor = worker.make_actor(broker, deps, locks)
    executor = Worker(broker, worker_timeout=50)
    executor.start()
    try:
        actor.send(run_id)
        broker.join(worker.QUEUE, timeout=8000, fail_fast=True)
        executor.join()
        assert observed == [run_id]
        assert stages.RunFiles(deps.settings.projects_dir / run_id).load()["status"] == "delivered"
    finally:
        executor.stop()
        broker.close()
        client.close()


def test_s3_roundtrip(settings):
    store = S3ObjectStore.from_settings(settings)
    try:
        store.ensure_bucket()
    except Exception as error:  # noqa: BLE001 - 任何连接问题都视为未启动
        pytest.skip(f"对象存储未启动：{error}")
    key = "_test/中文路径/probe.txt"
    store.put(key, "你好".encode(), "text/plain")
    assert store.get(key) == "你好".encode()
    assert key in store.list_keys("_test/")
    store.delete(key)
    assert not store.exists(key)


def test_s3_lifecycle_rules_roundtrip(settings):
    import secrets

    from botocore.exceptions import EndpointConnectionError

    store = S3ObjectStore.from_settings(settings)
    bucket = f"presales-test-{secrets.token_hex(4)}"
    probe = S3ObjectStore(store._client, bucket)
    try:
        probe.ensure_bucket()
    except EndpointConnectionError:
        pytest.skip("SeaweedFS 未启动")
    try:
        probe.set_expiry({"logs/": 30, "cache/images/": 180})
        assert probe.expiry() == {"logs/": 30, "cache/images/": 180}
    finally:
        store._client.delete_bucket(Bucket=bucket)
