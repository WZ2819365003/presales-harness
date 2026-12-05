"""通过运行归档验证读端独立、游标恢复和正文采集隔离。"""

import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from tests.support.runs import make_deps, scenario

from presales import flow_projection
from presales.domain import run_events as ag
from presales.domain.section import DraftPart
from presales.flowtree import core
from presales.pipeline import stages
from presales.probe import archive, preview
from presales.probe.journal import catch_up
from presales.storage import flow_store
from presales.storage.files import write_json

ARCHIVE = Path(__file__).resolve().parents[1] / "cassettes/probe-20261204.jsonl"


def test_existing_run_replays_in_a_process_without_agent_or_connections(tmp_path):
    rows = [json.loads(line) for line in ARCHIVE.read_text().splitlines()]
    write_json(tmp_path / "status.json", {"status": "delivered", "events": rows})
    # 只提供归档。即使误引入执行器、启动子进程或访问网络，测试也会立即失败。
    program = """
import runpy, sys
def guard(event, args):
    if event in ('socket.connect', 'subprocess.Popen') or (
        event == 'import' and
        args[0].startswith(('presales.agents', 'presales.pipeline', 'presales.runtime'))
    ):
        raise AssertionError((event, args[0]))
sys.addaudithook(guard)
runpy.run_module('presales.probe', run_name='__main__')
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)], capture_output=True, check=True, text=True
    )
    replay = json.loads(result.stdout)
    tree = replay["shell"]
    assert len(tree["canvas"]["stages"]) == 5
    assert replay["events"] == rows
    partials = [e for e in rows if e.get("ag", {}).get("name") == "section.text"]
    assert len(rows) == 258 and len(partials) == 169
    seqs = {f["seq"] for f in replay["frames"]}
    assert all(e["seq"] in seqs for e in partials)
    for frame in replay["frames"]:
        tree = core.patch(tree, frame["delta"])
        if frame["seq"] < 19:
            assert tree["canvas"]["stages"]["writing"]["items"] == []
        if frame["seq"] == 19:
            assert tree["canvas"]["stages"]["writing"]["items"] == ["wave:1", "wave:2"]
            assert all(
                tree["nodes"][f"sec:{n}"]["status"] == "planned"
                for n in ("11", "12", "21", "22", "31", "32", "41", "42")
            )
    assert tree["status"] == "done"
    assert replay["frames"][-1]["seq"] == 257
    assert list(tmp_path.iterdir()) == [tmp_path / "status.json"]


def test_failed_reader_resumes_from_last_committed_event(tmp_path, monkeypatch):
    run_id = "RUN-20261204-01M8ZS89X3QZ11Z7X5EX2CB8EZ"
    deps = make_deps(tmp_path)
    stages.create_run(deps, stages.NewRun(scenario(), run_id), {})
    run = stages._Run(run_id, stages.RunFiles(deps.settings.projects_dir / run_id), deps)
    run.event("开始", "启动", ag=ag.run_started(run_id))
    run.event("取材", "开始", ag=ag.step_started("material"))
    run.terminal("delivered", "结束", "生成完毕", ag=ag.run_finished(run_id))
    assert flow_store.snapshot(deps.db, run_id) is None
    observe = flow_projection.observe

    def broken(*args, **kwargs):
        if kwargs["event_id"] == "entry:1":
            raise ConnectionError
        observe(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(flow_projection, "observe", broken)
        with pytest.raises(ConnectionError):
            catch_up(deps.db, run_id)
    assert len(flow_store.sources(deps.db, run_id)) == 2
    catch_up(deps.db, run_id)
    catch_up(deps.db, run_id)
    assert len(flow_store.sources(deps.db, run_id)) == 4
    snapshot = flow_store.snapshot(deps.db, run_id)
    assert snapshot and snapshot["event"]["snapshot"]["status"] == "done"


def test_slow_preview_isolated_from_business_log_and_resume_cursor(tmp_path, monkeypatch):
    (tmp_path / "workspace/logs").mkdir(parents=True)
    files = stages.RunFiles(tmp_path)
    write_json(files.path, {"status": "writing", "events": []})
    files.append_event("写作", "开始", writer="write#1")
    entered, release = threading.Event(), threading.Event()
    append = archive.append_preview

    def slow(*args):
        entered.set()
        assert release.wait(4)
        append(*args)

    monkeypatch.setattr(preview, "append_preview", slow)
    with (
        preview.capture_drafts(tmp_path, "write#1") as streams,
        streams.bind("session", DraftPart("11", 2)),
    ):
        response = streams.response("session")
        assert response
        response.feed(b'data: {"choices":[{"delta":{"content":"A"}}]}')
        assert entered.wait(2)
        response.feed(b'data: {"choices":[{"delta":{"content":"B"}}]}')
        response.flush()
        files.append_event("并行", "另一个节点已完成", writer="write#1")
        before = archive.read_archive(tmp_path)["events"]
        assert len(before) == 2
        release.set()
    assert files.load()["events"] == before
    after = archive.read_archive(tmp_path)["events"]
    assert after[:2] == before
    assert "".join(e["ag"]["value"]["text"] for e in after[2:]) == "AB"
    assert [e["seq"] for e in after] == list(range(len(after)))
    files.append_event("重试", "新执行者", writer="write#2")
    append(tmp_path, "write#1", {"section": "11", "draft": 2, "text": "迟到的旧稿"})
    final = archive.read_archive(tmp_path)["events"]
    assert final[:-1] == after and final[-1]["label"] == "重试"
