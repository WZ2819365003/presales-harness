"""探针给卡片的执行摘要（用时、花费、检查结论）、整理阶段按真实时间回放、Tab 2 行对应卡片。"""

import json

from presales import flow_projection
from presales.domain import run_events as ag
from presales.flowtree import core
from presales.probe.business import intake_moments
from presales.probe.replay import board_replay
from presales.storage.node_outputs import Output, card_of


def _run(events):
    raw, _ = core.apply(core.empty(), flow_projection.baseline())
    for when, event in events:
        stamped = {**event, "timestamp": when}
        raw, _ = core.apply(raw, flow_projection.project(raw, stamped, None))
    return raw["nodes"]


def test_section_card_gets_elapsed_cost_and_check_as_of_the_records_read():
    planned = ag.custom("work.planned", {"waves": {"1": ["11"]}, "headings": {"11": "边界"}})
    call = ag.model_call(
        {"call": "材料-11-1", "cost": 0.1, "draft_part": {"section": "11", "draft": 1}}
    )
    returned = ag.custom("section.checked", {"section": "11", "draft": 1, "outcome": "returned"})
    second = ag.model_call(
        {"call": "材料-11-2", "cost": 0.05, "draft_part": {"section": "11", "draft": 2}}
    )
    early = [
        ("2026-01-01T12:00:00+08:00", planned),
        ("2026-01-01T12:00:10+08:00", ag.step_started("section:11", draft=1)),
        ("2026-01-01T12:00:40+08:00", call),
        ("2026-01-01T12:00:41+08:00", returned),
    ]
    nodes = _run(early)
    meta = nodes["sec:11"]["meta"]
    assert meta["check"] == "退回修改" and meta["cost_yuan"] == 0.1
    assert meta["finished"] == "", "还在写，不显示用时"
    late = [
        *early,
        ("2026-01-01T12:00:45+08:00", ag.step_started("section:11", draft=2)),
        ("2026-01-01T12:01:20+08:00", second),
        ("2026-01-01T12:01:30+08:00", ag.step_finished("section:11", draft=2)),
    ]
    meta = _run(late)["sec:11"]["meta"]
    assert meta["elapsed_s"] == 80, "退回重写不重新计时"
    assert meta["cost_yuan"] == 0.15
    assert meta["check"] == "检查通过" and meta["draft"] == 2


def test_released_chapter_gate_is_not_shown_as_plain_pass():
    events = [
        ("2026-01-01T12:00:00+08:00", ag.custom("gates.declared", {"chapters": ["01"]})),
        ("2026-01-01T12:00:01+08:00", ag.custom("gate.chapter", {"chapter": "01",
                                                                  "phase": "started"})),
        ("2026-01-01T12:00:03+08:00", ag.custom("gate.chapter", {
            "chapter": "01", "passed": True, "outcome": "released", "reason": "口语化"})),
    ]  # fmt: skip
    gate = _run(events)["gate:01"]
    assert gate["status"] == "done"
    assert gate["meta"]["statusLabel"] == "按初稿放行" and gate["meta"]["elapsed_s"] == 2
    assert "口语化" in gate["message"]["text"]


INTAKE = {
    "status": "confirmed",
    "blocks": [{"id": "S001", "file": "文本栏", "text": "写一份方案"}],
    "files": [],
    "parameter_search": "searched",
    "draft": {"financial": {}},
    "steps": {
        "input": {"started": "2026-01-01T11:00:00+08:00", "finished": "2026-01-01T11:00:30+08:00"},
        "web": {"started": "2026-01-01T11:00:30+08:00", "finished": "2026-01-01T11:01:00+08:00"},
        "brief": {"started": "2026-01-01T11:01:00+08:00", "finished": "2026-01-01T11:01:05+08:00"},
    },
}


def test_intake_moments_follow_recorded_times():
    moments = intake_moments(INTAKE)
    assert [label for _, label, _ in moments] == [
        "整理客户资料", "联网检索缺失参数", "合并成交底", "交底已归档"]  # fmt: skip
    _, _, searching = moments[1]
    assert searching["searching"] and "finished" not in searching["steps"]["web"]
    assert intake_moments({"status": "confirmed"}) == []


def test_replay_opens_with_real_intake_steps(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "input/intake.json").write_text(json.dumps(INTAKE, ensure_ascii=False))
    entries = [{"seq": 0, "ag": ag.step_started("material"), "time": "2026-01-01T12:00:00+08:00"}]
    replay = board_replay(tmp_path, entries)
    labels = [f["label"] for f in replay["frames"]]
    assert labels[:4] == ["整理客户资料", "联网检索缺失参数", "合并成交底", "交底已归档"]
    assert "载入归档资料" not in labels
    tree = replay["shell"]
    for frame in replay["frames"]:
        tree = core.patch(tree, frame["delta"])
        if frame["label"] == "联网检索缺失参数":
            assert tree["nodes"]["input"]["status"] == "done"
            assert tree["nodes"]["web"]["status"] == "running"
            assert tree["nodes"]["input"]["meta"]["elapsed_s"] == 30
    assert tree["nodes"]["brief"]["status"] == "done"
    assert tree["canvas"]["card"]["hover"] == ["status", "elapsed", "drafts", "check", "cost"]


def test_tab2_rows_name_their_board_card():
    rows = {
        "1.2": Output("1.2", "1", "联网检索"),
        "3.1": Output("3.1", "3", "第一批"),
        "3.1.1": Output("3.1.1", "3.1", "边界", source="workspace/logs/section-11.json"),
        "3.3": Output("3.3", "3", "配图"),
        "3.3.2": Output("3.3.2", "3.3", "图", source="workspace/figure-jobs.json#11a"),
        "4.2": Output("4.2", "4", "第 2 章", source="workspace/logs/chapter-02-hooks.json"),
        "5.1": Output("5.1", "5", "装配正文"),
    }
    assert {k: card_of(v) for k, v in rows.items()} == {
        "1.2": "web", "3.1": "wave:1", "3.1.1": "sec:11", "3.3": "figures",
        "3.3.2": "img:11a", "4.2": "gate:02", "5.1": "word"}  # fmt: skip
