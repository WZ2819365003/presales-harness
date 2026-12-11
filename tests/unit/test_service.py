"""API + Worker：真实 FastAPI 与 Dramatiq Worker 线程；中间人、事件总线用内存版，阶段函数用替身。"""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from dramatiq import Worker
from dramatiq.brokers.stub import StubBroker
from dramatiq.middleware import TimeLimitExceeded
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from tests.support.auth import sign_in
from tests.support.runs import make_deps, scenario

from presales.llm.mini_bridge import MiniBridgeError
from presales.pipeline import intake_flow, stages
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
    deps = make_deps(tmp_path)
    broker = StubBroker()
    broker.emit_after("process_boot")
    locks = MemoryLocks()
    actor = make_actor(broker, deps, locks)
    worker = Worker(broker, worker_timeout=50)
    worker.start()
    client = sign_in(
        TestClient(create_app(Services(deps, bus, lambda run_id: actor.send(run_id) and None))),
        deps,
    )
    yield client, broker, worker, locks
    worker.stop()
    broker.close()


def _events(client, run_id):
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    return [entry for line in lines if "label" in (entry := json.loads(line[6:]))]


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
    word = client.get(f"/api/runs/{run_id}/download")
    assert word.content == b"docx"
    again = client.get(
        f"/api/runs/{run_id}/download", headers={"If-None-Match": word.headers["etag"]}
    )
    assert again.status_code == 304, "文件没变就不重传"
    assert (
        client.get(f"/api/runs/{run_id}/download", headers={"If-None-Match": '"old"'}).content
        == b"docx"
    )
    assert [r["id"] for r in client.get("/api/runs").json()] == [run_id]
    replay_from = _events_after(client, run_id, events[-3]["seq"])
    assert [e["seq"] for e in replay_from] == [e["seq"] for e in events[-2:]], "断线重连只补后面的"


def _events_after(client, run_id, seq):
    with client.stream("GET", f"/api/runs/{run_id}/events?after={seq}") as response:
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    return [entry for line in lines if "label" in (entry := json.loads(line[6:]))]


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


def test_stream_completes_after_all_attempt_events(service, tmp_path):
    client, broker, worker, _ = service
    run_id = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    broker.join("runs")
    worker.join()
    files = stages.RunFiles(tmp_path / "projects" / run_id)
    files.append_event("续跑", "第二次排队")
    files.append_event(stages.END_LABEL, "第二次写作完成")
    with client.stream("GET", f"/api/runs/{run_id}/events") as response:
        lines = list(response.iter_lines())
    first_end = next(i for i, line in enumerate(lines) if "运行完成，Word" in line)
    second_end = next(i for i, line in enumerate(lines) if "第二次写作完成" in line)
    assert first_end < second_end < lines.index("event: complete")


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


def _intake_service(tmp_path, monkeypatch):
    from presales.service.worker import make_intake_actor

    def fake(name):
        def stage(run):
            run.event("测试", f"{name} 干活")
            return {"done": name}

        return stage

    monkeypatch.setattr(stages, "_STAGE_FUNCS", {s: fake(s) for s in stages.STAGES})
    bus = MemoryBus()
    deps = make_deps(tmp_path)
    deps.settings.intakes_dir = tmp_path / "intakes"
    broker = StubBroker()
    broker.emit_after("process_boot")
    runs = make_actor(broker, deps, MemoryLocks())
    intakes = make_intake_actor(broker, deps)
    worker = Worker(broker, worker_timeout=50)
    worker.start()
    services = Services(
        deps, bus, lambda r: runs.send(r) and None, lambda i, m: intakes.send(i, m) and None
    )
    return sign_in(TestClient(create_app(services)), deps), broker, worker, deps


