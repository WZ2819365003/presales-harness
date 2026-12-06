"""登录与权限：不登录只能看，user 能写，admin 还能加账号、配密钥；密钥不回显明文。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.support.auth import PASSWORD, sign_in
from tests.support.runs import make_deps, scenario

from presales.llm import local_ark
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus
from presales.storage import accounts
from presales.storage.ledger_db import AuthToken

WRITER_KEY = "writer-key-for-tests-1234"  # noqa: S105  # pragma: allowlist secret
IMAGE_KEY = "image-key-for-tests-5678"  # noqa: S105  # pragma: allowlist secret


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ARK_API_KEY", "")
    monkeypatch.setattr(local_ark, "dotenv_values", lambda path: {})
    deps = make_deps(tmp_path)
    return TestClient(create_app(Services(deps, MemoryBus(), lambda run_id: None))), deps


def test_password_hash_round_trip_and_rejects_wrong_password():
    stored = accounts.hash_password("correct horse")
    assert stored.startswith("scrypt$")
    assert "correct horse" not in stored
    assert accounts.check_password("correct horse", stored)
    assert not accounts.check_password("wrong", stored)
    assert not accounts.check_password("x", "garbage")


def test_without_login_reads_work_and_writes_are_refused(app):
    client, _ = app
    assert client.get("/api/runs").status_code == 200
    assert client.get("/api/auth/me").json() == {"user": None}
    refused = client.post("/api/runs", json={"scenario": scenario()})
    assert refused.status_code == 401
    assert "登录" in refused.json()["detail"]
    assert client.get("/api/admin/keys").status_code == 401


def test_login_logout_and_bad_password(app):
    client, deps = app
    with deps.db() as session, session.begin():
        accounts.create_account(session, "alice", PASSWORD, "user")
    bad = client.post("/api/auth/login", json={"username": "alice", "password": "nope"})
    assert bad.status_code == 401
    good = client.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
    token = good.json()["token"]
    assert good.json()["user"] == {"username": "alice", "role": "user"}
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/auth/me", headers=headers).json()["user"]["username"] == "alice"
    assert (
        client.post("/api/runs", json={"scenario": scenario()}, headers=headers).status_code == 202
    )
    client.post("/api/auth/logout", headers=headers)
    assert client.get("/api/auth/me", headers=headers).json() == {"user": None}


def test_user_cannot_touch_admin_routes(app):
    client, deps = app
    sign_in(client, deps, role="user")
    assert client.get("/api/admin/keys").status_code == 403
    assert (
        client.post("/api/admin/accounts", json={"username": "x", "password": PASSWORD}).status_code
        == 403
    )


def test_admin_adds_and_removes_accounts(app):
    client, deps = app
    sign_in(client, deps, username="boss")
    made = client.post("/api/admin/accounts", json={"username": "bob", "password": PASSWORD})
    assert made.status_code == 201
    assert made.json() == {"username": "bob", "role": "user"}
    again = client.post("/api/admin/accounts", json={"username": "bob", "password": PASSWORD})
    assert again.status_code == 400
    names = [row["username"] for row in client.get("/api/admin/accounts").json()]
    assert names == ["boss", "bob"]
    assert "password" not in str(client.get("/api/admin/accounts").json())
    assert client.delete("/api/admin/accounts/boss").status_code == 400
    assert client.delete("/api/admin/accounts/bob").status_code == 200


def test_web_keys_win_over_env_and_are_never_echoed(app, monkeypatch):
    client, deps = app
    sign_in(client, deps)
    assert client.get("/api/admin/keys").json()["writer"] == {"origin": "未配置", "tail": ""}
    monkeypatch.setenv("ARK_API_KEY", "env-key-abcd")
    status = client.get("/api/admin/keys").json()
    assert status["writer"] == {"origin": ".env", "tail": "abcd"}
    assert status["image"] == {"origin": "沿用写作 key", "tail": "abcd"}

    saved = client.put("/api/admin/keys", json={"writer": WRITER_KEY, "image": IMAGE_KEY})
    assert WRITER_KEY not in saved.text and IMAGE_KEY not in saved.text
    assert saved.json()["writer"] == {"origin": "网页配置", "tail": "1234"}
    assert saved.json()["image"] == {"origin": "网页配置", "tail": "5678"}

    from presales.service.auth import key_source

    source = key_source(deps.db)
    assert local_ark.resolve_key("writer", source) == (WRITER_KEY, "网页配置")
    assert local_ark.resolve_key("image", source) == (IMAGE_KEY, "网页配置")

    client.put("/api/admin/keys", json={"image": ""})
    assert client.get("/api/admin/keys").json()["image"]["tail"] == "1234"
    bad = client.put("/api/admin/keys", json={"writer": "has space inside"})
    assert bad.status_code == 400


def test_cli_token_works_and_survives_web_logout(app):
    client, deps = app
    sign_in(client, deps)
    cli = client.post("/api/auth/cli-token", json={"label": "笔记本"}).json()["token"]
    assert cli.startswith("psc_")
    client.post("/api/auth/logout")
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {cli}"}).json()
    assert me["user"]["username"] == "tester"
    with deps.db() as session:
        rows = session.scalars(select(AuthToken)).all()
    assert all(cli not in row.token_sha256 for row in rows)
