"""录制回放（旧接口）。实现已迁到 presales.runtime.replay（P1）；run_offline 在流水线迁移后移走。"""
from __future__ import annotations

from pathlib import Path

from materials import context
from presales.config import default_config
from presales.runtime import replay as _replay

CassetteMissError = _replay.CassetteMissError
TRACE_LABEL = _replay.TRACE_LABEL
load = _replay.load
save = _replay.save
from_run_traces = _replay.from_run_traces


class ReplaySessions(_replay.ReplaySessions):
    """旧签名：ReplaySessions(work, ledger, cap, rows, nearest=False)；ask 的 agent 可按位置传。"""

    def __init__(self, work: Path, ledger, cap: int, rows: list[dict], *, nearest: bool = False):
        super().__init__(work, ledger, cap, default_config().context, rows)
        self.nearest = nearest

    def ask(self, chapter, label, slots, agent="writer"):
        return super().ask(chapter, label, slots, agent=agent)


def run_offline(scenario, rows, work, *, length=20000, writer="doubao", nearest=False,
                lessons_store=None, publish=False, figure_mode="placeholder"):
    """已迁到 presales.pipeline.offline.run_offline（P1）；返回旧格式的字典。"""
    from dataclasses import replace

    from presales.pipeline import materials as _materials
    from presales.pipeline.offline import OfflineOptions, run_offline as _run
    from presales.settings import load_settings

    paths = _materials.paths_from(load_settings())
    if lessons_store is not None:
        paths = replace(paths, lessons=lessons_store)
    options = OfflineOptions(length, writer, nearest, publish, figure_mode)
    result = _run(scenario, rows, work, (default_config(), paths), options)
    return {"sections": result.sections, "sessions": result.sessions, "events": result.events,
            "result": result.published}
