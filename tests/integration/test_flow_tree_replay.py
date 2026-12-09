"""容器树验收：用录制回放跑真实流水线（不花钱），主动注入故障，核对树和业务状态一致。

正常路径：开跑前只有大容器；规划后长出两批八节；配图、章节闸、出件步骤运行中长出；序号连续，可逐条重放。
故障路径（每种都要求：故障当下树如实反映，续跑后整棵树完成，且与执行账本、检查点一致）：

- 真实进程中断（os._exit，没有任何出错事件）：Worker 重投后新尝试接管，遗留的“进行中”标为中断；
- 批次检查点写成前进程中断：这一批不显示完成；
- 过期执行者：被接管后旧尝试的事件拒收；
- 生图失败、章节闸不放行、出件步骤失败、下载元数据写入失败、归档失败、预算暂停；
- 交付状态已提交、status.json 还没改时进程中断；
- 投影代码出错：来源照记、树标落后，随后整棵重建追上；
- 历史运行（没有基线）不会被半路建树。
"""

import json
import multiprocessing
import os
import random

import pytest
from tests.integration.test_stages_replay import CASSETTE, SCENARIO
from tests.support.runs import make_deps

from presales import flow_projection
from presales.domain import run_events as ag
from presales.domain.run_id import new_run_id
from presales.flowtree import core
from presales.pipeline import stages
from presales.probe.journal import catch_up
from presales.settings import PROJECT_ROOT
from presales.storage import flow_store, stage_store
from presales.storage.ledger_db import Run

pytestmark = pytest.mark.replay
FIXTURE = PROJECT_ROOT / "frontend/src/flowtree/fixtures/presales-replay.json"


# ---- 工具 --------------------------------------------------------------------


def _run_id(name):
    from datetime import datetime

    return new_run_id(datetime(2026, 12, 2).astimezone(), name.encode().ljust(10, b"_")[:10])


def _create(root, name):
    deps = make_deps(root)
    run_id = _run_id(name)
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000}
    stages.create_run(deps, stages.NewRun(scenario, run_id, stages.ReplaySource(CASSETTE)), {})
    return deps, run_id, deps.settings.projects_dir / run_id


def _attach(root, name):
    """另一个进程（或重启后的 Worker）连同一个库、同一个运行目录。"""
    deps = make_deps(root)
    run_id = _run_id(name)
    return deps, run_id, deps.settings.projects_dir / run_id


def _tree(deps, run_id):
    catch_up(deps.db, run_id)
    return flow_store.snapshot(deps.db, run_id)["event"]["snapshot"]


def _events(deps, run_id):
    catch_up(deps.db, run_id)
    return flow_store.events_after(deps.db, run_id, 0, limit=10_000)


def _to_end(deps, run_id, run_dir):
    while stages.run_next_stage(deps, run_id, run_dir) is not None:
        pass


def _retry_to_end(deps, run_id, run_dir):
    stages.requeue_failed(deps, run_id, run_dir, budget_yuan=100)
    _to_end(deps, run_id, run_dir)


def _assert_complete_and_consistent(deps, run_id, run_dir):
    """终态一致：树完成 = 业务已交付；每个节点都结束；序号连续、可逐条重放到库里的树。"""
    tree = _tree(deps, run_id)
    assert tree["status"] == "done"
    assert "sync" not in tree
    unfinished = [(n["id"], n["status"]) for n in tree["nodes"].values()
                  if n["status"] not in core.FINISHED]  # fmt: skip
    assert not unfinished
    assert stages.RunFiles(run_dir).load()["status"] == stages.DELIVERED
    with deps.db() as session:
        assert session.get(Run, run_id).status == stages.DELIVERED
        assert all(s.status == "done" for s in stage_store.stage_states(session, run_id).values())
    events = _events(deps, run_id)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    replica = core.Replica()
    for envelope in events:
        assert replica.receive(envelope) == "applied"
    assert replica.state == tree
    return tree


def _once(predicate):
    """第一次满足条件时触发，之后不再触发（模拟一次性故障）。"""
    fired = []

    def check(*args):
        if not fired and predicate(*args):
            fired.append(True)
            return True
        return False

    return check


def _in_child(target, *args):
    """在独立进程里执行；进程用 os._exit 死掉时没有任何清理和出错事件，最接近 Worker 被杀。"""
    ctx = multiprocessing.get_context("spawn")
    proc = ctx.Process(target=target, args=args)
    proc.start()
    proc.join(300)
    return proc.exitcode


