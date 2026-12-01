"""录制回放：用录下的模型回复代替真实调用，开发和测试不花钱。

两种录制来源：
* 新运行：ChapterSessions 每次真实调用后写入 logs/cassette.jsonl，带完整请求，按请求哈希精确匹配。
* 历史运行：从 logs/opencode/*.jsonl 的回执里取出写作与规划的回复。当时没保存请求，只能按调用标签
  （如「材料-42-2」）匹配。同一标签出现多次时取最后一次。

匹配不到就抛 CassetteMissError，绝不悄悄转去调用真实 API。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from materials import context

TRACE_LABEL = re.compile(r"^(?P<label>(?:材料|规划)-.+)-[0-9a-f]{8}$")


class CassetteMissError(LookupError):
    """回放时找不到对应的录制。"""


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def from_run_traces(run_dir: Path) -> list[dict]:
    """把一轮历史运行的写作、规划回执转成录制条目（按时间排序）。"""
    rows = []
    for trace in (run_dir / "workspace/logs/opencode").glob("*.jsonl"):
        match = TRACE_LABEL.match(trace.stem)
        if not match:
            continue
        events = [json.loads(line) for line in trace.read_text().splitlines() if line.strip().startswith("{")]
        text = "".join((e.get("part") or {}).get("text", "") for e in events if e.get("type") == "text").strip()
        if not text:
            continue
        label = match.group("label")
        rows.append({"time": min((e.get("timestamp", 0) for e in events), default=0), "label": label,
                     "agent": "planner" if label.startswith("规划") else "writer",
                     "request_sha": None, "request": None, "text": text})
    return sorted(rows, key=lambda r: r["time"])


def save(rows: list[dict], path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


class ReplaySessions(context.ChapterSessions):
    """与 ChapterSessions 接口相同，只把“调用 OpenCode”换成查录制。会话上限、槽位拼装、账本照常工作。"""

    def __init__(self, work: Path, ledger: context.Ledger, cap: int, rows: list[dict], *, nearest: bool = False):
        """创建回放会话。

        nearest=True 是“近似回放”：找不到某次调用时，用同一小节最近一次录下的回复顶上，并记入
        self.approximate。只用于历史录制（当时没存请求、流程已与现在不同）做回归测试；默认严格模式。
        """
        super().__init__(None, work, ledger, cap)
        self.rows = rows
        self.nearest = nearest
        self.approximate: list[str] = []
        self.by_sha = {r["request_sha"]: r for r in rows if r.get("request_sha")}
        self.by_label: dict[str, dict] = {}
        for row in rows:
            self.by_label[row["label"]] = row
        self.used: list[str] = []
        self._counter = 0

    def _transport(self, agent: str, session: str, message: str, label: str) -> tuple[str, int, str, bool]:
        row = self.by_sha.get(context.request_sha(agent, message)) or self.by_label.get(label)
        if row is None and self.nearest:
            row = self._nearest(agent, label)
            if row is not None:
                self.approximate.append(f"{label}←{row['label']}")
        if row is None:
            raise CassetteMissError(f"录制里没有这次调用：{agent} {label}")
        self.used.append(label)
        with self.lock:
            self._counter += 1
            sid = session or f"ses_replay_{self._counter:04d}"
        events = [{"type": "text", "sessionID": sid, "part": {"text": row["text"]}},
                  {"type": "step_finish", "sessionID": sid, "part": {"tokens": {}}}]
        return "\n".join(json.dumps(e, ensure_ascii=False) for e in events), 0, "", True

    def _nearest(self, agent: str, label: str) -> dict | None:
        section = re.match(r"^(材料-\d+)-", label)
        if not section:
            return None
        same = [r for r in self.rows if r["agent"] == agent and r["label"].startswith(section.group(1) + "-")
                and "-续" not in r["label"]]
        return same[-1] if same else None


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