def test_intake_upload_draft_edit_confirm_becomes_a_run(tmp_path, monkeypatch):
    from tests.support.intake_reply import reply
    from tests.support.office_files import docx_bytes, pptx_bytes, xlsx_bytes

    from presales.intake.models import Block

    client, broker, worker, deps = _intake_service(tmp_path, monkeypatch)
    try:
        files = [
            ("files", ("交底.docx", docx_bytes())),
            ("files", ("汇报.pptx", pptx_bytes())),
            ("files", ("参数.xlsx", xlsx_bytes())),
        ]
        text = "这是全虚构售前情景，工期待尽调核定。\n\n客户：海沄冷链园区运营组（虚构）。"
        created = client.post("/api/intakes", data={"text": text}, files=files)
        assert created.status_code == 201, created.text
        intake = created.json()
        assert intake["status"] == "extracted" and intake["roles"]["参数.xlsx"] == "测算表"
        blocks = [Block.model_validate(b) for b in intake["blocks"]]

        started = client.post(
            f"/api/intakes/{intake['id']}/draft", json={"simulated_reply": reply(blocks)}
        )
        assert started.status_code == 202
        broker.join("intakes")
        worker.join()
        drafted = client.get(f"/api/intakes/{intake['id']}").json()
        assert drafted["status"] == "drafted" and drafted["simulated"] is True
        assert len(drafted["open_items"]) == 1
        assert drafted["context"]["layers"]["交底.docx"] == "L2"

        refused = client.post(f"/api/intakes/{intake['id']}/confirm", json={})
        assert refused.status_code == 409 and "待确认" in refused.json()["detail"]

        fixed = reply(blocks, correct=True)
        draft = client.post(f"/api/intakes/{intake['id']}/draft", json={"simulated_reply": fixed})
        assert draft.status_code == 202
        broker.join("intakes")
        worker.join()
        assert client.get(f"/api/intakes/{intake['id']}").json()["open_items"] == []

        run = client.post(f"/api/intakes/{intake['id']}/confirm", json={"length": 12000})
        assert run.status_code == 202, run.text
        broker.join("runs")
        worker.join()
        run_id = run.json()["id"]
        assert client.get(f"/api/runs/{run_id}").json()["status"] == "delivered"
        attached = deps.settings.projects_dir / run_id / "input"
        assert (attached / "attachments/汇报.pptx").is_file()
        assert (attached / "intake.json").is_file()
        again = client.post(f"/api/intakes/{intake['id']}/draft", json={"simulated_reply": fixed})
        assert again.status_code == 409, "已确认的整理单不能再整理"
    finally:
        worker.stop()
        broker.close()


