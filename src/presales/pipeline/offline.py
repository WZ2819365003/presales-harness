"""离线回放整条流水线：和真实运行走同一套代码，只把会话池换成回放版，配图默认用占位图。

不调用任何模型或生图接口。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from presales.agents.context import RunContext
from presales.config import AppConfig
from presales.pipeline import materials
from presales.runtime import sessions
from presales.runtime.replay import Cassette, ReplaySessions
from presales.scenario import outline as outlines
from presales.storage.files import read_json
from presales.storage.lessons_store import LessonsStore


@dataclass(frozen=True)
class OfflineOptions:
    """离线回放的选项。"""

    length: int = 20000
    writer: str = "doubao"
    nearest: bool = False
    publish: bool = False
    figure_mode: str = "placeholder"


@dataclass
class OfflineResult:
    """离线回放的结果。sections 是写作完成时的正文（插图与装配之前）。"""

    sections: dict[str, str]
    sessions: ReplaySessions
    events: list[tuple[str, str]]
    published: dict[str, Any] | None


def run_offline(
    scenario: Mapping[str, Any],
    cassette: Cassette,
    work: Path,
    deps: tuple[AppConfig, materials.Paths],
    options: OfflineOptions,
) -> OfflineResult:
    """离线重跑：规划 + 两批写作；options.publish 时继续插图、装配、写后钩子、发布 Word。"""
    config, paths = deps
    payload = {**scenario, "length": options.length, "figure_mode": options.figure_mode}
    job = {**scenario, **materials.validate_payload(payload, config), "writer": options.writer}
    events: list[tuple[str, str]] = []

    def event(label: str, message: str, detail: str = "", *, ag: dict | None = None) -> None:
        del detail, ag
        events.append((label, message))

    prepared = materials.prepare(work, job, event, paths.engine)
    cap = outlines.MAX_CHAPTERS + materials.PLANNER_SESSIONS
    pool = ReplaySessions(work, sessions.Ledger(work), cap, config.context, cassette)
    pool.nearest = options.nearest
    ctx = RunContext(work, job, event, pool, config, paths.engine)
    store = LessonsStore(paths.lessons, config.lessons)
    if not options.publish:
        materials.inject_lessons(ctx, store)
        written = materials.write_waves(ctx, prepared.materials, read_json(paths.ruler))
        return OfflineResult(dict(written), pool, events, None)
    written_all = materials.write_all(ctx, store, paths, prepared)
    published = materials.publish_all(ctx, prepared, written_all)
    return OfflineResult(written_all.snapshot, pool, events, published)
