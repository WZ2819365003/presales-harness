"""阶段编排：顺序推进、失败留检查点、续跑跳过已完成阶段、中途被杀的阶段重跑。阶段函数用替身，不花钱。"""

from contextlib import nullcontext
from datetime import datetime

import pytest
from tests.support.runs import Sink, make_deps, scenario

from presales.domain.run_id import new_run_id
from presales.figures import images
from presales.llm.gateway import Gateway
from presales.pipeline import materials, stages
from presales.runtime.budget import BudgetExceededError
from presales.runtime.sessions import Ledger
from presales.storage import stage_store
from presales.storage.files import write_json
from presales.storage.ledger_db import Run
from presales.storage.run_queries import compare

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


def test_archive_failure_can_retry_just_finish(env, monkeypatch):
    deps, calls, _, run_dir = env
    stages.run_next_stage(deps, RUN_ID, run_dir)
    stages.run_next_stage(deps, RUN_ID, run_dir)

    def unavailable(*args):
        raise OSError("对象存储暂不可用")

    with monkeypatch.context() as patch:
        patch.setattr(stages, "sync_run", unavailable)
        with pytest.raises(stages.StageFailedError, match="对象存储"):
            stages.run_next_stage(deps, RUN_ID, run_dir)
    job = stages.RunFiles(run_dir).load()
    assert (job["status"], job["retry_phase"]) == ("failed", "finish")
    assert stages.pending_stages(deps, RUN_ID) == []
    assert stages.run_next_stage(deps, RUN_ID, run_dir) is None  # 重复投递不会擅自续跑
    stages.requeue_failed(deps, RUN_ID, run_dir)
    assert stages.run_next_stage(deps, RUN_ID, run_dir) is None
    job = stages.RunFiles(run_dir).load()
    assert job["status"] == "delivered" and "retry_phase" not in job
    assert calls == ["write", "publish", "diagnose"]


@pytest.mark.parametrize("error_type", [RuntimeError, BudgetExceededError])
def test_paused_run_syncs_cost_without_object_storage(env, monkeypatch, error_type):
    deps, _, _, run_dir = env
    old_write = stages._STAGE_FUNCS["write"]

    def pause(run):
        Ledger(run.files.work).record(call="写-1", role="writer", tokens={"output": 100}, cost=0.5)
        raise error_type("测试暂停")

    with monkeypatch.context() as patch:
        patch.setitem(stages._STAGE_FUNCS, "write", pause)
        patch.setattr(stages, "open_store", lambda _: pytest.fail("暂停账本不依赖对象存储"))
        with pytest.raises(stages.StageFailedError, match="测试暂停"):
            stages.run_next_stage(deps, RUN_ID, run_dir)
    with deps.db() as session:
        row = compare(session, [RUN_ID])[0]
        assert (row.calls, row.cost_yuan) == (1, 0.5)

    monkeypatch.setitem(stages._STAGE_FUNCS, "write", old_write)
    stages.requeue_failed(deps, RUN_ID, run_dir, budget_yuan=8)
    _advance_all(deps, run_dir)
    with deps.db() as session:
        row = compare(session, [RUN_ID])[0]
        assert (row.calls, row.cost_yuan) == (1, 0.5)


@pytest.mark.parametrize("writer", ["doubao", "deepseek"])
def test_mini_images_are_metered_when_local_ark_is_unavailable(env, monkeypatch, writer):
    deps, _, _, run_dir = env
    run = stages._Run(RUN_ID, stages.RunFiles(run_dir), deps)
    work = run.files.work
    work.mkdir(exist_ok=True)
    write_json(work / "figure-jobs.json", {"11": {"caption": "离线图", "prompt": "离线图"}})
    write_json(work / "figure-policy.json", {"mode": "generate"})
    monkeypatch.setattr(stages, "load_local_ark", lambda: None)
    gateway = Gateway("http://127.0.0.1", "")
    monkeypatch.setattr(stages, "serve_gateway", lambda **_: nullcontext(gateway))
    monkeypatch.setattr(stages.opencode, "write_config", lambda *args: None)
    monkeypatch.setattr(stages.opencode, "server_env", lambda *args: None)
    monkeypatch.setattr(stages.opencode, "OpencodeServer", lambda *args: nullcontext(None))
    png = images.placeholder_png("离线图", "11")
    generated = []

    def fake(prompt):
        generated.append(prompt)
        return png, {"model": "fake Mini"}

    monkeypatch.setattr(stages.mini_bridge, "generate_image", fake)
    # 预算放不下一张图：发起之前就停，不调用接口、不花钱
    with (
        stages._writer_pool(run, {"writer": writer, "budget_yuan": 0.01}) as (_, generator),
        pytest.raises(BudgetExceededError, match="未发起"),
    ):
        images.render(work, "11", run_dir / "cache", generator=generator)
    assert generated == []
    assert Ledger(work).spent() == 0
    # 放得下：照常生成、记账，计入当天累计
    with stages._writer_pool(run, {"writer": writer, "budget_yuan": 1.0}) as (_, generator):
        images.render(work, "11", run_dir / "cache", generator=generator)
    assert generated == ["离线图"]
    assert Ledger(work).spent() == deps.config.pricing.image_yuan
    assert deps.daily.total == deps.config.pricing.image_yuan