@pytest.mark.parametrize("queue_outage", [False, True], ids=["normal", "retry-same-run"])
def test_auto_run_writes_a_first_draft_without_waiting_for_confirmation(
    tmp_path, monkeypatch, queue_outage
):
    from tests.support.intake_reply import reply
    from tests.support.office_files import docx_bytes, pptx_bytes, xlsx_bytes

    from presales import flow_projection
    from presales.flowtree import core
    from presales.intake.models import Block
    from presales.probe.business import BusinessView

    client, broker, worker, deps = _intake_service(tmp_path, monkeypatch)
    try:
        files = [("files", ("交底.docx", docx_bytes())), ("files", ("汇报.pptx", pptx_bytes())),
                 ("files", ("参数.xlsx", xlsx_bytes()))]  # fmt: skip
        intake = client.post("/api/intakes", data={"text": "客户：海沄冷链（虚构）。"},
                             files=files).json()  # fmt: skip
        blocks = [Block.model_validate(b) for b in intake["blocks"]]
        if queue_outage:
            original_enqueue = broker.enqueue

            def enqueue(message, **kwargs):
                if message.queue_name == "runs":
                    raise RedisConnectionError("offline test")
                return original_enqueue(message, **kwargs)

            monkeypatch.setattr(broker, "enqueue", enqueue)
        body = {"simulated_reply": reply(blocks), "auto_run": True}
        started = client.post(f"/api/intakes/{intake['id']}/draft", json=body)
        assert started.status_code == 202
        broker.join("intakes")
        worker.join()
        state = client.get(f"/api/intakes/{intake['id']}").json()
        if queue_outage:
            assert state["status"] == "drafted" and state["run_prepared"] and state["error"]
            pending = state["pending_run"]
            assert not state.get("run_id")
            monkeypatch.setattr(broker, "enqueue", original_enqueue)
            url = f"/api/intakes/{intake['id']}/confirm"
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(lambda _: client.post(url, json={}), range(2)))
            assert all(r.status_code == 202 and r.json()["id"] == pending for r in responses)
            state = client.get(f"/api/intakes/{intake['id']}").json()
            assert state["run_id"] == pending and not state.get("error")
            assert list(deps.settings.projects_dir.iterdir()) == [
                deps.settings.projects_dir / pending
            ]
        assert state["parameter_search"] == "offline"
        assert state["status"] == "confirmed" and state["auto_adopted"], "有待确认项也直接开写"
        broker.join("runs")
        worker.join()
        assert client.get(f"/api/runs/{state['run_id']}").json()["status"] == "delivered"
        run_dir = deps.settings.projects_dir / state["run_id"]
        delivered = client.get(f"/api/flows/{state['run_id']}/snapshot?view=business").json()

        # 用同一份归档交底重建规划中的看板，避免依赖 Worker 恰好跑到哪一步。
        view = BusinessView(run_dir)
        view.job = {**view.job, "status": "writing"}
        raw, _ = core.apply(core.empty(), flow_projection.baseline())
        working = view.render({
            "seq": raw["version"], "event": {"type": "STATE_SNAPSHOT", "snapshot": raw}
        })  # fmt: skip
        intake_input, intake_web, intake_brief = state["input_nodes"]
        assert intake_web["status"] == "skipped"
        assert intake_web["message"]["text"] == "模拟或录制回放，跳过联网"
        for frame, outline_search in (
            (working, "待检索 · 大纲定下后按测算缺口和客户要求查找公开参考"),
            (delivered, "已跳过 · 本轮未归档公开参考检索结果"),
        ):
            nodes = frame["event"]["snapshot"]["nodes"]
            assert nodes["input"] == intake_input and nodes["brief"] == intake_brief
            assert nodes["web"] == {
                **intake_web, "meta": {**intake_web["meta"], "outlineSearch": outline_search}
            }

        saved = json.loads((run_dir / "input/intake.json").read_text())
        items = [i for rows in saved["draft"]["sections"].values() for i in rows]
        statuses = [i["status"] for i in items]
        assert "待确认" not in statuses and "自动采用" in statuses
        notes = [i["note"] for i in items if i["status"] == "自动采用"]
        assert all(notes), "核对说明留在机制层，供修改轮参考"
    finally:
        worker.stop()
        broker.close()


def test_confirm_reuses_run_id_and_queues_only_after_attachments(tmp_path, monkeypatch):
    from tests.support.intake_reply import reply
    from tests.support.office_files import docx_bytes, pptx_bytes, xlsx_bytes

    from presales.intake.models import Block

    deps = make_deps(tmp_path)
    deps.settings.intakes_dir = tmp_path / "intakes"
    attachments = [("交底.docx", docx_bytes()), ("汇报.pptx", pptx_bytes()),
                   ("参数.xlsx", xlsx_bytes())]  # fmt: skip
    state = intake_flow.create(
        deps.settings, deps.config, "虚构场景，工期待尽调核定。", attachments
    )
    intake_id = state["id"]
    answer = reply([Block.model_validate(b) for b in state["blocks"]], correct=True)
    intake_flow.draft(
        deps.settings, deps.config, intake_id, intake_flow.IntakeModel(simulated_reply=answer)
    )
    enqueued = []
    attempted = []

    def enqueue(run_id):
        target = deps.settings.projects_dir / run_id / "input"
        assert (target / "intake.json").is_file()
        assert (target / "attachments/汇报.pptx").is_file()
        # 整理前的客户原文随运行带走，评分以它为准
        original = (target / "客户原文.md").read_text()
        assert "工期待尽调核定" in original and "汇报.pptx" in original
        attempted.append(run_id)
        if len(attempted) == 1:
            raise RedisConnectionError("offline failure")
        enqueued.append(run_id)

    def copy_failure(*args, **kwargs):
        raise OSError("offline failure")

    url = f"/api/intakes/{intake_id}/confirm"
    with TestClient(create_app(Services(deps, MemoryBus(), enqueue))) as client:
        sign_in(client, deps)
        with monkeypatch.context() as patch:
            patch.setattr(intake_flow.shutil, "copytree", copy_failure)
            assert client.post(url, json={}).status_code == 503
        pending = intake_flow.load(deps.settings, intake_id)["pending_run"]
        assert not attempted
        assert not (deps.settings.projects_dir / pending / "status.json").exists()
        assert client.post(url, json={}).status_code == 503
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(lambda _: client.post(url, json={}), range(2))
        assert first.status_code == second.status_code == 202
        assert first.json()["id"] == second.json()["id"] == pending
        assert client.get(f"/api/intakes/{intake_id}").json()["status"] == "confirmed"
    assert attempted == [pending, pending]
    assert enqueued == [pending]


