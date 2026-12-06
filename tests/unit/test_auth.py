"""登录与权限：不登录只能看，user 能写，admin 还能加账号、配密钥；密钥不回显明文。"""

from __future__ import annotations

import json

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
    writer = client.get("/api/admin/keys").json()["writer"]
    assert writer["key"] == {"origin": "未配置", "tail": ""}
    assert writer["base_url"] == {"value": local_ark.PLATFORM_URL, "origin": "默认"}
    assert writer["model"]["value"] == "" and writer["model"]["default"]
    monkeypatch.setenv("ARK_API_KEY", "env-key-abcd")
    status = client.get("/api/admin/keys").json()
    assert status["writer"]["key"] == {"origin": ".env", "tail": "abcd"}
    assert status["image"]["key"] == {"origin": "沿用写作 key", "tail": "abcd"}

    saved = client.put(
        "/api/admin/keys",
        json={
            "writer": {"key": WRITER_KEY, "base_url": "https://llm.example.com/v1/"},
            "image": {"key": IMAGE_KEY, "model": "my-image-model"},
        },
    )
    assert WRITER_KEY not in saved.text and IMAGE_KEY not in saved.text
    body = saved.json()
    assert body["writer"]["key"] == {"origin": "网页配置", "tail": "1234"}
    writer_url = {"value": "https://llm.example.com/v1", "origin": "网页配置"}
    assert body["writer"]["base_url"] == writer_url
    assert body["image"]["key"] == {"origin": "网页配置", "tail": "5678"}
    assert body["image"]["base_url"]["origin"] == "沿用写作地址"
    assert body["image"]["model"]["value"] == "my-image-model"

    from presales.service.auth import install_key_source

    install_key_source(deps.db)
    try:
        ark = local_ark.load_local_ark("image")
        assert ark == local_ark.LocalArk("https://llm.example.com/v1", IMAGE_KEY, "my-image-model")
    finally:
        local_ark.use_key_source(None)

    client.put("/api/admin/keys", json={"image": {"key": ""}})
    assert client.get("/api/admin/keys").json()["image"]["key"]["tail"] == "1234"
    bad = client.put("/api/admin/keys", json={"writer": {"key": "has space inside"}})
    assert bad.status_code == 400
    plain = client.put("/api/admin/keys", json={"writer": {"base_url": "http://plain.example"}})
    assert plain.status_code == 400


def test_key_test_button_uses_form_values_then_saved_ones(app, monkeypatch):
    client, deps = app
    sign_in(client, deps)
    seen = []

    def fake_probe(purpose, ark):
        seen.append((purpose, ark))
        return {"ok": True, "message": "可用。", "ms": 5, "model": ark.model or "default"}

    monkeypatch.setattr(local_ark, "probe", fake_probe)
    none = client.post("/api/admin/keys/test", json={"purpose": "writer"}).json()
    assert none["ok"] is False and not seen

    client.put("/api/admin/keys", json={"writer": {"key": WRITER_KEY}})
    form = {"purpose": "image", "key": IMAGE_KEY, "base_url": "https://img.example.com/v3"}
    assert client.post("/api/admin/keys/test", json=form).json()["ok"] is True
    assert seen[-1] == ("image", local_ark.LocalArk("https://img.example.com/v3", IMAGE_KEY, ""))
    client.post("/api/admin/keys/test", json={"purpose": "writer", "model": "m-1"})
    assert seen[-1] == ("writer", local_ark.LocalArk(local_ark.PLATFORM_URL, WRITER_KEY, "m-1"))
    bad = client.post("/api/admin/keys/test", json={"purpose": "writer", "base_url": "http://x"})
    assert bad.status_code == 400


def test_probe_reads_provider_answers(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    ark = local_ark.LocalArk("https://ark.example.com/v3", WRITER_KEY)

    def refuse(code, message):
        def post(*_args):
            body = BytesIO(json.dumps({"error": {"message": message}}).encode())
            raise HTTPError("u", code, "x", {}, body)

        return post

    monkeypatch.setattr(local_ark.LocalArk, "_post", lambda *a: refuse(401, "bad key")(*a))
    assert local_ark.probe("writer", ark)["ok"] is False
    monkeypatch.setattr(local_ark.LocalArk, "_post", lambda *a: refuse(400, "prompt empty")(*a))
    assert local_ark.probe("image", ark)["ok"] is True
    monkeypatch.setattr(local_ark.LocalArk, "_post", lambda *a: refuse(404, "model not found")(*a))
    answer = local_ark.probe("image", ark)
    assert answer["ok"] is False and "模型" in answer["message"]


def test_web_cannot_create_admins(app):
    client, deps = app
    sign_in(client, deps, username="boss")
    made = client.post(
        "/api/admin/accounts", json={"username": "eve", "password": PASSWORD, "role": "admin"}
    )
    assert made.status_code == 422
    assert [r["username"] for r in client.get("/api/admin/accounts").json()] == ["boss"]


def test_cli_tokens_are_listed_and_revoked_by_owner_only(app):
    client, deps = app
    sign_in(client, deps, username="alice", role="user")
    cli = client.post("/api/auth/cli-token", json={"label": "笔记本"}).json()["token"]
    rows = client.get("/api/auth/tokens").json()
    assert [r["label"] for r in rows] == ["笔记本"] and cli not in str(rows)
    token_id = rows[0]["id"]

    sign_in(client, deps, username="mallory", role="user")
    assert client.get("/api/auth/tokens").json() == []
    assert client.delete(f"/api/auth/tokens/{token_id}").status_code == 404

    sign_in(client, deps, username="alice2", role="user")
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {cli}"}).json()
    assert me["user"]["username"] == "alice"
    client.headers["Authorization"] = f"Bearer {cli}"
    assert client.delete(f"/api/auth/tokens/{token_id}").status_code == 200
    assert client.get("/api/auth/me").json()["user"] is None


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


def test_login_locks_after_repeated_wrong_passwords(app):
    client, deps = app
    with deps.db() as session, session.begin():
        accounts.create_account(session, "carol", PASSWORD, "user")
    wrong = {"username": "carol", "password": "wrong-password"}  # pragma: allowlist secret
    for _ in range(10):
        assert client.post("/api/auth/login", json=wrong).status_code == 401
    assert client.post("/api/auth/login", json=wrong).status_code == 429
    right = {"username": "carol", "password": PASSWORD}
    assert client.post("/api/auth/login", json=right).status_code == 429
