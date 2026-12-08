"""运行中按图位取图：生成一张就能取一张；没生成或图位名不合法时 404。"""

import json

from fastapi.testclient import TestClient
from tests.support.auth import sign_in
from tests.support.runs import make_deps

from presales.service.api import Services, create_app
from presales.service.bus import MemoryBus

RUN_ID = "RUN-20261201-01M8R1V4FGVM5P53V89Y82PSQH"


def test_figure_is_served_once_generated(tmp_path):
    deps = make_deps(tmp_path)
    run_dir = deps.settings.projects_dir / RUN_ID
    folder = run_dir / "workspace/project/素材库/AI生图"
    folder.mkdir(parents=True)
    (run_dir / "status.json").write_text(json.dumps({"status": "writing"}))
    client = sign_in(TestClient(create_app(Services(deps, MemoryBus(), lambda r: None))), deps)
    url = f"/api/runs/{RUN_ID}/figures/11"
    assert client.get(url).status_code == 404

    (folder / "fig11.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (folder / "fig11.json").write_text(json.dumps({"filename": "fig11.png", "caption": "架构"}))
    response = client.get(url)
    assert response.status_code == 200 and response.content.startswith(b"\x89PNG")

    (folder / "fig12.json").write_text(json.dumps({"filename": "../../status.json"}))
    assert client.get(f"/api/runs/{RUN_ID}/figures/12").status_code == 404
    assert client.get(f"/api/runs/{RUN_ID}/figures/..%2Fx").status_code == 404
