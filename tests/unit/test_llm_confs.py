"""LLM 配置（锁定的默认配置 + 个人配置）和多用户隔离。不调用真实接口：探测被替换成假的。"""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from tests.support.auth import PASSWORD
from tests.support.runs import make_deps, scenario

from presales.llm import local_ark
from presales.service import llm_service
from presales.service.api import Services, create_app
from presales.service.auth_routes import COOKIE
from presales.service.bus import MemoryBus
from presales.storage import accounts
from presales.storage.ledger_db import LlmConf
from presales.storage.llm_confs import Vault

ENV_KEY = "env-key-for-tests-abcd"  # noqa: S105  # pragma: allowlist secret
MY_KEY = "personal-key-for-tests-1234"  # noqa: S105  # pragma: allowlist secret
MY_IMAGE_KEY = "personal-image-key-5678"  # noqa: S105  # pragma: allowlist secret
PUBLIC_IP = "93.184.215.14"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("ARK_API_KEY", ENV_KEY)
    monkeypatch.setattr(local_ark, "dotenv_values", lambda path: {})
    monkeypatch.setattr(
        local_ark.socket,
        "getaddrinfo",
        lambda host, *a, **k: [(socket.AF_INET, 0, 0, "", (_ip(host), 443))],
    )
    deps = make_deps(tmp_path)
    return TestClient(create_app(Services(deps, MemoryBus(), lambda run_id: None))), deps


def _ip(host: str) -> str:
    return "127.0.0.1" if host.startswith("internal") else PUBLIC_IP


def _person(deps, name: str, role: str = "user") -> dict[str, str]:
    with deps.db() as session, session.begin():
        user = accounts.create_account(session, name, PASSWORD, role)
        token = accounts.issue_token(session, user, "web")
    return {"Authorization": f"Bearer {token}"}


def _conf(name: str = "我的方舟", url: str = "https://llm.example.com/v3") -> dict:
    return {"name": name, "writer": {"base_url": url, "key": MY_KEY, "model": "my-model"}}


@pytest.fixture
def probes(monkeypatch):
    """假探测：记下被测的配置，按 answers 决定通不通。"""
    seen: list[tuple[str, local_ark.LocalArk]] = []
    answers = {"writer": True, "image": True}

    def fake(purpose, ark):
        seen.append((purpose, ark))
        ok = answers[purpose]
        return {"ok": ok, "message": "可用。" if ok else "不行", "ms": 3}

    monkeypatch.setattr(local_ark, "probe", fake)
    return seen, answers


def test_default_conf_is_read_only_and_shows_only_the_key_tail(app):
    client, deps = app
    alice = _person(deps, "alice")
    page = client.get("/api/llm/confs", headers=alice).json()
    assert page["default"]["locked"] is True
    assert page["default"]["writer"]["tail"] == "abcd"
    assert page["default"]["image"]["tail"] == "abcd"  # 图片沿用文字那把
    assert page["mine"] == [] and page["active"] is None and page["limit"] == 3
    assert ENV_KEY not in str(page)
    admin = _person(deps, "boss", "admin")
    # 网页上改默认配置的接口已经没有了：谁都改不了
    assert client.put("/api/admin/keys", json={}, headers=admin).status_code in (404, 405)


def test_personal_confs_are_encrypted_private_and_capped_at_three(app, tmp_path):
    client, deps = app
    alice, bob = _person(deps, "alice"), _person(deps, "bob")
    made = client.post("/api/llm/confs", json=_conf(), headers=alice)
    assert made.status_code == 201
    assert MY_KEY not in made.text
    mine = made.json()["mine"]
    assert mine[0]["writer"] == {"base_url": "https://llm.example.com/v3", "model": "my-model",
                                 "tail": "1234"}  # fmt: skip
    assert mine[0]["image"]["reuses_writer"] is True
    with deps.db() as session:
        stored = session.scalars(select(LlmConf)).one()
    assert MY_KEY not in stored.keys
    key_file = tmp_path / "secret.key"
    assert key_file.is_file() and key_file.stat().st_mode & 0o777 == 0o600

    conf_id = mine[0]["id"]
    assert client.get("/api/llm/confs", headers=bob).json()["mine"] == []
    assert client.delete(f"/api/llm/confs/{conf_id}", headers=bob).status_code == 404
    assert client.put(f"/api/llm/confs/{conf_id}", json=_conf(), headers=bob).status_code == 404
    assert client.put("/api/llm/active", json={"conf": conf_id}, headers=bob).status_code == 404

    for n in (2, 3):
        made = client.post("/api/llm/confs", json=_conf(f"第{n}套"), headers=alice)
        assert made.status_code == 201
    fourth = client.post("/api/llm/confs", json=_conf("第4套"), headers=alice)
    assert fourth.status_code == 400 and "3" in fourth.json()["detail"]

    missing = {"name": "x", "writer": {"base_url": "https://a.example.com", "key": MY_KEY}}
    assert client.post("/api/llm/confs", json=missing, headers=bob).status_code == 400
    plain = _conf(url="http://plain.example.com")
    assert client.post("/api/llm/confs", json=plain, headers=bob).status_code == 400


