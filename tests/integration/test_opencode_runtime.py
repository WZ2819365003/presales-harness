"""用真实 OpenCode 进程 + 假模型服务验证新运行时：配置、会话池、录制、上下文隔离。不花钱。"""

import json
import shutil

import pytest
from tests.support.fake_llm import serve_fake_llm

from presales.config import load_config
from presales.runtime import opencode, sessions
from presales.settings import PROJECT_ROOT, load_settings

pytestmark = pytest.mark.integration

AGENTS = {
    "writer": opencode.AgentSpec("写作", "你是测试用的写作代理，只返回正文。"),
    "planner": opencode.AgentSpec("规划", "你是测试用的规划代理，只输出 JSON。"),
}


@pytest.fixture
def work():
    # 故意放在用户目录下：如果没关掉向上查找，~/.agents 会被读进来，下面的检查就会失败。
    path = PROJECT_ROOT / ".runtime" / "test-opencode"
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def binary():
    path = load_settings().opencode_binary
    if not path.is_file():
        pytest.skip("本机没有 OpenCode 可执行文件")
    return path


def test_sessions_run_on_real_opencode_against_fake_model(work, binary):
    context = load_config().context
    with serve_fake_llm() as fake:
        route = opencode.ModelRoute(fake.base_url, "test-token")
        config = opencode.write_config(work, route, "deepseek", AGENTS)
        env = opencode.server_env(work, config, route)
        with opencode.OpencodeServer(binary, work, env) as server:
            pool = sessions.ChapterSessions(server, work, sessions.Ledger(work), 2, context)
            text, first = pool.ask("1", "材料-11-1", {"_head": "现在撰写：## 资源现状"})
            again, second = pool.ask("1", "材料-11-2", {"_head": "上一稿需修改"})
            with pytest.raises(sessions.SessionCapExceededError):
                pool.ask("2", "材料-21-1", {"_head": "a"})
                pool.ask("3", "材料-31-1", {"_head": "b"})

    assert text == fake.reply
    assert again == fake.reply
    assert first["session"] == second["session"], "同一章应续用同一会话"

    cassette = [json.loads(x) for x in (work / "logs/cassette.jsonl").read_text().splitlines()]
    assert [c["label"] for c in cassette][:2] == ["材料-11-1", "材料-11-2"]

    requests = [r for r in fake.requests if r.get("messages")]
    assert requests, "OpenCode 应该把请求发到假模型"
    system = "\n".join(
        m["content"]
        if isinstance(m["content"], str)
        else json.dumps(m["content"], ensure_ascii=False)
        for r in requests
        for m in r["messages"]
        if m.get("role") == "system"
    )
    assert "测试用的写作代理" in system
    assert "agent-sdk-create-agent" not in system, "全局技能目录泄漏进了上下文"
    assert not any(r.get("tools") for r in requests), "写作代理不应带任何工具"
    assert "You name conversations" not in system, "不应为会话额外调用模型起标题"
    assert len(requests) == 3, "三次提问对应三次模型请求，不多不少"


def test_gateway_captures_the_explicit_draft_with_a_custom_call_label(
    tmp_path, binary, monkeypatch
):
    from urllib.request import Request, urlopen

    from presales.domain.section import DraftPart
    from presales.llm.gateway import serve_gateway
    from presales.llm.local_ark import LocalArk
    from presales.probe.archive import read_archive
    from presales.probe.preview import capture_drafts
    from presales.storage.files import write_json

    work = tmp_path / "workspace"
    (work / "logs").mkdir(parents=True)
    write_json(
        tmp_path / "status.json",
        {
            "status": "writing",
            "events": [{"writer": "write#1", "seq": 0, "label": "写作"}],
        },
    )
    label = "补充容量边界"
    with serve_fake_llm() as fake:

        def post_to_fixture(_self, path, data, timeout):
            request = Request(fake.base_url + path, data=data)  # noqa: S310 - 测试回环服务
            return urlopen(request, timeout=timeout)  # noqa: S310

        monkeypatch.setattr(LocalArk, "_post", post_to_fixture)
        with (
            capture_drafts(tmp_path, "write#1") as observer,
            serve_gateway(
                local_ark=LocalArk("https://unused.invalid", "test"), streams=observer
            ) as gw,
        ):
            route = opencode.ModelRoute(gw.url, gw.token)
            config = opencode.write_config(work, route, "doubao", AGENTS)
            env = opencode.server_env(work, config, route)
            with opencode.OpencodeServer(binary, work, env) as server:
                pool = sessions.ChapterSessions(
                    server, work, sessions.Ledger(work), 2, load_config().context
                )
                pool.watch_draft = observer.bind
                text, _ = pool.ask(
                    "1", label, {"_head": "继续本稿"}, draft_part=DraftPart("11", 3, 1)
                )
    assert text == fake.reply
    events = read_archive(tmp_path)["events"]
    chunks = [e["ag"]["value"] for e in events[1:]]
    assert chunks and all((c["section"], c["draft"], c["part"]) == ("11", 3, 1) for c in chunks)
    assert "".join(c["text"] for c in chunks) == text
    ledger = json.loads((work / "logs/context-ledger.jsonl").read_text())
    assert ledger["call"] == label and ledger["draft_part"] == {
        "section": "11",
        "draft": 3,
        "part": 1,
    }
