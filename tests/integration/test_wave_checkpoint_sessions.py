"""写作检查点的会话干净判断：真实 OpenCode 进程 + 假模型，服务重启后复用会话。不花钱。"""

import shutil
from pathlib import Path

import pytest
from tests.support.fake_llm import serve_fake_llm

from presales.agents.context import RunContext
from presales.config import load_config
from presales.pipeline import materials
from presales.runtime import opencode, sessions
from presales.settings import PROJECT_ROOT, load_settings

pytestmark = pytest.mark.integration
AGENTS = {
    "writer": opencode.AgentSpec("写作", "测试写作代理。"),
    "planner": opencode.AgentSpec("规划", "测试规划代理。"),
}


@pytest.fixture
def work():
    path = PROJECT_ROOT / ".runtime" / "test-wave-checkpoint"
    shutil.rmtree(path, ignore_errors=True)
    (path / "logs").mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def _ctx(work, pool):
    return RunContext(work, {}, lambda *a, **k: None, pool, load_config(), Path())


def test_clean_sessions_are_reused_and_dirty_ones_rejected(work):
    binary = load_settings().opencode_binary
    if not binary.is_file():
        pytest.skip("本机没有 OpenCode 可执行文件")
    context = load_config().context
    with serve_fake_llm() as fake:
        route = opencode.ModelRoute(fake.base_url, "t")
        config = opencode.write_config(work, route, "deepseek", AGENTS)

        def server():
            return opencode.OpencodeServer(binary, work, opencode.server_env(work, config, route))

        with server() as live:
            pool = sessions.ChapterSessions(live, work, sessions.Ledger(work), 4, context)
            pool.ask("1", "第一批", {"_head": "第一批正文", "交底": "一次性交底"})
            ctx = _ctx(work, pool)
            ctx.lessons_text = "经验原文"
            materials._save_waves(ctx, {"计划": 1}, ({"11": "正文"}, {}), [1])

        with server() as live:  # Worker 重启：新服务、新会话池
            pool = sessions.ChapterSessions(live, work, sessions.Ledger(work), 4, context)
            ctx = _ctx(work, pool)
            saved = materials._resume_waves(ctx)
            assert saved is not None and saved["bodies"] == {"11": "正文"}
            assert ctx.lessons_text == "经验原文"
            assert pool.sent["1"] == {"交底"}, "一次性槽位不会重发"
            pool.ask("1", "第二批半截", {"_head": "写到一半"})  # 模拟死在第二批半截

        with server() as live:
            pool = sessions.ChapterSessions(live, work, sessions.Ledger(work), 4, context)
            assert materials._resume_waves(_ctx(work, pool)) is None
            assert pool.sessions == {}
            assert not (work / materials.WAVE_CHECKPOINT).exists()