# 子进程入口（spawn 需要模块级函数）


def _child_kill_in_wave_two(root, name):
    from presales.agents import writer

    deps, run_id, run_dir = _attach(root, name)
    real = writer.write_section

    def die(ctx, spec, *args, **kwargs):
        if spec.key == "22":
            os._exit(9)
        return real(ctx, spec, *args, **kwargs)

    writer.write_section = die
    stages.run_next_stage(deps, run_id, run_dir)


def _child_kill_before_wave_checkpoint(root, name):
    from presales.pipeline import materials

    deps, run_id, run_dir = _attach(root, name)
    real = materials._save_waves

    def die(ctx, value, written, done, **kwargs):
        if 2 in done:
            os._exit(9)
        return real(ctx, value, written, done, **kwargs)

    materials._save_waves = die
    stages.run_next_stage(deps, run_id, run_dir)


def _child_kill_after_delivered_commit(root, name):
    deps, run_id, run_dir = _attach(root, name)
    real = stages.RunFiles.update

    def die(self, **fields):
        if fields.get("status") == stages.DELIVERED:
            os._exit(9)
        return real(self, **fields)

    stages.RunFiles.update = die
    _to_end(deps, run_id, run_dir)


# ---- 正常路径 ----------------------------------------------------------------


def test_baseline_is_drawn_before_the_run_starts(tmp_path):
    deps, run_id, _ = _create(tmp_path, "baseline")
    catch_up(deps.db, run_id)
    first = flow_store.snapshot(deps.db, run_id)
    tree = first["event"]["snapshot"]
    assert first["seq"] == 1 and tree["status"] == "declared"
    assert not [n for n in tree["nodes"].values() if n.get("parent") == "writing"]
    assert {"plan->writing", "publish->word", "fig:calc->gates"} <= set(tree["edges"])


def test_clean_run_grows_every_dynamic_container(tmp_path):
    deps, run_id, run_dir = _create(tmp_path, "full")
    _to_end(deps, run_id, run_dir)
    tree = _assert_complete_and_consistent(deps, run_id, run_dir)
    nodes = tree["nodes"]

    def kids(parent):
        return sorted(i for i, n in nodes.items() if n.get("parent") == parent)

    assert kids("writing") == ["wave:1", "wave:2"]
    assert len([i for i in nodes if i.startswith("sec:")]) == 8
    assert kids("fig:technical") == ["img:11", "img:21", "img:22"]
    assert kids("fig:calc") == ["img:31", "img:32", "img:41"]
    assert kids("fig:inline"), "正文插图运行中长出"
    assert all(nodes[i]["meta"]["text"] for i in kids("fig:inline")), "图位绑定定稿正文指纹"
    assert kids("gates") == ["gate:01", "gate:02", "gate:03", "gate:04"]
    assert len(kids("release")) == 4
    assert nodes["word"]["status"] == "done" and nodes["finish"]["status"] == "done"
    if os.environ.get("PRESALES_WRITE_FLOW_FIXTURE"):
        sample = {"name": "售前方案（录制回放）", "events": _events(deps, run_id)}
        FIXTURE.write_text(json.dumps(sample,
                                      ensure_ascii=False, indent=1))  # fmt: skip


