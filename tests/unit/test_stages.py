"""阶段编排：顺序推进、失败留检查点、续跑跳过已完成阶段、中途被杀的阶段重跑。阶段函数用替身，不花钱。"""

from datetime import datetime

import pytest
from tests.support.runs import Sink, make_deps, scenario

from presales.domain.run_id import new_run_id
from presales.pipeline import materials, stages
from presales.storage import stage_store
from presales.storage.ledger_db import Run

RUN_ID = new_run_id(datetime.now().astimezone(), b"\x01" * 10)
STAMP = {"git_commit": "test", "config_hash": "0" * 64}


@pytest.fixture
def env(tmp_path, monkeypatch):
    calls = []

    def fake(name):
        def stage(run):
            calls.append(name)
            run.event("测试", f"{name} 干活")
            return {"done": name}

        return stage

    monkeypatch.setattr(stages, "_STAGE_FUNCS", {s: fake(s) for s in stages.STAGES})
    sink = Sink()
    deps = make_deps(tmp_path, sink)
    stages.create_run(deps, stages.NewRun(scenario(), RUN_ID), STAMP)
    return deps, calls, sink, deps.settings.projects_dir / RUN_ID


def _advance_all(deps, run_dir):
    following = "start"
    while following:
        following = stages.run_next_stage(deps, RUN_ID, run_dir)


def test_create_run_registers_queued_run(env):
    deps, _, _, run_dir = env
    job = stages.RunFiles(run_dir).load()
    assert (job["status"], job["git_commit"], job["writer"]) == ("queued", "test", "doubao")
    with deps.db() as session:
        assert session.get(Run, RUN_ID).status == "queued"


def test_create_run_rejects_incomplete_scenario(tmp_path):
    deps = make_deps(tmp_path)
    bad = {**scenario(), "brief": ""}
    with pytest.raises(materials.InvalidPayloadError, match="客户交底"):
        stages.create_run(deps, stages.NewRun(bad, RUN_ID), STAMP)


def test_stages_run_in_order_and_finish_delivered(env):
    deps, calls, sink, run_dir = env
    assert stages.run_next_stage(deps, RUN_ID, run_dir) == "publish"
    _advance_all(deps, run_dir)

    assert calls == ["write", "publish", "diagnose"]
    job = stages.RunFiles(run_dir).load()
    assert job["status"] == "delivered"
    seqs = [e["seq"] for e in job["events"]]
    assert seqs == list(range(len(seqs))), "事件顺序号连续，SSE 断线重连靠它补发"
    assert [e for _, e in sink.seen][-1]["label"] == stages.END_LABEL
    with deps.db() as session:
        states = stage_store.stage_states(session, RUN_ID)
        assert {s: (r.status, r.attempts) for s, r in states.items()} == {
            "write": ("done", 1), "publish": ("done", 1), "diagnose": ("done", 1),
        }  # fmt: skip
        assert session.get(Run, RUN_ID).status == "delivered"


def test_failure_is_checkpointed_and_retry_skips_done_stages(env, monkeypatch):
    deps, calls, _, run_dir = env
    stages.run_next_stage(deps, RUN_ID, run_dir)
    original = stages._STAGE_FUNCS["publish"]

    def broken(run):
        raise RuntimeError("装配出错")

    monkeypatch.setitem(stages._STAGE_FUNCS, "publish", broken)
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, RUN_ID, run_dir)
    job = stages.RunFiles(run_dir).load()
    assert (job["status"], job["retry_phase"], job["error"]) == ("failed", "publish", "装配出错")

    monkeypatch.setitem(stages._STAGE_FUNCS, "publish", original)
    assert stages.requeue_failed(deps, RUN_ID, run_dir)["status"] == "queued"
    _advance_all(deps, run_dir)

    assert calls == ["write", "publish", "diagnose"], "续跑不重做已完成的写作阶段"
    with deps.db() as session:
        assert stage_store.stage_states(session, RUN_ID)["publish"].attempts == 2


def test_stage_left_running_by_killed_worker_is_rerun(env):
    deps, calls, _, run_dir = env
    stages.run_next_stage(deps, RUN_ID, run_dir)
    with deps.db.begin() as session:  # 模拟：publish 开始后 Worker 被杀，没来得及收尾
        stage_store.begin_stage(session, RUN_ID, "publish", stages._now())

    assert stages.pending_stages(deps, RUN_ID) == ["publish", "diagnose"]
    _advance_all(deps, run_dir)
    assert calls == ["write", "publish", "diagnose"]


def test_interrupted_finish_is_completed_on_redelivery(env, monkeypatch):
    deps, calls, _, run_dir = env
    real_finish = stages._finish

    def killed_mid_finish(run, run_dir):
        raise KeyboardInterrupt  # 模拟：收尾到一半 Worker 被杀

    monkeypatch.setattr(stages, "_finish", killed_mid_finish)
    stages.run_next_stage(deps, RUN_ID, run_dir)
    stages.run_next_stage(deps, RUN_ID, run_dir)
    with pytest.raises(KeyboardInterrupt):
        stages.run_next_stage(deps, RUN_ID, run_dir)
    assert stages.RunFiles(run_dir).load()["status"] != "delivered"

    monkeypatch.setattr(stages, "_finish", real_finish)
    assert stages.run_next_stage(deps, RUN_ID, run_dir) is None  # 重新投递的消息
    assert calls == ["write", "publish", "diagnose"], "不重做任何阶段"
    assert stages.RunFiles(run_dir).load()["status"] == "delivered"
    with deps.db() as session:
        assert session.get(Run, RUN_ID).status == "delivered"


def test_requeue_refuses_non_failed_run(env):
    deps, _, _, run_dir = env
    with pytest.raises(ValueError, match="失败"):
        stages.requeue_failed(deps, RUN_ID, run_dir)
