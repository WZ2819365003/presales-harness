"""队列与阶段测试的公共环境：临时目录里的配置、SQLite 账本、内存事件总线。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from presales.config import load_config
from presales.pipeline.stages import StageDeps
from presales.settings import PROJECT_ROOT, Settings, StorageKind
from presales.storage.ledger_db import Base, make_engine, make_sessions

SCENARIO = PROJECT_ROOT / "config/scenarios/cold-chain.json"


def scenario() -> dict[str, Any]:
    """冷链情景。"""
    return json.loads(SCENARIO.read_text())


def make_deps(tmp: Path) -> StageDeps:
    """临时目录里的编排依赖（文件版 SQLite，便于多线程）。"""
    tmp.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        storage=StorageKind.LOCAL,
        projects_dir=tmp / "projects",
        intakes_dir=tmp / "intakes",
        local_storage_dir=tmp / "objects",
        database_url=f"sqlite:///{tmp / 'ledger.db'}",
    )
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    return StageDeps(settings, load_config(), make_sessions(engine))