def test_switching_needs_both_groups_working(app, probes):
    client, deps = app
    seen, answers = probes
    alice = _person(deps, "alice")
    conf_id = client.post("/api/llm/confs", json=_conf(), headers=alice).json()["created"]
    answers["image"] = False
    refused = client.put("/api/llm/active", json={"conf": conf_id}, headers=alice)
    assert refused.status_code == 409
    # 测的是这套个人配置：图片组没填，沿用同一套的文字组（不是服务器的密钥）
    assert seen[-1] == ("image", local_ark.LocalArk("https://llm.example.com/v3", MY_KEY, ""))
    answers["image"] = True
    switched = client.put("/api/llm/active", json={"conf": conf_id}, headers=alice).json()
    assert switched["active"] == conf_id
    back = client.put("/api/llm/active", json={"conf": None}, headers=alice).json()
    assert back["active"] is None
    client.put("/api/llm/active", json={"conf": conf_id}, headers=alice)
    after = client.delete(f"/api/llm/confs/{conf_id}", headers=alice).json()
    assert after["active"] is None and after["mine"] == []


def test_test_button_reuses_saved_key_and_refuses_internal_addresses(app, probes):
    client, deps = app
    seen, _ = probes
    alice = _person(deps, "alice")
    conf_id = client.post("/api/llm/confs", json=_conf(), headers=alice).json()["created"]
    form = {"conf": conf_id, "writer": {"base_url": "https://other.example.com", "model": "m2"},
            "image": {"key": MY_IMAGE_KEY}}  # fmt: skip
    result = client.post("/api/llm/test", json=form, headers=alice).json()
    assert result["writer"]["ok"] and result["image"]["ok"]
    assert ("writer", local_ark.LocalArk("https://other.example.com", MY_KEY, "m2")) in seen
    assert ("image", local_ark.LocalArk("https://other.example.com", MY_IMAGE_KEY, "")) in seen

    count = len(seen)
    inside = {"writer": {"base_url": "https://internal.corp", "key": MY_KEY, "model": "m"}}
    blocked = client.post("/api/llm/test", json=inside, headers=alice).json()
    assert blocked["writer"]["ok"] is False and "内网" in blocked["writer"]["message"]
    assert len(seen) == count  # 根本没发出去
    default = client.post("/api/llm/test", json={"conf": "default"}, headers=alice).json()
    assert seen[-1] == ("image", local_ark.LocalArk(local_ark.PLATFORM_URL, ENV_KEY, ""))
    assert default["writer"]["ok"]


def test_worker_uses_the_owners_conf_and_never_falls_back_to_server_key(app):
    client, deps = app
    alice = _person(deps, "alice")
    conf_id = client.post("/api/llm/confs", json=_conf(), headers=alice).json()["created"]
    vault = Vault.beside(deps.settings.projects_dir)
    conf = llm_service.task_conf(deps.db, vault, "alice", conf_id)
    with local_ark.using_conf(conf):
        writer = local_ark.load_local_ark("writer")
        image = local_ark.load_local_ark("image")
        assert MY_KEY in local_ark.known_keys()
    assert writer == local_ark.LocalArk("https://llm.example.com/v3", MY_KEY, "my-model")
    assert image == local_ark.LocalArk("https://llm.example.com/v3", MY_KEY, "")
    assert local_ark.load_local_ark("writer").key == ENV_KEY  # 出了这段就回到默认配置
    # 别人拿着编号也用不上；删掉之后这一轮明确报错，不会悄悄改用服务器的密钥
    stolen = llm_service.task_conf(deps.db, vault, "bob", conf_id)
    with local_ark.using_conf(stolen), pytest.raises(ValueError, match="已被删除"):
        local_ark.load_local_ark("writer")
    assert llm_service.task_conf(deps.db, vault, "alice", None) is None