def test_duplicates_gaps_and_reconnect_converge(tmp_path):
    deps, run_id, run_dir = _create(tmp_path, "dupes")
    _to_end(deps, run_id, run_dir)
    events = _events(deps, run_id)
    final = flow_store.snapshot(deps.db, run_id)
    rng = random.Random(7)  # noqa: S311 - 只用来造可复现的重复投递
    noisy = []
    for envelope in events:
        noisy.append(envelope)
        if rng.random() < 0.4:
            noisy.append(rng.choice(noisy))
    replica = core.Replica()
    for envelope in noisy:
        assert replica.receive(envelope) in ("applied", "duplicate")
    assert replica.state == final["event"]["snapshot"]

    replica = core.Replica()
    # 挑一条后面紧跟增量的增量：紧跟整版快照的缺口会被快照直接补上，不需要重同步
    later = events[len(events) // 2 :]
    gap = next(
        e["seq"]
        for e, after in zip(later, later[1:], strict=False)
        if e["event"]["type"] == after["event"]["type"] == "STATE_DELTA"
    )
    assert "resync" in [replica.receive(e) for e in events if e["seq"] != gap]
    assert replica.receive(final) == "applied"
    assert replica.state == final["event"]["snapshot"]


# ---- 真实进程中断与接管 ------------------------------------------------------


def test_worker_killed_mid_wave_is_taken_over_by_a_new_attempt(tmp_path):
    _create(tmp_path, "killed")
    assert _in_child(_child_kill_in_wave_two, tmp_path, "killed") == 9
    deps, run_id, run_dir = _attach(tmp_path, "killed")
    dead = _tree(deps, run_id)
    assert dead["status"] == "running", "进程被杀没有出错事件：树停在进行中"
    assert dead["nodes"]["write"]["status"] == "running"
    assert dead["nodes"]["wave:1"]["status"] == "done", "第一批检查点已写成"
    assert dead["nodes"]["wave:2"]["status"] != "done"

    # Worker 重投：status.json 仍是 writing，不会再发 RUN_STARTED；新尝试接管
    _to_end(deps, run_id, run_dir)
    tree = _assert_complete_and_consistent(deps, run_id, run_dir)
    assert tree["nodes"]["write"]["attempt"] == 2
    sources = flow_store.sources(deps.db, run_id)
    planned = [s["body"]["value"] for s in sources if s["body"].get("name") == "work.planned"]
    assert len(planned) == 2
    for order in planned[-1]["reused_waves"]:  # 恢复快照与检查点一致：复用的批次标“复用”
        assert tree["nodes"][f"wave:{order}"]["status"] == "reused"
    takeover = [s for s in sources if s["body"].get("stepName") == "stage:write"
                and s["body"].get("metadata", {}).get("attempt") == 2]  # fmt: skip
    assert takeover and takeover[0]["outcome"] == "applied"


def test_kill_before_wave_checkpoint_never_shows_the_wave_done(tmp_path):
    _create(tmp_path, "nockpt")
    assert _in_child(_child_kill_before_wave_checkpoint, tmp_path, "nockpt") == 9
    deps, run_id, run_dir = _attach(tmp_path, "nockpt")
    dead = _tree(deps, run_id)
    sections = [n for n in dead["nodes"].values() if n.get("parent") == "wave:2"]
    assert all(n["status"] == "done" for n in sections), "第二批各节都已通过"
    assert dead["nodes"]["wave:2"]["status"] != "done", "检查点没写成，这一批不算完成"
    _to_end(deps, run_id, run_dir)
    _assert_complete_and_consistent(deps, run_id, run_dir)


def test_stale_executor_events_are_rejected(tmp_path):
    deps = make_deps(tmp_path)
    flow_projection.declare_baseline(deps.db, "F", strict=True)

    def send(event, writer):
        flow_projection.observe(deps.db, "F", event, strict=True, writer=writer)

    send(ag.step_started("stage:write", attempt=1), "write#1")
    send(ag.step_started("material"), "write#1")
    send(ag.step_started("stage:write", attempt=2), "write#2")
    tree = _tree(deps, "F")
    assert tree["nodes"]["material"]["status"] == "failed", "上一次尝试遗留的进行中标为中断"
    assert tree["lease"]["token"] == "write#2"  # noqa: S105 - 执行者标识，不是密码
    send(ag.step_finished("material", sections=8), "write#1")  # 旧执行者还在跑
    send(ag.step_started("stage:write", attempt=1), "write#1")  # 迟到的旧开始
    assert _tree(deps, "F") == tree
    outcomes = [s["outcome"] for s in flow_store.sources(deps.db, "F")]
    assert outcomes[-2:] == ["rejected", "rejected"]


def test_crash_after_delivered_commit_before_status_file(tmp_path):
    _create(tmp_path, "delivered")
    assert _in_child(_child_kill_after_delivered_commit, tmp_path, "delivered") == 9
    deps, run_id, run_dir = _attach(tmp_path, "delivered")
    assert _tree(deps, run_id)["status"] == "done", "状态文件更新前，读端可从已提交账本恢复终态"
    with deps.db() as session:
        assert session.get(Run, run_id).status == stages.DELIVERED
    assert stages.RunFiles(run_dir).load()["status"] != stages.DELIVERED
    _to_end(deps, run_id, run_dir)  # 重投：把收尾重做一遍
    _assert_complete_and_consistent(deps, run_id, run_dir)


# ---- 可捕获的故障：失败当下如实反映，续跑后完成 --------------------------------


def _fail_then_finish(tmp_path, monkeypatch, name, patch):
    deps, run_id, run_dir = _create(tmp_path, name)
    patch(monkeypatch)
    with pytest.raises(stages.StageFailedError):
        _to_end(deps, run_id, run_dir)
    failed = _tree(deps, run_id)
    assert failed["status"] == "failed"
    assert not [n for n in failed["nodes"].values() if n["status"] in core.LIVE]
    _retry_to_end(deps, run_id, run_dir)
    return failed, _assert_complete_and_consistent(deps, run_id, run_dir)


def test_figure_failure(tmp_path, monkeypatch):
    from presales.figures import images

    def patch(mp):
        real, hit = images.render, _once(lambda slot: slot == "21")

        def render(work, slot, *args, **kwargs):
            if hit(slot):
                raise images.FigureError("模拟：生图服务返回空图")
            return real(work, slot, *args, **kwargs)

        mp.setattr(images, "render", render)

    failed, final = _fail_then_finish(tmp_path, monkeypatch, "figure", patch)
    assert failed["nodes"]["img:21"]["status"] == "failed"
    assert failed["nodes"]["write"]["status"] == "failed"
    assert final["nodes"]["write"]["attempt"] == 2
    assert final["nodes"]["img:21"]["status"] in ("done", "reused")


def test_gate_block_releases_the_chapter_as_draft(tmp_path, monkeypatch):
    """章写后钩子不放行时按初稿放行：本轮照常出 Word，原因留在回执和事件里，续跑不重查。"""
    from presales.runtime import harness_hooks

    deps, run_id, run_dir = _create(tmp_path, "gate")
    real = harness_hooks.commit_chapter

    def commit(work, key):
        if key == "02":
            raise harness_hooks.HookBlockedError("模拟：第二章数字与测算表不一致")
        return real(work, key)

    monkeypatch.setattr(harness_hooks, "commit_chapter", commit)
    _to_end(deps, run_id, run_dir)
    final = _assert_complete_and_consistent(deps, run_id, run_dir)
    assert final["nodes"]["gate:01"]["status"] == "done"
    assert final["nodes"]["gate:02"]["status"] == "done"
    assert final["nodes"]["gate:02"]["meta"]["statusLabel"] == "按初稿放行"
    assert "不一致" in final["nodes"]["gate:02"]["message"]["text"]
    assert final["nodes"]["gate:01"]["meta"]["check"] == "检查通过"
    work = run_dir / "workspace"
    receipt = json.loads((work / "logs/chapter-02-hooks.json").read_text())
    assert "不一致" in receipt["released_with"]
    assert harness_hooks.chapter_checked(work, "02"), "放行回执续跑时可复用"
    draft, candidate = harness_hooks.chapter_paths(work, "02")
    assert draft.read_bytes() == candidate.read_bytes()
    events = json.loads((run_dir / "status.json").read_text())["events"]
    assert any(e["label"] == "放行" and "第 02 章" in e["message"] for e in events)

    from presales.storage.node_outputs import load_outputs

    with deps.db() as session:
        nodes = {r.node: r for r in load_outputs(session, run_id)}
    assert [n for n in nodes if "." not in n] == ["1", "2", "3", "4", "5"]
    assert nodes["1.3"].text and nodes["2.1"].text and nodes["2.2"].text
    assert nodes["3.1"].title == "第一批" and nodes["3.2"].title == "第二批"
    assert nodes["3.1.1"].source.endswith("section-11.json") and nodes["3.1.1"].text
    assert nodes["3.2.1"].source.endswith("section-12.json")
    gate = next(r for r in nodes.values() if r.parent == "4" and "按初稿放行" in (r.text or ""))
    assert "不一致" in gate.text
    assert nodes["5.1"].text


def test_release_step_fails(tmp_path, monkeypatch):
    from presales.runtime import harness

    def patch(mp):
        real, hit = harness.run_gate, _once(lambda args: args == ("run", "p4"))

        def gate(work, name, *args):
            if hit(args):
                raise harness.GateFailedError("模拟：p4 发布前检查阻断")
            return real(work, name, *args)

        mp.setattr(harness, "run_gate", gate)

    failed, final = _fail_then_finish(tmp_path, monkeypatch, "release", patch)
    assert failed["nodes"]["step:p3"]["status"] == "done"
    assert failed["nodes"]["step:p4"]["status"] == "failed"
    assert failed["nodes"]["word"]["status"] == "declared"
    assert final["nodes"]["step:p4"]["status"] == "done"


def test_word_is_not_ready_until_download_metadata_is_saved(tmp_path, monkeypatch):
    def patch(mp):
        real, hit = stages.RunFiles.update, _once(lambda fields: "filename" in fields)

        def update(self, **fields):
            if hit(fields):
                raise OSError("模拟：磁盘写满，文件名没写进 status.json")
            return real(self, **fields)

        mp.setattr(stages.RunFiles, "update", update)

    failed, _ = _fail_then_finish(tmp_path, monkeypatch, "wordmeta", patch)
    assert failed["nodes"]["word"]["status"] == "declared", "Word 已复制但下载接口还不能用"


def test_archive_failure_retries_only_the_finish(tmp_path, monkeypatch):
    deps, run_id, run_dir = _create(tmp_path, "archive")
    real, hit = stages._register_run, _once(lambda *_: True)

    def register(*args):
        if hit():
            raise RuntimeError("模拟：归档时数据库断开")
        return real(*args)

    monkeypatch.setattr(stages, "_register_run", register)
    with pytest.raises(stages.StageFailedError):
        _to_end(deps, run_id, run_dir)
    failed = _tree(deps, run_id)
    assert failed["nodes"]["word"]["status"] == "done", "Word 早已可下载"
    assert failed["nodes"]["finish"]["status"] == "failed"
    assert failed["status"] == "failed"
    _retry_to_end(deps, run_id, run_dir)
    final = _assert_complete_and_consistent(deps, run_id, run_dir)
    assert final["nodes"]["finish"]["attempt"] == 2


def test_budget_halt(tmp_path, monkeypatch):
    from presales.agents import writer
    from presales.runtime.budget import BudgetExceededError

    def patch(mp):
        real, hit = writer.write_section, _once(lambda key: key == "31")

        def write(ctx, spec, *args, **kwargs):
            if hit(spec.key):
                raise BudgetExceededError("模拟：本轮已花 0.80 元，超过预算")
            return real(ctx, spec, *args, **kwargs)

        mp.setattr(writer, "write_section", write)

    failed, _ = _fail_then_finish(tmp_path, monkeypatch, "budget", patch)
    assert failed["status"] == "failed"
    assert "预算暂停" in failed["nodes"]["write"]["message"]["text"]


# ---- 投影出错与历史运行 ------------------------------------------------------


def test_projection_bug_marks_the_tree_behind_then_rebuilds(tmp_path, monkeypatch):
    clean_deps, clean_id, clean_dir = _create(tmp_path / "clean", "clean")
    _to_end(clean_deps, clean_id, clean_dir)
    clean = _tree(clean_deps, clean_id)

    deps, run_id, run_dir = _create(tmp_path / "bug", "bug")
    real, hit = flow_projection._work_planned, _once(lambda *_: True)
    real_record, seen = flow_store.record, []

    def buggy(value):
        if hit():
            raise KeyError("模拟：投影代码的 bug")
        return real(value)

    def watch(db, flow_id, source, project, **kwargs):
        envelope = real_record(db, flow_id, source, project, **kwargs)
        snap = flow_store.snapshot(db, flow_id)
        if snap and snap["event"]["snapshot"].get("sync"):
            seen.append(snap["event"]["snapshot"]["sync"])
        return envelope

    monkeypatch.setattr(flow_projection, "_work_planned", buggy)
    monkeypatch.setattr(flow_store, "record", watch)
    _to_end(deps, run_id, run_dir)
    catch_up(deps.db, run_id)
    assert seen and seen[0]["status"] == "behind", "投影出错：树标落后而不是悄悄丢事件"
    outcomes = {s["outcome"] for s in flow_store.sources(deps.db, run_id)}
    assert not outcomes & {"failed", "pending"}, "重建后全部来源都已投影"
    tree = _assert_complete_and_consistent(deps, run_id, run_dir)

    def shape(t):
        return {i: (n["parent"], n["status"]) for i, n in t["nodes"].items()}

    assert shape(tree) == shape(clean), "重建出的树和一次跑通的一样"


def test_historical_run_without_baseline_gets_no_half_tree(tmp_path):
    deps = make_deps(tmp_path)
    flow_projection.observe(deps.db, "OLD", ag.step_started("stage:publish", attempt=1),
                            strict=True, writer="publish#1")  # fmt: skip
    assert flow_store.snapshot(deps.db, "OLD") is None
    assert flow_store.sources(deps.db, "OLD") == []


def test_same_event_id_is_recorded_once(tmp_path):
    deps = make_deps(tmp_path)
    flow_projection.declare_baseline(deps.db, "F", strict=True)
    event = ag.step_started("material")
    for _ in range(2):
        flow_projection.observe(deps.db, "F", event, strict=True, event_id="same")
    assert [s["src_seq"] for s in flow_store.sources(deps.db, "F")] == [1, 2]
    flow_projection.observe(deps.db, "F", ag.step_finished("material"), strict=True)
    flow_projection.observe(deps.db, "F", event, strict=True, event_id="same")
    assert _tree(deps, "F")["nodes"]["material"]["status"] == "done", "重投旧事件不会拉回进行中"


# ---- 锁丢了的旧 Worker：业务侧也不许再写 ------------------------------------


STALE_EXIT = 42


def _child_frozen_then_resumed(root, name):
    """旧 Worker：写到第二批前卡住（像锁丢了还没察觉），放行后接着跑。

    被接管时应以 STALE_EXIT 退出。
    """
    import time
    from pathlib import Path

    from presales.agents import writer
    from presales.storage.stage_store import StaleAttemptError

    deps, run_id, run_dir = _attach(root, name)
    real, flag = writer.write_section, Path(root)

    def wait_before_wave_two(ctx, spec, *args, **kwargs):
        if spec.key.endswith("2"):
            (flag / "frozen").touch()
            for _ in range(600):
                if (flag / "go").exists():
                    break
                time.sleep(0.2)
        return real(ctx, spec, *args, **kwargs)

    writer.write_section = wait_before_wave_two
    try:
        stages.run_next_stage(deps, run_id, run_dir)
    except StaleAttemptError:
        os._exit(STALE_EXIT)
    os._exit(0)


def _business_state(deps, run_id, run_dir):
    from presales.storage.ledger_db import Event

    with deps.db() as session:
        rows = stage_store.stage_states(session, run_id)
        return {
            "status_file": stages.RunFiles(run_dir).load()["status"],
            "file_events": len(stages.RunFiles(run_dir).load()["events"]),
            "runs_status": session.get(Run, run_id).status,
            "stages": {k: (v.status, v.attempts) for k, v in rows.items()},
            "db_events": session.query(Event).filter_by(run_id=run_id).count(),
            "tree": _tree(deps, run_id),
        }


def test_stale_worker_cannot_write_business_state_after_takeover(tmp_path):
    import time

    _create(tmp_path, "stale")
    ctx = multiprocessing.get_context("spawn")
    old = ctx.Process(target=_child_frozen_then_resumed, args=(tmp_path, "stale"))
    old.start()
    for _ in range(600):
        if (tmp_path / "frozen").exists():
            break
        time.sleep(0.2)
    assert (tmp_path / "frozen").exists(), "旧 Worker 没有卡在第二批前"

    # 锁过期，新 Worker 接管：撰写第 2 次尝试跑完
    deps, run_id, run_dir = _attach(tmp_path, "stale")
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    before = _business_state(deps, run_id, run_dir)
    assert before["stages"]["write"] == ("done", 2)

    (tmp_path / "go").touch()  # 旧 Worker 醒过来，继续写第二批
    old.join(300)
    assert old.exitcode == STALE_EXIT, "旧 Worker 应在下一条事件处发现被接管并退出"
    assert _business_state(deps, run_id, run_dir) == before, "旧 Worker 没有改动任何业务状态"

    _to_end(deps, run_id, run_dir)
    _assert_complete_and_consistent(deps, run_id, run_dir)


def test_stale_attempt_cannot_close_the_stage(tmp_path):
    deps, run_id, run_dir = _create(tmp_path, "closing")
    with deps.db.begin() as session:
        first = stage_store.begin_stage(session, run_id, "write", stages._now())
    with deps.db.begin() as session:
        stage_store.begin_stage(session, run_id, "write", stages._now())  # 新尝试接管
    with pytest.raises(stage_store.StaleAttemptError), deps.db.begin() as session:
        stage_store.end_stage(session, run_id, "write", stages._now(), {"ok": True}, first)
    with deps.db() as session:
        row = stage_store.stage_states(session, run_id)["write"]
        assert (row.status, row.attempts) == ("running", 2), "旧尝试不能把阶段记成完成"
