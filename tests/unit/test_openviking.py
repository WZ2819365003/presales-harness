"""OpenViking 资料用法：上传与限流重试、MCP 配置不含密钥、写作只读工具、复用已上传的资料。

不连网。
"""

import json

import pytest

from presales.agents import library, viking_shelf
from presales.agents.context import RunContext
from presales.config import load_config
from presales.llm import openviking
from presales.pipeline import materials
from presales.runtime import opencode
from presales.runtime.sessions import AgentCallError, Transport, _outcome, _raise_if_failed

KEY = "test-key-not-real"  # noqa: S105 - 假密钥


class FakeViking(openviking.Viking):
    """记下每次请求；可以让某个文件第一次处理时被限流。"""

    def __init__(self, rate_limit_once=(), fail=()):
        super().__init__("https://ov.example/openviking", KEY, sleep=lambda s: None)
        self.requests = []
        self.rate_limit_once = set(rate_limit_once)
        self.fail = set(fail)
        self.uploaded = []
        self._current = None

    def call(self, method, path, body=None, *, query=None, upload=None):
        self.requests.append((method, path))
        if path.endswith("temp_upload"):
            self._current = upload[0]
            return {"temp_file_id": "t-" + upload[0]}
        if path == "/api/v1/resources":
            self.uploaded.append(self._current)
            return {"task_id": "task-" + self._current}
        if path.startswith("/api/v1/tasks/"):
            name = path.rsplit("task-", 1)[1]
            if name in self.fail:
                return {"status": "failed", "error": "parse error"}
            if name in self.rate_limit_once:
                self.rate_limit_once.discard(name)
                return {"status": "failed", "error": "Error code: 429 AccountRateLimitExceeded"}
            return {"status": "completed"}
        if path == "/api/v1/fs/ls":
            return [{"uri": query["uri"] + "调研纪要", "isDir": True, "abstract": "调研纪要摘要"}]
        if path.endswith("/overview"):
            return f"概览：{query['uri']}"
        return None


def _ctx(tmp_path):
    events = []
    ctx = RunContext(tmp_path, {}, lambda *a, **k: events.append((a, k)), None, load_config(),
                     tmp_path)  # fmt: skip
    return ctx, events


def _files(tmp_path):
    folder = tmp_path / "input" / "attachments"
    folder.mkdir(parents=True)
    (folder / "调研纪要.docx").write_bytes(b"docx")
    (tmp_path / "input" / "文本栏.md").write_text("交底")
    return viking_shelf.source_files(tmp_path / "input")


def test_rate_limited_upload_is_retried_and_other_failures_stop():
    viking = FakeViking(rate_limit_once={"a.docx"})
    viking.add_file("a.docx", b"x", "viking://resources/presales/R/")
    assert viking.uploaded == ["a.docx", "a.docx"], "限流后删掉残缺目录、等一会儿重传"
    with pytest.raises(openviking.VikingError, match="parse error"):
        FakeViking(fail={"b.docx"}).add_file("b.docx", b"x", "viking://resources/presales/R/")


def test_mcp_config_references_the_key_from_the_environment(tmp_path):
    viking = FakeViking()
    mcp = openviking.mcp_config(viking)
    assert KEY not in json.dumps(mcp)
    assert mcp["openviking"]["headers"]["Authorization"] == "Bearer {env:OPENVIKING_API_KEY}"
    route = opencode.ModelRoute("http://127.0.0.1:1", "gateway-token")
    agents = materials.agents(use_library=False, viking=True)
    path = opencode.write_config(tmp_path, route, "doubao", agents, mcp)
    text = path.read_text()
    assert KEY not in text and '"mcp"' in text
    env = opencode.server_env(tmp_path, path, route, {openviking.KEY_ENV: KEY})
    assert env[openviking.KEY_ENV] == KEY, "密钥只进 OpenCode 进程环境"


def test_writer_may_only_use_openviking_read_tools():
    writer = materials.agents(use_library=False, viking=True)["writer"]
    rules = opencode.agent_permissions(writer)
    allowed = {r["action"] for r in rules if r["effect"] == "allow"}
    assert allowed == set(openviking.tool_names())
    assert not allowed & {"openviking_write", "openviking_edit", "openviking_add_resource",
                          "openviking_forget"}  # fmt: skip
    result = Transport("", 0, "", replayed=False)
    reading = _outcome([{"type": "tool_use", "part": {"tool": "openviking_find"}},
                        {"type": "text", "part": {"text": "正文"}}])  # fmt: skip
    _raise_if_failed("writer", "写", result, reading, frozenset({"writer"}))
    writing = _outcome([{"type": "tool_use", "part": {"tool": "openviking_write"}},
                        {"type": "text", "part": {"text": "正文"}}])  # fmt: skip
    with pytest.raises(AgentCallError, match="openviking_write"):
        _raise_if_failed("writer", "写", result, writing, frozenset({"writer"}))


def test_shelf_uploads_once_and_gives_both_briefs(tmp_path):
    ctx, events = _ctx(tmp_path)
    files = _files(tmp_path)
    viking = FakeViking()
    shelf = viking_shelf.build(ctx, viking, "RUN-X", files)
    assert viking.uploaded == ["调研纪要.docx", "文本栏.md"]
    assert shelf.target == "viking://resources/presales/RUN-X/"
    brief = shelf.writer_brief()
    assert "openviking_find" in brief and shelf.target in brief and "调研纪要摘要" in brief
    assert "概览：viking://resources/presales/RUN-X/调研纪要" in shelf.planner_brief()
    assert events[-1][1]["ag"]["metadata"]["mode"] == "openviking"

    again = FakeViking()
    assert viking_shelf.build(_ctx(tmp_path)[0], again, "RUN-X", files).reused
    assert again.uploaded == [], "同一份原件复用，不重传"


def test_openviking_mode_never_builds_the_local_library():
    assert library.wanted("openviking", [object()], 0) is False
