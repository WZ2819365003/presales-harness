"""同一录制在有、无读端两种配置下交付，并在执行结束后独立回放。"""

import json
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
import redis
from fastapi.testclient import TestClient
from tests.integration.test_stages_replay import CASSETTE, RUN_ID, SCENARIO
from tests.support.runs import make_deps

from presales.pipeline import materials, stages
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus
from presales.service.worker import default_deps
from presales.settings import PROJECT_ROOT
from presales.storage import flow_store

LOCAL = PROJECT_ROOT / ".runtime/projects/RUN-20261204-01M8ZS89X3QZ11Z7X5EX2CB8EZ"


def _contents(run_dir: Path):
    status = json.loads((run_dir / "status.json").read_text())
    assert status["status"] == "delivered"
    with ZipFile(run_dir / "交付" / status["filename"]) as word:
        assert word.testzip() is None
        xml = ElementTree.fromstring(word.read("word/document.xml"))  # noqa: S314 - 本测试生成的 DOCX
    parts = [
        n.text for n in xml.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t")
    ]
    drafts = {
        p.name: p.read_bytes() for p in (run_dir / "workspace/logs").glob("section-*-attempt-*.md")
    }
    assert len(parts) > 80 and len(drafts) >= 8
    return parts, drafts


@pytest.mark.replay
@pytest.mark.parametrize("source", [CASSETTE, LOCAL], ids=["portable", "archived-run"])
def test_switch_preserves_word_and_each_draft(tmp_path, monkeypatch, source):
    if source == LOCAL and not LOCAL.is_dir():
        pytest.skip("本机原始任务不可用；可移植录制和脱敏回放样本独立运行")
    if source == LOCAL:  # 归档任务早于“不达下限先补写”，录制里没有补写调用；这里只核对回放一致
        monkeypatch.setattr(materials, "_supplement", lambda *_: False)
    scenario = (
        json.loads((source / "status.json").read_text())
        if source == LOCAL
        else {**json.loads(SCENARIO.read_text()), "length": 20000}
    )
    outputs = []
    for enabled in (False, True):
        monkeypatch.setenv("PRESALES_PROBE_ENABLED", str(enabled))
        base = make_deps(tmp_path / str(enabled))
        deps = replace(default_deps(base.settings, redis.Redis()), daily=base.daily)
        assert (deps.preview_factory is not None) == enabled
        client = TestClient(create_app(Services(deps, MemoryBus(), lambda _: None)))
        # 本机归档逐一匹配历史调用标签；兼容旧版的仓内录制沿用原规则。
        new = stages.NewRun(scenario, RUN_ID, stages.ReplaySource(source, nearest=source != LOCAL))
        stages.create_run(deps, new, {})
        run_dir = deps.settings.projects_dir / RUN_ID
        snapshot_url = f"/api/flows/{RUN_ID}/snapshot?view=business"
        first = client.get(snapshot_url)
        assert first.status_code == (200 if enabled else 503)
        while stages.run_next_stage(deps, RUN_ID, run_dir):
            if enabled:
                assert client.get(snapshot_url).status_code == 200
        if enabled:
            assert client.get(snapshot_url).json()["event"]["snapshot"]["status"] == "done"
        else:
            assert flow_store.snapshot(deps.db, RUN_ID) is None
        replay = client.get(f"/api/runs/{RUN_ID}/board-replay").json()
        assert len(replay["shell"]["canvas"]["stages"]) == 5
        assert replay["frames"][-1]["label"] == "记录结束"
        outputs.append(_contents(run_dir))
    assert outputs[0] == outputs[1]
    if source == LOCAL:
        assert outputs[0] == _contents(LOCAL)
