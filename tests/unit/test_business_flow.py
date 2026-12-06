"""用户看到的五步业务树和冻结素材，覆盖新旧运行、增量、失败与交付。"""

import json

import pytest
from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps, scenario

from presales import flow_projection
from presales.domain import run_events as ag
from presales.flowtree import core
from presales.probe.business import BusinessView, input_nodes
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus


def test_business_view_replays_old_sources_through_gates_and_delivery(tmp_path):
    raw = core.empty()
    view = BusinessView(tmp_path)
    browser = core.Replica()

    def send(event):
        nonlocal raw
        raw, change = core.apply(raw, flow_projection.project(raw, event, None))
        if change:
            frame = view.render({"seq": raw["version"], "event": change})
            assert browser.receive(frame) == "applied"
        return browser.state["nodes"]

    nodes = send(ag.custom(flow_projection.BASELINE_EVENT, {}))
    roots = sorted((n for n in nodes.values() if not n["parent"]), key=lambda n: n["order"])
    assert [n["label"] for n in roots] == ["消化素材", "统稿规划", "写作", "质量闸", "生成 Word"]
    assert [n["label"] for n in nodes.values() if n["parent"] == "intake"] == [
        "用户资料整理",
        "联网补充",
        "汇总交底",
    ]
    assert nodes["input"]["status"] == nodes["web"]["status"] == "skipped"
    assert "场景配置" in nodes["brief"]["message"]["text"]
    assert nodes["material"]["parent"] == "plan"
    send(ag.step_started("material"))
    assert browser.state["nodes"]["plan"]["status"] == "running"
    nodes = send(ag.custom("work.planned", {"waves": {"1": ["11"], "2": ["22"]}}))
    assert nodes["wave:1"]["parent"] == nodes["figures"]["parent"] == "writing"
    send(ag.step_started("stage:publish", attempt=1))
    send(ag.custom("gates.declared", {"chapters": ["01"]}))
    send(ag.custom("gate.chapter", {"chapter": "01", "phase": "started"}))
    nodes = send({"type": "RUN_ERROR", "message": "检查未通过"})
    assert nodes["quality"]["status"] == "failed" and nodes["word"]["status"] == "declared"
    send(ag.step_started("stage:publish", attempt=2))
    send(ag.custom("publish.check", {"phase": "done"}))
    nodes = send(ag.custom("delivered", {"filename": "方案.docx"}))
    assert nodes["word"]["status"] == nodes["quality"]["status"] == "done"
    assert browser.state["status"] != "done"
    reconnect = BusinessView(tmp_path).render(
        {
            "seq": raw["version"],
            "event": {"type": "STATE_SNAPSHOT", "snapshot": raw},
        }
    )
    assert reconnect["event"]["snapshot"] == browser.state


def test_first_generation_tree_without_gate_or_figure_events(tmp_path):
    state, _ = core.apply(core.empty(), flow_projection.baseline())
    keep = {
        "intake",
        "write",
        "material",
        "plan",
        "writing",
        "publish",
        "diagnose",
        "word",
        "finish",
    }
    state["nodes"] = {k: n for k, n in state["nodes"].items() if k in keep}
    state["edges"] = {}
    view = BusinessView(tmp_path)
    frame = view.render({"seq": 1, "event": {"type": "STATE_SNAPSHOT", "snapshot": state}})
    nodes = frame["event"]["snapshot"]["nodes"]
    assert nodes["quality"]["meta"]["statusLabel"] == "无记录"
    assert nodes["word"]["status"] == "declared"


@pytest.mark.parametrize(
    ("outcome", "expected", "text"),
    [
        ("offline", "skipped", "回放"),
        ("unneeded", "skipped", "无需补充"),
        ("unconfigured", "skipped", "未配置"),
        ("failed", "failed", "失败"),
        ("searched", "done", "未取得"),
        (None, "skipped", "未记录"),
    ],
)
def test_input_records_do_not_invent_retrieval(outcome, expected, text):
    intake = {"status": "confirmed", "parameter_search": outcome}
    web = input_nodes(intake)[1]
    assert web["status"] == expected and text in web["message"]["text"]


def test_archived_sources_before_and_after_confirmation(tmp_path):
    source = {"title": "地区电价", "url": "https://example.org/price"}
    intake = {"status": "drafting", "searching": True, "blocks": [{}, {}]}
    assert [n["status"] for n in input_nodes(intake)] == ["done", "running", "planned"]
    intake.update(
        status="confirmed",
        auto_adopted=True,
        draft={
            "financial": {
                "电价": {"origin": "联网检索", "value": 0.5, "references": [source]},
                "年限": {"origin": "估算"},
            }
        },
    )
    (tmp_path / "input").mkdir()
    (tmp_path / "input/intake.json").write_text(json.dumps(intake))
    user, web, brief = BusinessView(tmp_path).inputs
    assert "2 段原文" in user["message"]["text"]
    assert web["meta"]["parameters"][0]["references"] == [source]
    assert "公开来源 1 项" in web["message"]["text"] and "经验估算 1 项" in web["message"]["text"]
    assert "自动采用" in brief["message"]["text"]