@pytest.mark.parametrize(
    "error_type, message", [(MiniBridgeError, "Mini"), (TimeLimitExceeded, "超时")]
)
def test_worker_failure_marks_intake_failed_and_allows_restart(
    tmp_path, monkeypatch, error_type, message
):
    client, broker, worker, _ = _intake_service(tmp_path, monkeypatch)
    calls = []

    def unavailable(*args):
        calls.append(1)
        raise error_type("Mini 未配置模型（离线测试）")

    monkeypatch.setattr(intake_flow, "_asker", unavailable)
    try:
        intake = client.post("/api/intakes", data={"text": "虚构测试交底"}).json()
        url = f"/api/intakes/{intake['id']}"
        for _ in range(2):
            assert client.post(f"{url}/draft", json={}).status_code == 202
            broker.join("intakes")
            worker.join()
            state = client.get(url).json()
            assert state["status"] == "failed" and message in state["error"]
        assert len(calls) == 2
    finally:
        worker.stop()
        broker.close()


def test_bad_uploads_are_rejected(tmp_path, monkeypatch):
    client, broker, worker, _ = _intake_service(tmp_path, monkeypatch)
    try:
        bad = client.post("/api/intakes", files=[("files", ("x.exe", b"1"))])
        assert bad.status_code == 400 and "只收" in bad.json()["detail"]
        empty = client.post("/api/intakes", data={"text": " "})
        assert empty.status_code == 422  # 空内容：把关拦下，不入库
        sneaky = client.post("/api/intakes", files=[("files", ("../../.bashrc", b"x"))])
        assert sneaky.status_code == 400
        assert client.get("/api/intakes/IN-20261201-AAAAAAAAAAAAAAAAAAAAAAAAAA").status_code == 404
    finally:
        worker.stop()
        broker.close()


def test_length_scale_intake_list_web_and_cache_headers(tmp_path, monkeypatch):
    client, broker, worker, deps = _intake_service(tmp_path, monkeypatch)
    try:
        scale = client.get("/api/length-scale")
        assert scale.status_code == 200
        assert [t["档"] for t in scale.json()["tiers"]] == ["简版", "规划", "标准", "决策", "满额"]
        assert scale.headers["cache-control"] == "no-store", "接口不让浏览器缓存"
        assert client.get("/api/intakes").json() == []
        client.post("/api/intakes", data={"text": "稳定年可迁移电量为 48 万 kWh。"})
        assert len(client.get("/api/intakes").json()) == 1
    finally:
        worker.stop()
        broker.close()


