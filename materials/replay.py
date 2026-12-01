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


def run_offline(scenario: dict, rows: list[dict], work: Path, *, length: int = 20000,
                writer: str = "doubao", nearest: bool = False, lessons_store: Path | None = None,
                publish: bool = False, figure_mode: str = "placeholder") -> dict:
    """离线重跑：规划 + 两批写作；publish=True 时继续插图、装配、落盘钩子、发布 Word。

    模型回复全部取自录制；配图默认用本地占位图。整个过程不调用任何模型或生图接口。

    Returns:
        {"sections"（写作完成时的正文）, "sessions", "events", "result"（发布结果，未发布时为 None）}
    """
    from benchmark import asset_pass, case
    from materials import lessons, workflow

    job = {**scenario, **workflow.validate({**scenario, "length": length, "figure_mode": figure_mode}),
           "writer": writer}
    events: list[tuple[str, str]] = []

    def event(label, message, detail=""):
        events.append((label, message))

    original = lessons.STORE
    if lessons_store is not None:
        lessons.STORE = lessons_store
    result = None
    try:
        cfg, locked = workflow.setup(work, job)
        cards = {}
        for i, (_, units) in enumerate(case.CHAPTERS, 1):
            for j, unit in enumerate(units, 1):
                key = f"{i}{j}"
                name, ref, kind, _ = unit
                card, retrieval = asset_pass.asset_card(work, key, name, ref, kind)
                cards[key] = (unit, case.case_profile(work, ref), card, retrieval)
        sessions = ReplaySessions(work, context.Ledger(work), len(case.CHAPTERS) + 1, rows, nearest=nearest)
        sections = workflow.write_waves(sessions, job, work, cards, event)
        written = dict(sections)  # 插图回填与装配会就地改写正文，先留一份写作完成时的副本
        if publish:
            figures = {slot: workflow.do_figure(work, slot, event) for slot in sorted(workflow.TECHNICAL)}
            figures.update(workflow.render_marked(work, sections, event))
            approved = workflow.finalize(work, job, cfg, locked, sections, figures)
            result = workflow.publish(work, cfg, approved, figures, event)
    finally:
        lessons.STORE = original
    return {"sections": written, "sessions": sessions, "events": events, "result": result}
