"""公开演示只读取明确发布的运行，不把账号元数据带出。"""

from datetime import UTC, datetime

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps

from presales.domain.run_id import new_intake_id, new_run_id
from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus
from presales.storage.files import write_json
from presales.storage.ledger_db import Run


def test_all_resource_routes_declare_their_guard(tmp_path):
    app = create_app(Services(make_deps(tmp_path), MemoryBus(), lambda _: None))
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        names = {d.call.__name__ for d in route.dependant.dependencies}
        read = bool(route.methods & {"GET", "HEAD"})
        if route.path.startswith("/api/runs/{run_id}"):
            assert ("seen_dir" if read else "editable_run") in names, route.path
        if route.path.startswith("/api/intakes/{intake_id}"):
            assert ("seen_intake" if read else "editable_intake") in names, route.path
        if route.path.startswith("/api/flows/{flow_id}"):
            assert "check_flow" in names, route.path
        if route.path.endswith("/diagnosis"):
            assert "require_admin" in names, route.path


@pytest.mark.parametrize("publish", [None, False, True])
def test_task_views_do_not_echo_owner_and_demo_uses_allowlist(tmp_path, monkeypatch, publish):
    now = datetime(2026, 12, 1, tzinfo=UTC)
    chosen, old = [new_run_id(now, bytes([n]) * 10) for n in (1, 2)]
    chosen_intake, old_intake = [new_intake_id(now, bytes([n]) * 10) for n in (1, 2)]
    if publish is None:
        monkeypatch.delenv("PRESALES_DEMO_RUN_IDS", raising=False)
    else:
        monkeypatch.setenv("PRESALES_DEMO_RUN_IDS", chosen if publish else "")
    deps = make_deps(tmp_path)
    client = TestClient(create_app(Services(deps, MemoryBus(), lambda _: None)))
    owner = "owner@example.invalid"
    sign_in(client, deps, username=owner)
    client.headers.pop("Authorization")
    with deps.db.begin() as session:
        for rid, iid in ((chosen, chosen_intake), (old, old_intake)):
            session.add(
                Run(id=rid, created_at=now, status="delivered", scenario="demo", owner=owner)
            )
            (deps.settings.projects_dir / rid).mkdir(parents=True)
            (deps.settings.intakes_dir / iid).mkdir(parents=True)
            write_json(deps.settings.projects_dir / rid / "status.json", {"owner": owner})
            write_json(
                deps.settings.intakes_dir / iid / "intake.json",
                {
                    "id": iid,
                    "created": now.isoformat(),
                    "status": "confirmed",
                    "owner": owner,
                    "run_id": rid,
                },  # fmt: skip
            )
    visible = {chosen, old} if publish is None else ({chosen} if publish else set())
    for resource, pairs in (
        ("runs", [(chosen, chosen), (old, old)]),
        ("intakes", [(chosen, chosen_intake), (old, old_intake)]),
    ):
        rows = client.get(f"/api/{resource}").json()
        assert {row["id"] for row in rows} == {item for rid, item in pairs if rid in visible}
        assert all("owner" not in row for row in rows)
        for rid, item in pairs:
            response = client.get(f"/api/{resource}/{item}")
            assert response.status_code == (200 if rid in visible else 404)
            assert owner not in response.text
            assert "owner" not in response.json()
    if publish is not None:
        assert client.get(f"/api/runs/{old}/versions").status_code == 404
        assert client.get(f"/api/flows/{old}/snapshot").status_code == 404

    sign_in(client, deps, username="operator")
    assert {row["id"] for row in client.get("/api/runs").json()} == {chosen, old}
