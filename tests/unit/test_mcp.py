"""AI 客户端接口 /mcp：要令牌；能列工具、查任务；身份和网页一样。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps

from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus

_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _rpc(client, method, params=None, msg_id=1):
    body = {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers=_HEADERS)


def _init(client):
    params = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    }
    return _rpc(client, "initialize", params)


@pytest.fixture
def mcp_client(tmp_path):
    deps = make_deps(tmp_path)
    with TestClient(create_app(Services(deps, MemoryBus(), lambda run_id: None))) as client:
        yield client, deps


def test_mcp_needs_a_token(mcp_client):
    client, _ = mcp_client
    assert _init(client).status_code == 401


def test_mcp_lists_tools_and_reads_tasks(mcp_client):
    client, deps = mcp_client
    sign_in(client, deps, role="user")
    assert _init(client).status_code == 200
    tools = _rpc(client, "tools/list", msg_id=2).json()["result"]["tools"]
    names = {tool["name"] for tool in tools}
    assert names == {
        "list_tasks",
        "get_task",
        "get_task_outputs",
        "get_word_download_url",
        "create_proposal",
        "about_project",
        "revise_proposal",
        "get_revision_plan",
        "confirm_revision",
    }
    about = _rpc(client, "tools/call", {"name": "about_project", "arguments": {}}, 5).json()
    assert "改稿" in about["result"]["content"][0]["text"]
    listed = _rpc(client, "tools/call", {"name": "list_tasks", "arguments": {}}, 3).json()
    assert listed["result"]["isError"] is False
    missing = _rpc(
        client, "tools/call", {"name": "get_word_download_url", "arguments": {"run_id": "nope"}}, 4
    ).json()
    assert missing["result"]["isError"] is True


def test_mcp_create_proposal_uses_callers_identity(mcp_client):
    client, deps = mcp_client
    sign_in(client, deps, role="user")
    _init(client)
    started = _rpc(
        client,
        "tools/call",
        {"name": "create_proposal", "arguments": {"requirement": "给某银行做一份数据中台方案"}},
        5,
    ).json()["result"]
    assert started["isError"] is False, started
    assert "task_id" in str(started["structuredContent"])


def test_mcp_list_tasks_reads_runs_and_revision_needs_a_plan_token(mcp_client):
    client, deps = mcp_client
    sign_in(client, deps, role="user")
    _init(client)
    from tests.support.runs import scenario

    made = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    listed = _rpc(client, "tools/call", {"name": "list_tasks", "arguments": {}}, 3).json()["result"]
    assert listed["isError"] is False, listed
    assert made in str(listed["structuredContent"])
    plan = _rpc(
        client, "tools/call", {"name": "get_revision_plan", "arguments": {"run_id": made}}, 4
    )
    result = plan.json()["result"]
    assert (
        result["isError"] is False and result["structuredContent"]["awaiting_confirmation"] is False
    )
    confirm = {"name": "confirm_revision", "arguments": {"run_id": made, "plan_token": ""}}
    assert _rpc(client, "tools/call", confirm, 5).json()["result"]["isError"] is True
