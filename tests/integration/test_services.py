"""中间件连通性测试。需要先 docker compose up -d；中间件没起来时自动跳过。"""

import pytest
import redis
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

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