def test_budget_overrun_halts_and_raised_budget_resumes(env, monkeypatch):
    from presales.runtime.budget import BudgetExceededError

    deps, calls, _, run_dir = env
    original = stages._STAGE_FUNCS["write"]

    def overspend(run):
        raise BudgetExceededError("本轮已花约 5.20 元，超过单轮预算 5.00 元")

    monkeypatch.setitem(stages._STAGE_FUNCS, "write", overspend)
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, RUN_ID, run_dir)
    job = stages.RunFiles(run_dir).load()
    assert job["status"] == "budget_halted"
    with deps.db() as session:
        checkpoint = stage_store.stage_states(session, RUN_ID)["write"].checkpoint
        assert checkpoint is not None and checkpoint["budget"] is True

    monkeypatch.setitem(stages._STAGE_FUNCS, "write", original)
    stages.requeue_failed(deps, RUN_ID, run_dir, budget_yuan=8.0)
    assert stages.RunFiles(run_dir).load()["budget_yuan"] == 8.0
    _advance_all(deps, run_dir)
    assert stages.RunFiles(run_dir).load()["status"] == "delivered"


def test_meter_uses_run_budget_and_counts_previous_spend(env):
    from presales.runtime.sessions import Ledger

    deps, _, _, run_dir = env
    stages.RunFiles(run_dir).update(budget_yuan=3.5)
    Ledger(run_dir / "workspace").record(call="写-1", role="writer", tokens={}, cost=1.25)
    run = stages._Run(RUN_ID, stages.RunFiles(run_dir), deps)

    meter = stages._meter(run, stages.RunFiles(run_dir).load())

    assert (meter.limits.per_run, meter.spent) == (3.5, 1.25)
    assert meter.limits.per_day == deps.config.budget.per_day_yuan


def test_new_run_carries_an_estimate(env):
    _, _, _, run_dir = env
    guess = stages.RunFiles(run_dir).load()["estimate"]
    assert guess["yuan"] > 0
    assert "兜底" in guess["basis"], "临时账本里没有历史真实运行，用兜底单价"


def test_estimate_uses_history_of_real_runs(env):
    from presales.storage.ledger_db import ModelCall

    deps, _, _, _ = env
    with deps.db.begin() as session:
        run = session.get(Run, RUN_ID)
        run.body_chars = 10_000
        session.add(ModelCall(
            run_id=RUN_ID, at=stages._now(), label="写", role="writer", slots={},
            message_chars=1, input_tokens=100_000, cache_read_tokens=0, output_tokens=10_000,
        ))  # fmt: skip

    guess = stages.estimate_cost(deps, "doubao", 20_000, "placeholder")

    assert "1 轮 doubao 真实运行" in guess.basis
    assert guess.text_yuan == pytest.approx(0.9 / 10 * 20, abs=0.01)  # 0.9 元 / 万字 → 2 万字
    assert guess.image_yuan == 0, "占位图不花钱"


def test_each_stage_emits_a_span(env):
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    deps, _, _, run_dir = env
    _advance_all(deps, run_dir)

    spans = {s.name: s for s in exporter.get_finished_spans()}
    if not spans:
        pytest.skip("本进程已设置过别的 TracerProvider")
    assert {"stage write", "stage publish", "stage diagnose"} <= set(spans)
    attributes = spans["stage write"].attributes
    assert attributes is not None and attributes["presales.run_id"] == RUN_ID
