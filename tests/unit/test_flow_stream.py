"""容器树接口：快照、事件流（连上先给快照，再按序推增量，树完成就收尾）。"""

import json
import threading
import time

from fastapi.testclient import TestClient
from tests.support.runs import Sink, make_deps

from presales.flowtree.core import declare, run_status, status
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus
from presales.storage import flow_store


def _frames(text):
    frames = []
    for block in text.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith(":")
        )
        if fields:
            frames.append((fields.get("event"), json.loads(fields.get("data", "{}"))))
    return frames


def test_snapshot_then_ordered_deltas_then_complete(tmp_path):
    deps = make_deps(tmp_path, Sink())
    client = TestClient(create_app(Services(deps, MemoryBus(), lambda run_id: None)))
    assert client.get("/api/flows/X/snapshot").status_code == 404

    flow_store.commit(
        deps.db, "X", lambda s: [declare("a", "A"), declare("b", "B"), run_status("running")]
    )

    def later():
        for ops in ([status("a", "running")], [status("a", "done")], [status("b", "done")],
                    [run_status("done")]):  # fmt: skip
            time.sleep(0.15)
            flow_store.commit(deps.db, "X", lambda s, ops=ops: ops)

    worker = threading.Thread(target=later)
    worker.start()
    body = client.get("/api/flows/X/stream").text
    worker.join()
    frames = _frames(body)
    assert frames[0][0] == "flow" and frames[0][1]["event"]["type"] == "STATE_SNAPSHOT"
    flows = [f[1] for f in frames if f[0] == "flow"]
    assert [f["seq"] for f in flows] == list(range(flows[0]["seq"], flows[0]["seq"] + len(flows)))
    assert frames[-1][0] == "complete"
    # 刷新页面：再连一次，直接拿到最终快照并收尾
    again = _frames(client.get("/api/flows/X/stream").text)
    assert again[0][1]["seq"] == 5 and again[-1][0] == "complete"
    assert client.get("/api/flows/X/snapshot").json()["seq"] == 5


class _BrokenBus(MemoryBus):
    """Redis 坏了：订阅直接抛错。"""

    def subscribe(self, run_id):
        raise ConnectionError("模拟：Redis 不可用")


def test_stream_survives_a_broken_bus_and_a_failed_then_resumed_flow(tmp_path):
    deps = make_deps(tmp_path, Sink())
    client = TestClient(create_app(Services(deps, _BrokenBus(), lambda run_id: None)))
    flow_store.commit(deps.db, "Y", lambda s: [declare("a", "A"), run_status("running")])

    def later():
        for ops in ([status("a", "running")], [status("a", "failed"), run_status("failed")],
                    [status("a", "running"), run_status("running")],
                    [status("a", "done"), status("a", "done")], [run_status("done")]):  # fmt: skip
            time.sleep(0.3)
            flow_store.commit(deps.db, "Y", lambda s, ops=ops: ops)

    worker = threading.Thread(target=later)
    worker.start()
    frames = _frames(client.get("/api/flows/Y/stream").text)
    worker.join()
    flows = [f[1] for f in frames if f[0] == "flow"]
    assert frames[-1][0] == "complete", "总线坏了也靠查库收到全部事件"
    assert [f["seq"] for f in flows] == list(range(1, 7)), "失败后不断流，续跑的事件照样推送"
