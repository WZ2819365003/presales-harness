"""离线回放医药情景的“规划 + 两批写作”，不调用任何模型 API。

录制来自 2026-12-01 的医药工况运行（tests/cassettes/biopharma-20k.jsonl）。当时没保存请求，
现在的流程也与当时略有不同，所以用“近似回放”：缺的调用用同一节最近一次回复顶上，清单记在金样本里。
金样本记录每节通过时的稿数和正文哈希；代码改动导致行为变化时本测试失败。
确认变化是预期的，再用 UPDATE_GOLDEN=1 重新生成金样本并提交。
"""

import hashlib
import json
import os
from pathlib import Path

import pytest

from materials import replay, workflow

CASSETTE = Path("tests/cassettes/biopharma-20k.jsonl")
GOLDEN = Path("tests/cassettes/biopharma-20k.golden.json")
SCENARIO = Path("materials/examples/biopharma.json")

pytestmark = pytest.mark.replay


@pytest.fixture(scope="module")
def replayed(tmp_path_factory):
    work = tmp_path_factory.mktemp("biopharma") / "workspace"
    result = replay.run_writing(
        json.loads(SCENARIO.read_text()),
        replay.load(CASSETTE),
        work,
        length=20000,
        nearest=True,
        lessons_store=tmp_path_factory.mktemp("lessons") / "lessons.json",
    )
    return {**result, "work": work}


def test_all_sections_written(replayed):
    assert sorted(replayed["sections"]) == ["11", "12", "21", "22", "31", "32", "41", "42"]


def test_every_call_was_replayed(replayed):
    ledger = replayed["work"] / "logs/context-ledger.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert rows
    assert all(row["replayed"] for row in rows)


def test_session_cap_respected(replayed):
    sessions = replayed["sessions"]
    assert len([s for s in sessions.sessions.values() if s]) <= sessions.cap


def test_figure_floor_met(replayed):
    floor = json.loads((replayed["work"] / "logs/figure-floor.json").read_text())
    for key, need in floor["need"].items():
        assert len(workflow.FIGURE_MARK.findall(replayed["sections"][key])) >= need


def _summary(replayed) -> dict:
    out: dict = {"_approximate": replayed["sessions"].approximate}
    for key, body in sorted(replayed["sections"].items()):
        saved = json.loads((replayed["work"] / f"logs/section-{key}.json").read_text())
        out[key] = {
            "attempt": saved["attempt"],
            "sha256": hashlib.sha256(body.encode()).hexdigest(),
        }
    return out


def test_matches_golden(replayed):
    summary = _summary(replayed)
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
        pytest.skip("已更新金样本")
    assert summary == json.loads(GOLDEN.read_text())