def test_api_business_snapshot_matches_stream_and_keeps_execution_view(tmp_path):
    deps = make_deps(tmp_path)
    client = sign_in(TestClient(create_app(Services(deps, MemoryBus(), lambda _: None))), deps)
    run_id = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    from presales.pipeline.stages import RunFiles, _Run

    run = _Run(run_id, RunFiles(deps.settings.projects_dir / run_id), deps)
    run.event("结束", "完成", ag={"type": "RUN_FINISHED"})
    base = f"/api/flows/{run_id}"
    snapshot = client.get(f"{base}/snapshot?view=business").json()
    assert "web" in snapshot["event"]["snapshot"]["nodes"]
    assert "web" not in client.get(f"{base}/snapshot").json()["event"]["snapshot"]["nodes"]
    stream = client.get(f"{base}/stream?view=business").text
    assert (
        json.loads(next(line[6:] for line in stream.splitlines() if line.startswith("data: ")))
        == snapshot
    )


def test_canvas_shell_and_archived_node_context(tmp_path):
    from presales.probe.business import intake_canvas

    shell = intake_canvas(input_nodes({"status": "extracted", "files": [], "blocks": []}))
    assert len(shell["canvas"]["stages"]) == 5
    writing = shell["canvas"]["stages"]["writing"]
    assert writing == {"mode": "lanes", "items": [], "reserve": 2, "footer": "figures"}
    assert {"input->brief", "web->brief", "plan->allocation"} <= shell["edges"].keys()
    deps = make_deps(tmp_path)
    client = sign_in(TestClient(create_app(Services(deps, MemoryBus(), lambda _: None))), deps)
    run_id = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    logs = deps.settings.projects_dir / run_id / "workspace/logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "section-context.json").write_text(json.dumps({"21": {"text": "该节归档的事实"}}))
    result = client.get(f"/api/runs/{run_id}/node-context/sec:21").json()
    assert result["records"] == [{"title": "本节主述事实", "text": "该节归档的事实"}]

    for number in [1, 3]:
        (logs / f"section-21-attempt-{number}.md").write_text(f"第 {number} 稿的正文")
    files = client.get(f"/api/runs/{run_id}/draft-files").json()
    assert files == {"21": {"1": "section-21-attempt-1.md", "3": "section-21-attempt-3.md"}}
    for number in [1, 3]:
        url = f"/api/runs/{run_id}/node-context/sec:21?draft={number}"
        output = client.get(url).json()["output"]
        assert output == {"title": files["21"][str(number)], "text": f"第 {number} 稿的正文"}
    assert client.get(f"/api/runs/{run_id}/node-context/sec:21?draft=2").json()["output"] is None


def test_board_replay_reveals_written_plan_in_order(tmp_path):
    from presales.probe.replay import board_replay

    events = [
        ag.step_started("material"),
        ag.custom("work.planned", {"waves": {"1": ["11"]}, "headings": {"11": "项目边界"}}),
        ag.step_started("section:11", draft=1),
        {"type": "RUN_ERROR", "message": "写作暂停"},
    ]
    entries = [
        {"seq": i, "ag": value, "time": "2026-01-01T12:00:00+08:00"}
        for i, value in enumerate(events)
    ]
    replay = board_replay(tmp_path, entries)
    tree = replay["shell"]
    assert sum(node["parent"] is None for node in tree["nodes"].values()) == 5
    assert tree["nodes"]["input"]["status"] == "declared"
    assert tree["nodes"]["brief"]["status"] == "planned"
    assert tree["nodes"]["brief"]["label"] == "汇总交底"
    for frame in replay["frames"]:
        tree = core.patch(tree, frame["delta"])
        if frame["label"] == "载入场景交底":
            assert tree["nodes"]["brief"]["status"] == "running"
        if frame["seq"] < 1:
            assert tree["canvas"]["stages"]["writing"]["items"] == []
        if frame["seq"] == 1:
            assert tree["canvas"]["stages"]["writing"]["items"] == ["wave:1"]
            assert tree["nodes"]["sec:11"]["status"] == "planned"
        if frame["seq"] == 2:
            assert tree["nodes"]["sec:11"]["status"] == "running"
    assert tree["status"] == "failed"
    frames = replay["frames"]
    assert all(b["at"] > a["at"] for a, b in zip(frames, frames[1:], strict=False))


def test_board_replay_without_structured_history(tmp_path):
    from presales.probe.replay import board_replay

    with pytest.raises(ValueError, match="缺少"):
        board_replay(tmp_path, [{"message": "只有旧版日志"}])
