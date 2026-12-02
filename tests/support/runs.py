"""队列与阶段测试的公共环境：临时目录里的配置、SQLite 账本、内存事件总线。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from presales.config import load_config
from presales.pipeline.stages import StageDeps
from presales.settings import PROJECT_ROOT, Settings, StorageKind
from presales.storage.ledger_db import Base, make_engine, make_sessions

SCENARIO = PROJECT_ROOT / "config/scenarios/cold-chain.json"


@dataclass
class Sink:
    """记下推给订阅者的事件。"""

    seen: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def __call__(self, run_id: str, event: dict[str, Any]) -> None:
        self.seen.append((run_id, event))


def scenario() -> dict[str, Any]:
    """冷链情景。"""
    return json.loads(SCENARIO.read_text())


def make_deps(tmp: Path, sink: Any = None) -> StageDeps:
    """临时目录里的编排依赖（文件版 SQLite，便于多线程）。"""
    tmp.mkdir(parents=True, exist_ok=True)
    settings = Settings(
        storage=StorageKind.LOCAL,
        projects_dir=tmp / "projects",
        local_storage_dir=tmp / "objects",
        database_url=f"sqlite:///{tmp / 'ledger.db'}",
    )
    engine = make_engine(settings.database_url)
    Base.metadata.create_all(engine)
    return StageDeps(
        settings, load_config(), make_sessions(engine), sink or Sink(), flow_strict=True
    )
