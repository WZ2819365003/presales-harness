"""API + Worker：真实 FastAPI 与 Dramatiq Worker 线程；中间人、事件总线用内存版，阶段函数用替身。"""

import json

import pytest
from dramatiq import Worker
from dramatiq.brokers.stub import StubBroker
from fastapi.testclient import TestClient
from tests.support.runs import make_deps, scenario

from presales.pipeline import stages
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus
from presales.service.worker import MemoryLocks, RunBusyError, make_actor


@pytest.fixture
def service(tmp_path, monkeypatch):
    def fake(name):
        def stage(run):
            run.event("测试", f"{name} 干活")
            if name == "publish":
                word = run.files.run_dir / "交付/测试方案.docx"
                word.parent.mkdir(parents=True, exist_ok=True)
                word.write_bytes(b"docx")
                run.files.update(filename=word.name)
            return {"done": name}

        return stage

    monkeypatch.setattr(stages, "_STAGE_FUNCS", {s: fake(s) for s in stages.STAGES})
    bus = MemoryBus()
    deps = make_deps(tmp_path, bus.publish)
    broker = StubBroker()
    broker.emit_after("process_boot")
    locks = MemoryLocks()
    actor = make_actor(broker, deps, locks)
    worker = Worker(broker, worker_timeout=50)
    worker.start()
    client = TestClient(create_app(Services(deps, bus, lambda run_id: actor.send(run_id) and None)))
    yield client, broker, worker, locks
    worker.stop()
    broker.close()


def _events(client, run_id):
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    return [json.loads(line[6:]) for line in lines]


def test_submit_runs_through_worker_and_streams_progress(service):
    client, broker, worker, _ = service
    created = client.post("/api/runs", json={"scenario": scenario(), "length": 12000})
    assert created.status_code == 202
    run_id = created.json()["id"]
    assert run_id.startswith("RUN-")

    broker.join("runs")
    worker.join()

    events = _events(client, run_id)
    assert events[-1]["label"] == stages.END_LABEL
    assert [e["seq"] for e in events] == list(range(len(events)))
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["status"] == "delivered"
    assert {s["stage"]: s["status"] for s in detail["stages"]} == dict.fromkeys(
        stages.STAGES, "done"
    )
    assert client.get(f"/api/runs/{run_id}/download").content == b"docx"
    assert [r["id"] for r in client.get("/api/runs").json()] == [run_id]
    replay_from = _events_after(client, run_id, events[-3]["seq"])
    assert [e["seq"] for e in replay_from] == [e["seq"] for e in events[-2:]], "断线重连只补后面的"


def _events_after(client, run_id, seq):
    with client.stream("GET", f"/api/runs/{run_id}/events?after={seq}") as response:
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    return [json.loads(line[6:]) for line in lines]


def test_bad_requests_are_rejected(service):
    client, *_ = service
    assert (
        client.post("/api/runs", json={"scenario": {**scenario(), "name": ""}}).status_code == 400
    )
    outside = {"scenario": scenario(), "replay": {"source": "../../etc/passwd"}}
    assert client.post("/api/runs", json=outside).status_code == 400
    assert client.get("/api/runs/RUN-20261201-AAAAAAAAAAAAAAAAAAAAAAAAAA").status_code == 404
    assert client.get("/api/runs/..%2F..%2Fetc").status_code == 404


def test_retry_only_for_failed_runs(service):
    client, broker, worker, _ = service
    run_id = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    broker.join("runs")
    worker.join()
    assert client.post(f"/api/runs/{run_id}/retry").status_code == 409


def test_second_holder_of_a_run_lock_is_told_busy(service):
    _, _, _, locks = service
    with locks.hold("RUN-x"), pytest.raises(RunBusyError), locks.hold("RUN-x"):
        pass


def test_estimate_endpoint_and_cost_in_detail(service):
    client, broker, worker, _ = service
    guess = client.post("/api/runs/estimate", json={"length": 20000, "writer": "doubao"}).json()
    assert guess["yuan"] > 0 and guess["budget_per_run"] > 0
    assert client.post("/api/runs/estimate", json={"length": 10}).status_code == 422

    created = client.post("/api/runs", json={"scenario": scenario(), "budget_yuan": 3.0}).json()
    assert created["estimate"]["yuan"] > 0
    broker.join("runs")
    worker.join()
    cost = client.get(f"/api/runs/{created['id']}").json()["cost"]
    assert cost["budget"] == 3.0 and cost["spent"] == 0