def test_runs_record_owner_and_the_conf_in_use(app, probes):
    client, deps = app
    alice = _person(deps, "alice")
    conf_id = client.post("/api/llm/confs", json=_conf(), headers=alice).json()["created"]
    client.put("/api/llm/active", json={"conf": conf_id}, headers=alice)
    run_id = client.post("/api/runs", json={"scenario": scenario()}, headers=alice).json()["id"]
    job = client.get(f"/api/runs/{run_id}", headers=alice).json()
    assert job["owner"] == "alice" and job["llm_conf"] == conf_id
    assert MY_KEY not in str(job)


def test_admin_runs_are_public_member_runs_are_private(app):
    client, deps = app
    boss, alice, bob = _person(deps, "boss", "admin"), _person(deps, "alice"), _person(deps, "bob")
    public = client.post("/api/runs", json={"scenario": scenario()}, headers=boss).json()["id"]
    private = client.post("/api/runs", json={"scenario": scenario()}, headers=alice).json()["id"]

    def listed(headers):
        return {r["id"] for r in client.get("/api/runs", headers=headers).json()}

    assert listed({}) == {public}
    assert listed(bob) == {public}
    assert listed(alice) == {public, private}
    assert listed(boss) == {public, private}
    for path in ("", "/board-replay", "/download", "/outputs", "/draft-files", "/events"):
        assert client.get(f"/api/runs/{private}{path}", headers=bob).status_code == 404, path
        assert client.get(f"/api/runs/{private}{path}").status_code == 404, path
    assert client.get(f"/api/runs/{private}", headers=alice).status_code == 200
    assert client.get(f"/api/runs/{private}", headers=boss).status_code == 200
    assert client.get(f"/api/runs/{public}").status_code == 200
    assert client.post(f"/api/runs/{private}/retry", headers=bob).status_code == 404
    assert client.post(f"/api/runs/{public}/retry", headers=alice).status_code == 404


def test_intakes_follow_the_same_rules(app):
    client, deps = app
    boss, alice, bob = _person(deps, "boss", "admin"), _person(deps, "alice"), _person(deps, "bob")
    mine = client.post("/api/intakes", data={"text": "客户要一套储能方案"}, headers=alice).json()
    ours = client.post("/api/intakes", data={"text": "管理员的整理单"}, headers=boss).json()

    def listed(headers):
        return {r["id"] for r in client.get("/api/intakes", headers=headers).json()}

    assert listed(bob) == {ours["id"]}
    assert listed(alice) == {ours["id"], mine["id"]}
    assert client.get(f"/api/intakes/{mine['id']}", headers=bob).status_code == 404

    def roles(intake, headers):
        path = f"/api/intakes/{intake['id']}/roles"
        return client.put(path, json={"roles": {}}, headers=headers).status_code

    assert roles(mine, bob) == 404
    assert roles(ours, bob) == 404
    assert roles(mine, alice) == 200


def test_view_cookie_lets_streams_read_but_never_write(app):
    client, deps = app
    with deps.db() as session, session.begin():
        accounts.create_account(session, "alice", PASSWORD, "user")
    login = client.post("/api/auth/login", json={"username": "alice", "password": PASSWORD})
    token = login.json()["token"]
    assert client.cookies.get(COOKIE) == token
    headers = {"Authorization": f"Bearer {token}"}
    private = client.post("/api/runs", json={"scenario": scenario()}, headers=headers).json()["id"]
    # 只带 Cookie（EventSource、下载链接就是这样）：能看自己的
    assert client.get(f"/api/runs/{private}").status_code == 200
    assert private in {r["id"] for r in client.get("/api/runs").json()}
    # 只带 Cookie 不能写（防跨站伪造）
    assert client.post("/api/runs", json={"scenario": scenario()}).status_code == 401
    client.post("/api/auth/logout", headers=headers)
    assert client.get(f"/api/runs/{private}").status_code == 404
