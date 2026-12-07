"""运行诊断报告：只给管理员看；没有报告时 404。"""

import json

from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps

from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus

RUN_ID = "RUN-20261201-01M8R1V4FGVM5P53V89Y82PSQG"


def _client(tmp_path, role):
    deps = make_deps(tmp_path)
    run_dir = deps.settings.projects_dir / RUN_ID
    (run_dir / "诊断").mkdir(parents=True)
    (run_dir / "status.json").write_text(json.dumps({"status": "delivered"}))
    app = create_app(Services(deps, MemoryBus(), lambda run_id: None))
    return sign_in(TestClient(app), deps, role=role), run_dir


def test_admin_reads_report(tmp_path):
    client, run_dir = _client(tmp_path, "admin")
    url = f"/api/runs/{RUN_ID}/diagnosis"
    assert client.get(url).status_code == 404
    (run_dir / "诊断" / "运行诊断.md").write_text("# 运行诊断\n写作 8 节共 14 稿", encoding="utf-8")
    assert "14 稿" in client.get(url).json()["markdown"]


def test_member_cannot_read_report(tmp_path):
    client, run_dir = _client(tmp_path, "user")
    (run_dir / "诊断" / "运行诊断.md").write_text("# 运行诊断", encoding="utf-8")
    assert client.get(f"/api/runs/{RUN_ID}/diagnosis").status_code == 403
