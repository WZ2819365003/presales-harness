"""容器树最小闭环：用录制回放跑一轮真实流水线（不花钱），检查树的事件账本。

- 开跑前就有大容器（空壳）；规划后“写作”下长出两批八节；
- 事件 seq 从 1 连续，增量的基线版本连续；按任意前缀重放都能还原，和库里的状态一致；
- 重复事件丢掉、缺号要求重取快照、断线后用快照接续，结果都一样；
- 中途崩溃再续跑，树最终也完整。
"""

import json
import os
import random

import pytest
from tests.integration.test_stages_replay import _replayed_run
from tests.support.runs import Sink, make_deps

from presales import flow_projection
from presales.flowtree import core
from presales.pipeline import stages
from presales.settings import PROJECT_ROOT
from presales.storage import flow_store

pytestmark = pytest.mark.replay
FIXTURE = PROJECT_ROOT / "frontend/src/flowtree/fixtures/presales-replay.json"


def _all_events(deps, run_id):
    return flow_store.events_after(deps.db, run_id, 0, limit=10_000)


def _run_to_end(deps, run_id, run_dir):
    while stages.run_next_stage(deps, run_id, run_dir) is not None:
        pass


def test_baseline_is_drawn_before_the_run_starts(tmp_path):
    deps, run_id, _ = _replayed_run(tmp_path, "baseline")
    first = flow_store.snapshot(deps.db, run_id)
    tree = first["event"]["snapshot"]
    assert first["seq"] == 1
    assert tree["status"] == "declared"
    assert tree["nodes"]["writing"]["status"] == "declared"
    assert not [n for n in tree["nodes"].values() if n.get("parent") == "writing"], (
        "规划前写作是空容器"
    )
    assert {e["id"] for e in tree["edges"].values()} >= {"plan->writing", "publish->word"}


def test_replayed_run_grows_and_finishes_the_tree(tmp_path):
    deps, run_id, run_dir = _replayed_run(tmp_path, "full")
    _run_to_end(deps, run_id, run_dir)
    events = _all_events(deps, run_id)
    final = flow_store.snapshot(deps.db, run_id)["event"]["snapshot"]

    assert [e["seq"] for e in events] == list(range(1, len(events) + 1)), "序号连续"
    assert final["version"] == len(events)
    assert final["status"] == "done"
    assert all(n["status"] in core.FINISHED for n in final["nodes"].values()), [
        (n["id"], n["status"]) for n in final["nodes"].values() if n["status"] not in core.FINISHED
    ]
    waves = sorted(i for i, n in final["nodes"].items() if n.get("parent") == "writing")
    assert waves == ["wave:1", "wave:2"]
    sections = [n for n in final["nodes"].values() if n["id"].startswith("sec:")]
    assert len(sections) == 8 and all(n["origin"] == "plan" for n in sections)
    assert "wave:1->wave:2" in final["edges"]
    # 长出子树是结构变化，必须是快照；其余是增量
    grown = [e for e in events if e["event"]["type"] == "STATE_SNAPSHOT"
             and "wave:1" in e["event"]["snapshot"]["nodes"]]  # fmt: skip
    assert grown and grown[0]["seq"] > 1

    # 任意前缀重放 = 那一刻库里的树（最后一刻对照库；中间每步校验基线版本连续）
    replica = core.Replica()
    for envelope in events:
        assert replica.receive(envelope) == "applied"
        assert replica.state["version"] == envelope["seq"]
    assert replica.state == final

    if os.environ.get("PRESALES_WRITE_FLOW_FIXTURE"):
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps({"name": "售前方案（录制回放）", "events": events},
                                      ensure_ascii=False, indent=1))  # fmt: skip


def test_duplicates_gaps_and_reconnect_converge(tmp_path):
    deps, run_id, run_dir = _replayed_run(tmp_path, "dupes")
    _run_to_end(deps, run_id, run_dir)
    events = _all_events(deps, run_id)
    final = flow_store.snapshot(deps.db, run_id)

    # 重复投递：每条都可能再来一次，乱序的重复也一样被丢掉
    noisy = []
    rng = random.Random(7)  # noqa: S311 - 只用来造可复现的重复投递
    for envelope in events:
        noisy.append(envelope)
        if rng.random() < 0.4:
            noisy.append(rng.choice(noisy))
    replica = core.Replica()
    for envelope in noisy:
        assert replica.receive(envelope) in ("applied", "duplicate")
    assert replica.state == final["event"]["snapshot"]

    # 缺号：跳过一条增量，接收端要求重取快照；取回快照后继续
    replica = core.Replica()
    middle = next(
        e["seq"] for e in events[len(events) // 2 :] if e["event"]["type"] == "STATE_DELTA"
    )
    outcomes = [replica.receive(e) for e in events if e["seq"] != middle]
    assert "resync" in outcomes
    assert replica.receive(final) == "applied"
    assert replica.state == final["event"]["snapshot"]

    # 断线重连：前一半收到了，重连时服务端先给快照，再给之后的事件
    replica = core.Replica()
    for envelope in events[: len(events) // 2]:
        replica.receive(envelope)
    assert replica.receive(final) == "applied"
    for envelope in flow_store.events_after(deps.db, run_id, final["seq"]):
        replica.receive(envelope)
    assert replica.state == final["event"]["snapshot"]


def test_same_source_event_is_committed_once(tmp_path):
    deps = make_deps(tmp_path, Sink())
    flow_projection.declare_baseline(deps.db, "F")
    entry = {"seq": 3, "ag": {"type": "STEP_STARTED", "stepName": "material"}}
    flow_projection.observe(deps.db, "F", entry, strict=True)
    flow_projection.observe(deps.db, "F", entry, strict=True)
    assert [e["seq"] for e in _all_events(deps, "F")] == [1, 2]


def test_crash_then_resume_still_completes_the_tree(tmp_path, monkeypatch):
    from presales.agents import writer

    deps, run_id, run_dir = _replayed_run(tmp_path, "crash")
    real, crashed = writer.write_section, []

    def crash_once(ctx, spec, *args, **kwargs):
        if spec.key == "22" and not crashed:
            crashed.append(spec.key)
            raise RuntimeError("模拟：第二批写到一半 Worker 死了")
        return real(ctx, spec, *args, **kwargs)

    monkeypatch.setattr(writer, "write_section", crash_once)
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    paused = flow_store.snapshot(deps.db, run_id)["event"]["snapshot"]
    assert paused["status"] == "failed"
    assert paused["nodes"]["write"]["status"] == "failed"

    stages.requeue_failed(deps, run_id, run_dir)
    _run_to_end(deps, run_id, run_dir)
    final = flow_store.snapshot(deps.db, run_id)["event"]["snapshot"]
    assert final["status"] == "done"
    assert final["nodes"]["write"]["attempt"] == 2
    assert all(n["status"] in core.FINISHED for n in final["nodes"].values())
