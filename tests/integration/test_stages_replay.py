"""真实流水线按阶段跑：回放写作 → 检查点 → 发布 Word → 诊断 → 账本。不调用模型或生图接口。"""

import json
from datetime import datetime
from zipfile import ZipFile

import pytest
from tests.support.runs import Sink, make_deps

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
    sink = Sink()
    deps = make_deps(tmp_path, sink)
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
    deps = make_deps(tmp_path / name, Sink())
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
