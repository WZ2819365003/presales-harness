"""评分代理端到端：真实 Word + 真实 OpenCode 进程 + 假模型（返回按证据现编的合格答案）。不花钱。"""

import json
import shutil

import pytest
from tests.support.fake_llm import serve_fake_llm

from presales.agents import scorer
from presales.config import load_config
from presales.runtime.opencode import ModelRoute
from presales.settings import PROJECT_ROOT, load_settings
from presales.storage.lessons_store import LessonsStore

pytestmark = pytest.mark.integration
RUN = PROJECT_ROOT / ".runtime/projects/0cd89369e7e640f29dc54f91"


@pytest.fixture
def run_copy(tmp_path):
    if not (RUN / "交付").is_dir():
        pytest.skip("本机没有医药工况的已发布运行")
    target = PROJECT_ROOT / ".runtime" / "test-scorer" / RUN.name
    shutil.rmtree(target.parent, ignore_errors=True)
    shutil.copytree(
        RUN, target, symlinks=True, ignore=shutil.ignore_patterns(".native-state", "评分*")
    )
    yield target
    shutil.rmtree(target.parent, ignore_errors=True)


def _answer(evidence):
    first = evidence.numbered["E001"]
    row = {"evidence": "E001", "quote": first[:12], "reason": "测试理由"}
    scores = {
        "facts": 24, "decision": 19, "delivery": 14, "finance": 18, "visuals": 13, "writing": 4,
    }  # fmt: skip
    return {
        "summary": "测试摘要",
        "scores": {k: {**row, "points": v} for k, v in scores.items()},
        "issues": [
            {"severity": "important", "scope": "content", "evidence": "E001",
             "problem": "测试用内容问题", "fix": "测试改法"},
        ],
    }  # fmt: skip


def test_score_end_to_end_with_fake_model(run_copy, tmp_path):
    settings = load_settings()
    if not settings.opencode_binary.is_file():
        pytest.skip("本机没有 OpenCode 可执行文件")
    config = load_config()
    job = json.loads((run_copy / "status.json").read_text())
    evidence = scorer.collect_evidence(run_copy, job, config)
    lessons = LessonsStore(tmp_path / "lessons.json", config.lessons)
    with serve_fake_llm() as fake:
        fake.reply = json.dumps(_answer(evidence), ensure_ascii=False)
        fake.queued_replies.append("故意返回无法解析的结果")
        runtime = scorer.ScoreRuntime(
            settings.opencode_binary, ModelRoute(fake.base_url, "t"), "deepseek"
        )
        report = scorer.score(run_copy, config, runtime, lessons)

    assert len(fake.requests) == 2
    retry_user_messages = [
        json.dumps(m["content"], ensure_ascii=False)
        for m in fake.requests[1]["messages"]
        if m["role"] == "user"
    ]
    assert len(retry_user_messages) == 2
    assert "连续编号的真实验收证据" in retry_user_messages[0]
    assert "上次评分格式验收失败" in retry_user_messages[1]
    assert "连续编号的真实验收证据" not in retry_user_messages[1]
    result = json.loads((run_copy / "评分/评分.json").read_text())
    # 图数只有认可稿的 52%：visuals 按量尺截到 12 分，其余不截
    assert result["scores"]["visuals"]["points"] == 12
    assert result["total"] == 24 + 19 + 14 + 18 + 12 + 4
    assert "体量上限" in result["scores"]["visuals"]["reason"]
    assert "售前方案评分" in report.read_text()
    assert (run_copy / "评分/logs/cassette.jsonl").is_file(), "评分调用应被录制，便于零成本重评"
    pending = [v for v in lessons.load()["经验"].values() if v["状态"] == "待确认"]
    assert len(pending) == 1
