"""真实流水线按阶段跑：回放写作 → 检查点 → 发布 Word → 诊断 → 账本。不调用模型或生图接口。"""

import json
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import pytest
from tests.support.runs import make_deps

from presales.domain.run_id import new_run_id
from presales.pipeline import stages
from presales.settings import PROJECT_ROOT
from presales.storage import stage_store
from presales.storage.ledger_db import ModelCall, Run

pytestmark = pytest.mark.replay
CASSETTE = PROJECT_ROOT / "tests/cassettes/biopharma-20k.jsonl"
SCENARIO = PROJECT_ROOT / "config/scenarios/biopharma.json"
RUN_ID = new_run_id(datetime.now().astimezone(), b"\x02" * 10)


def test_replayed_run_publishes_word_through_stages(tmp_path):
    deps = make_deps(tmp_path)
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000}
    new = stages.NewRun(scenario, RUN_ID, stages.ReplaySource(CASSETTE))
    stages.create_run(deps, new, {"git_commit": "test"})
    run_dir = deps.settings.projects_dir / RUN_ID

    assert stages.run_next_stage(deps, RUN_ID, run_dir) == "publish"
    assert (run_dir / "workspace/logs/checkpoint-write.json").is_file()
    assert stages.run_next_stage(deps, RUN_ID, run_dir) == "diagnose"
    assert stages.run_next_stage(deps, RUN_ID, run_dir) is None

    job = stages.RunFiles(run_dir).load()
    assert job["status"] == "delivered", job.get("error")
    word = run_dir / "交付" / job["filename"]
    with ZipFile(word) as archive:
        assert archive.read("word/document.xml")
    assert (run_dir / "诊断/诊断.json").is_file()
    with deps.db() as session:
        assert session.get(Run, RUN_ID).status == "delivered"
        calls = session.query(ModelCall).filter_by(run_id=RUN_ID).all()
        assert calls and all(c.replayed for c in calls), "回放调用全部来自录制"
        states = stage_store.stage_states(session, RUN_ID)
        assert all(s.status == "done" for s in states.values())


def _replayed_run(tmp_path, name):
    deps = make_deps(tmp_path / name)
    run_id = new_run_id(datetime.now().astimezone(), name.encode().ljust(10, b"_")[:10])
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000}
    stages.create_run(deps, stages.NewRun(scenario, run_id, stages.ReplaySource(CASSETTE)), {})
    return deps, run_id, deps.settings.projects_dir / run_id


def test_crash_in_second_wave_resumes_from_wave_checkpoint(tmp_path, monkeypatch):
    from presales.agents import writer

    deps, run_id, run_dir = _replayed_run(tmp_path, "whole")
    stages.run_next_stage(deps, run_id, run_dir)
    whole = json.loads((run_dir / "workspace/logs/checkpoint-write.json").read_text())

    deps, run_id, run_dir = _replayed_run(tmp_path, "crashed")
    real = writer.write_section
    written = []
    crashed = []

    def crash_once(ctx, spec, *args, **kwargs):
        if spec.key.endswith("2") and not crashed:
            crashed.append(spec.key)
            raise RuntimeError("模拟：第二批写到一半 Worker 死了")
        written.append(spec.key)
        return real(ctx, spec, *args, **kwargs)

    monkeypatch.setattr(writer, "write_section", crash_once)
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    assert (run_dir / "workspace/logs/checkpoint-waves.json").is_file()
    first_try = list(written)

    stages.requeue_failed(deps, run_id, run_dir)
    written.clear()
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"

    assert all(k.endswith("1") for k in first_try[:4]), "第一次先写完第一批"
    assert written and all(k.endswith("2") for k in written), "续跑只写第二批"
    resumed = json.loads((run_dir / "workspace/logs/checkpoint-write.json").read_text())
    assert resumed["sections"] == whole["sections"], "续写结果与一口气写完逐字相同"


def test_images_failure_after_writing_reuses_final_drafts(tmp_path, monkeypatch):
    from presales.agents import writer
    from presales.figures import placement

    deps, run_id, run_dir = _replayed_run(tmp_path, "image-fail")

    def unavailable(*args, **kwargs):
        raise placement.FigurePlacementError("模拟插图失败")

    with monkeypatch.context() as patch:
        patch.setattr(placement, "render_marked", unavailable)
        with pytest.raises(stages.StageFailedError, match="模拟插图失败"):
            stages.run_next_stage(deps, run_id, run_dir)
    saved = json.loads((run_dir / "workspace/logs/checkpoint-waves.json").read_text())
    assert saved["complete"] and len(saved["bodies"]) == 8
    monkeypatch.setattr(writer, "write_section", lambda *a, **kw: pytest.fail("正文不应重写"))
    stages.requeue_failed(deps, run_id, run_dir)
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"