def test_built_web_is_served_with_fresh_index(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>工作台</title>")
    (dist / "assets/app-abc123.js").write_text("console.log(1)")
    deps = make_deps(tmp_path)
    deps.settings.web_dist = dist
    client = sign_in(TestClient(create_app(Services(deps, MemoryBus(), lambda r: None))), deps)

    page = client.get("/")
    assert page.status_code == 200 and "工作台" in page.text
    assert page.headers["cache-control"] == "no-cache", "入口页每次都向服务器确认"
    asset = client.get("/assets/app-abc123.js")
    assert asset.status_code == 200 and "no-" not in asset.headers.get("cache-control", "")


def _child_run_ids(first: str) -> tuple[str, str]:
    # 三个合法尾号里排除首稿尾号，剩下至少两个互不相同的编号。
    second, third, *_ = (first[:-2] + tail for tail in ("F2", "V2", "V3") if tail != first[-2:])
    return second, third


def test_versions_lists_the_whole_edit_chain(service, tmp_path):
    client, broker, worker, _ = service
    first = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    broker.join("runs")
    worker.join()
    projects = next(p.parent.parent for p in tmp_path.rglob(f"{first}/status.json"))
    base = json.loads((projects / first / "status.json").read_text())
    v2, v3 = _child_run_ids(first)
    for vid, parent, version in ((v2, first, 2), (v3, v2, 3)):
        (projects / vid).mkdir()
        job = {**base, "id": vid, "parent_run": parent, "version": version,
               "edit": {"feedback": f"改第 {version} 版"}}  # fmt: skip
        (projects / vid / "status.json").write_text(json.dumps(job, ensure_ascii=False))
    for asked in (first, v3):
        rows = client.get(f"/api/runs/{asked}/versions").json()
        assert isinstance(rows, list), rows
        assert [r["version"] for r in rows] == [1, 2, 3]
        assert rows[2]["feedback"] == "改第 3 版" and rows[0]["word"] is True


def test_run_list_counts_versions_through_parents_outside_the_page():
    from datetime import UTC, datetime

    from sqlalchemy import select

    from presales.service.api import _versions
    from presales.storage.ledger_db import Base, Run, make_engine, make_sessions

    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    now = datetime.now(UTC)
    with make_sessions(engine).begin() as session:
        for rid, parent in (("A", None), ("B", "A"), ("C", "B"), ("D", None)):
            session.add(Run(id=rid, scenario="x", status="delivered", created_at=now,
                            parent_run_id=parent))  # fmt: skip
    with make_sessions(engine)() as session:
        page = list(session.scalars(select(Run).where(Run.id.in_(["C", "D"]))))
        assert _versions(session, page) == ({"C": 3, "D": 1}, {"C": "A", "D": "D"})


def test_about_is_public(service):
    client = service[0]
    body = client.get("/api/about").json()
    assert "修改功能" in body["markdown"] and "/api/runs/{编号}/edits" in body["markdown"]


def test_edit_is_based_on_latest_delivered_version_and_blocks_branches(service, tmp_path):
    client, broker, worker, _ = service
    first = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    broker.join("runs")
    worker.join()
    projects = next(p.parent.parent for p in tmp_path.rglob(f"{first}/status.json"))
    base = json.loads((projects / first / "status.json").read_text())
    failed, v2 = _child_run_ids(first)
    for vid, status in ((failed, "failed"), (v2, "delivered")):
        (projects / vid).mkdir()
        job = {**base, "id": vid, "parent_run": first, "version": 2, "status": status}
        if status == "failed":
            job.pop("filename", None)
        (projects / vid / "status.json").write_text(json.dumps(job, ensure_ascii=False))
    made = client.post(f"/api/runs/{first}/edits", json={"feedback": "投资改成 100 万"})
    assert made.status_code == 202, made.text
    body = made.json()
    assert body["base"] == v2 and body["base_version"] == 2 and body["version"] == 3
    assert "v2" in body["note"] and "v1" in body["note"]
    again = client.post(f"/api/runs/{v2}/edits", json={"feedback": "再改一次"})
    assert again.status_code == 409 and "v3" in again.json()["detail"]


def test_confirm_rejects_a_stale_plan_token(service, tmp_path):
    client, broker, worker, _ = service
    first = client.post("/api/runs", json={"scenario": scenario()}).json()["id"]
    broker.join("runs")
    worker.join()
    run_dir = next(p.parent for p in tmp_path.rglob(f"{first}/status.json"))
    from presales.scenario import edits as edit_rules

    plan = run_dir / "workspace" / edit_rules.SAVED
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(json.dumps({"改动": []}, ensure_ascii=False))
    token = client.get(f"/api/runs/{first}/edit-plan").json()["plan_token"]
    assert token
    stale = client.post(
        f"/api/runs/{first}/retry", json={"dropped": [], "plan_token": "x" + token[1:]}
    )
    assert stale.status_code == 409 and "修改单" in stale.json()["detail"]
