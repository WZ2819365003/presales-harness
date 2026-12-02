"""容器树核心：校验、快照与增量、补丁语义、接收端规则。"""

import pytest

from presales.flowtree import core
from presales.flowtree.core import FlowError, declare, edge, status


def _tree():
    state, _ = core.apply(core.empty(), [
        declare("a", "A", kind="group"),
        declare("a/b~c", "带斜杠和波浪号", parent="a"),
        declare("d", "D"),
        edge("a", "d"),
    ])  # fmt: skip
    return state


def test_structure_change_is_a_snapshot_and_status_change_a_delta():
    state = _tree()
    assert state["version"] == 1
    new, event = core.apply(state, [status("a/b~c", "running")])
    assert event["type"] == "STATE_DELTA" and event["base"] == 1
    assert {"op": "replace", "path": "/nodes/a~1b~0c/status", "value": "running"} in event["delta"]
    assert core.patch(state, event["delta"])["nodes"] == new["nodes"]
    _, event = core.apply(new, [declare("e", "E")])
    assert event["type"] == "STATE_SNAPSHOT"


def test_repeating_the_same_ops_is_a_no_op():
    state = _tree()
    new, event = core.apply(state, [status("d", "running")])
    again, nothing = core.apply(new, [status("d", "running"), declare("d", "D"), edge("a", "d")])
    assert nothing is None and again is new


@pytest.mark.parametrize(
    "ops",
    [
        [declare("x", "X", parent="missing")],
        [declare("x", "X", parent="d")],  # 任务不能装子节点
        [edge("a", "missing")],
        [edge("d", "d")],
        [status("missing", "done")],
        [status("d", "done"), status("d", "planned")],  # 不能倒退
        [declare("d", "改名")],  # 已存在但定义不同
        [{"op": "declare", "node": {**declare("y", "Y")["node"], "evil": 1}}],
    ],
)
def test_invalid_batches_leave_the_tree_unchanged(ops):
    state = _tree()
    with pytest.raises(FlowError):
        core.apply(state, [status("d", "running"), *ops])
    assert state == _tree()


def test_parent_cycle_is_rejected():
    state, _ = core.apply(core.empty(), [declare("p", "P", kind="group")])
    state["nodes"]["p"]["parent"] = "q"
    state["nodes"]["q"] = {**state["nodes"]["p"], "id": "q", "parent": "p"}
    with pytest.raises(FlowError, match="成环"):
        core.apply(state, [declare("z", "Z")])


def test_finishing_then_starting_again_is_a_new_attempt():
    state = _tree()
    for value in ("running", "done", "running"):
        state, _ = core.apply(state, [status("d", value)])
    assert state["nodes"]["d"]["attempt"] == 2


def test_replace_children_swaps_the_subtree_and_keeps_states_when_unchanged():
    state = _tree()
    grow = core.replace_children("a", [declare("w1", "一批", parent="a", kind="group"),
                                       declare("s1", "一节", parent="w1")])  # fmt: skip
    state, event = core.apply(state, [grow])
    assert event["type"] == "STATE_SNAPSHOT" and "a/b~c" not in state["nodes"]
    state, _ = core.apply(state, [status("s1", "running")])
    same, nothing = core.apply(state, [grow])
    assert nothing is None and same["nodes"]["s1"]["status"] == "running"


def test_patch_rejects_unsafe_or_inconsistent_paths():
    doc = {"nodes": {"a": {"status": "x"}}}
    for bad in (
        [{"op": "add", "path": "/nodes/a", "value": {}}],  # 重复新增
        [{"op": "replace", "path": "/nodes/b/status", "value": "y"}],  # 缺键
        [{"op": "add", "path": "/nodes/__proto__", "value": {}}],
        [{"op": "replace", "path": "", "value": {}}],
        [{"op": "move", "path": "/nodes/a", "from": "/x"}],
    ):
        with pytest.raises(FlowError):
            core.patch(doc, bad)
    assert doc == {"nodes": {"a": {"status": "x"}}}


def test_replica_orders_dedupes_and_asks_for_resync():
    s1 = _tree()
    s2, d2 = core.apply(s1, [status("d", "running")])
    s3, d3 = core.apply(s2, [status("d", "done")])
    snap = {"seq": 1, "event": {"type": "STATE_SNAPSHOT", "snapshot": s1}}
    replica = core.Replica()
    assert replica.receive({"seq": 2, "event": d2}) == "resync"  # 没有基线
    assert replica.receive(snap) == "applied"
    assert replica.receive({"seq": 3, "event": d3}) == "resync"  # 缺 2
    assert replica.receive({"seq": 2, "event": d2}) == "applied"
    assert replica.receive({"seq": 2, "event": d2}) == "duplicate"
    assert replica.receive({"seq": 3, "event": d3}) == "applied"
    assert replica.state == s3
    assert replica.receive(snap) == "duplicate"  # 旧快照不会把状态拉回去


def test_first_commit_is_always_a_snapshot_the_receiver_accepts():
    state, event = core.apply(core.empty(), [core.run_status("running")])
    assert event["type"] == "STATE_SNAPSHOT"
    replica = core.Replica()
    assert replica.receive({"seq": 1, "event": event}) == "applied"
    assert replica.receive({"seq": 2, "event": event}) == "resync", "快照版本与序号对不上"


def test_unsafe_keys_and_out_of_subtree_nodes_are_rejected():
    state = _tree()
    with pytest.raises(FlowError):
        core.apply(state, [core.note("d", core.message("x", "y"), meta={"constructor": 1})])
    with pytest.raises(FlowError):
        core.apply(state, [core.replace_children("a", [declare("z", "Z")])])  # parent=None


def test_new_attempt_restarts_from_any_status_and_interrupt_fails_live_nodes():
    state = _tree()
    state, _ = core.apply(state, [status("d", "running"), status("d", "done")])
    state, _ = core.apply(state, [status("d", "running", attempt=5)])
    assert state["nodes"]["d"]["attempt"] == 5
    again, nothing = core.apply(state, [status("d", "running", attempt=5)])
    assert nothing is None, "同一次尝试重复开始什么也不改"
    state, _ = core.apply(state, [core.interrupt(core.message("i", "中断"))])
    assert state["nodes"]["d"]["status"] == "failed"