def test_replayed_run_emits_valid_ag_ui_events(tmp_path):
    """运行看板靠结构化事件还原状态：每条都要符合 AG-UI 官方模型，并且覆盖整条流水线。"""
    import os

    from ag_ui.core import Event
    from pydantic import TypeAdapter

    from presales.storage.ledger_db import Event as EventRow

    deps, run_id, run_dir = _replayed_run(tmp_path, "agui")
    while stages.run_next_stage(deps, run_id, run_dir):
        pass
    events = stages.RunFiles(run_dir).load()["events"]
    structured = [e["ag"] for e in events if "ag" in e]

    adapter = TypeAdapter(Event)
    for ag in structured:
        adapter.validate_python(ag)  # 字段名、类型都要过官方校验

    kinds = [a["type"] for a in structured]
    steps = lambda kind: [a["stepName"] for a in structured if a["type"] == kind]  # noqa: E731
    customs = lambda name: [a["value"] for a in structured if a.get("name") == name]  # noqa: E731
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
    assert steps("STEP_STARTED")[:2] == ["stage:write", "material"]
    for stage in ("write", "publish", "diagnose"):
        assert f"stage:{stage}" in steps("STEP_FINISHED")
    assert "plan" in steps("STEP_FINISHED")
    sections = {s for s in steps("STEP_FINISHED") if s.startswith("section:")}
    assert len(sections) == 8, sections
    assert {s for s in steps("STEP_STARTED") if s.startswith("section:")} == sections
    ledger = (run_dir / "workspace/logs/context-ledger.jsonl").read_text().splitlines()
    assert len(customs("model.call")) == len(ledger), "每次模型调用都有一条事件"
    assert customs("figure") and customs("delivered")
    assert all(a["timestamp"] > 0 for a in structured)

    with deps.db() as session:
        query = session.query(EventRow).filter(EventRow.run_id == run_id)
        rows = query.filter(EventRow.kind.isnot(None)).all()
        assert len(rows) == len(structured), "结构化事件也进了数据库"

    # 给前端测试用的样本：PRESALES_WRITE_EVENT_FIXTURE=路径 时写出（不带时间，便于比对）
    target = os.environ.get("PRESALES_WRITE_EVENT_FIXTURE")
    if target:
        keep = ("label", "message", "seq", "ag", "time")
        sample = [{k: e[k] for k in keep if k in e} for e in events]
        Path(target).write_text(json.dumps(sample, ensure_ascii=False, indent=1))


def _gated_run(tmp_path, name):
    deps = make_deps(tmp_path / name)
    run_id = new_run_id(datetime.now().astimezone(), name.encode().ljust(10, b"_")[:10])
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000, "outline_gate": True}
    stages.create_run(deps, stages.NewRun(scenario, run_id, stages.ReplaySource(CASSETTE)), {})
    return deps, run_id, deps.settings.projects_dir / run_id


def test_outline_gate_stops_before_writing_and_resumes_on_confirm(tmp_path, monkeypatch):
    from presales.agents import writer
    from presales.figures import placement

    deps, run_id, run_dir = _gated_run(tmp_path, "gate")
    written, drawn = [], []
    real_write, real_draw = writer.write_section, placement.render_technical

    def write(ctx, spec, *a, **k):
        written.append(spec.key)
        return real_write(ctx, spec, *a, **k)

    def draw(work, slot, *a, **k):
        drawn.append(slot)
        return real_draw(work, slot, *a, **k)

    monkeypatch.setattr(writer, "write_section", write)
    monkeypatch.setattr(placement, "render_technical", draw)

    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    job = stages.RunFiles(run_dir).load()
    assert job["status"] == stages.OUTLINE_REVIEW
    assert written == [] and drawn == [], "确认前不写正文、不配图"
    saved = json.loads((run_dir / "workspace/logs/checkpoint-waves.json").read_text())
    assert saved["waves_done"] == [] and saved["plan"]
    # 停住之后 Worker 再取到这一轮也不动
    assert stages.run_next_stage(deps, run_id, run_dir) is None

    stages.requeue_failed(deps, run_id, run_dir)
    assert stages.RunFiles(run_dir).load()["outline_confirmed"] is True
    with pytest.raises(ValueError):
        stages.requeue_failed(deps, run_id, run_dir)  # 重复确认只认第一次
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    assert written and drawn
    events = [e.get("ag", {}).get("name") for e in stages.RunFiles(run_dir).load()["events"]]
    assert "plan.reused" in events, "确认后沿用存好的大纲，不重新规划"


def test_outline_feedback_replans_once(tmp_path):
    deps, run_id, run_dir = _gated_run(tmp_path, "feedback")
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    stages.requeue_failed(deps, run_id, run_dir, feedback="第二章多写一点实施步骤")
    work = run_dir / "workspace"
    assert not (work / "logs/checkpoint-waves.json").exists()
    assert (work / "logs/state-board.previous.json").is_file()
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    job = stages.RunFiles(run_dir).load()
    assert job["outline_feedback"] == "第二章多写一点实施步骤"
    assert any("按用户意见修改大纲" in e["message"]
               for e in job["events"]), "规划代理收到了意见"  # fmt: skip
