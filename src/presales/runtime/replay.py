"""录制回放：用录下的模型回复代替真实调用，开发和测试不花钱。

两种录制来源：
* 新运行：会话池每次真实调用后写入 logs/cassette.jsonl，带完整请求，按请求哈希精确匹配。
* 历史运行：从 logs/opencode/*.jsonl 回执里取出写作与规划的回复。当时没保存请求，只能按调用
  标签（如「材料-42-2」）匹配；同一标签出现多次时取最后一次。

匹配不到就抛 CassetteMissError，绝不悄悄转去调用真实 API。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from presales.config import ContextConfig
from presales.domain import messages
from presales.runtime.sessions import ChapterSessions, Ledger, Transport

TRACE_LABEL = re.compile(r"^(?P<label>(?:材料|规划)-.+)-[0-9a-f]{8}$")
_SECTION_OF = re.compile(r"^(材料-\d+)-")

Cassette = list[dict[str, Any]]
"""录制条目：label、agent、request_sha、request、text。"""


class CassetteMissError(LookupError):
    """回放时找不到对应的录制。"""


def load(path: Path) -> Cassette:
    """读录制文件（每行一条 JSON）。"""
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def save(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
    """写录制文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def _trace_entry(trace: Path) -> dict[str, Any] | None:
    match = TRACE_LABEL.match(trace.stem)
    if not match:
        return None
    lines = trace.read_text().splitlines()
    events = [json.loads(line) for line in lines if line.strip().startswith("{")]
    text = "".join(
        (e.get("part") or {}).get("text", "") for e in events if e.get("type") == "text"
    ).strip()
    if not text:
        return None
    label = match.group("label")
    return {
        "time": min((e.get("timestamp", 0) for e in events), default=0),
        "label": label,
        "agent": "planner" if label.startswith("规划") else "writer",
        "request_sha": None,
        "request": None,
        "text": text,
    }


def from_run_traces(run_dir: Path) -> Cassette:
    """把一轮历史运行的写作、规划回执转成录制条目（按时间排序）。"""
    traces = (run_dir / "workspace/logs/opencode").glob("*.jsonl")
    rows = [row for trace in traces if (row := _trace_entry(trace))]
    return sorted(rows, key=lambda r: r["time"])


class ReplaySessions(ChapterSessions):
    """与会话池接口相同，只把“调用 OpenCode”换成查录制。上限、拼装、账本照常工作。"""

    def __init__(
        self,
        work: Path,
        ledger: Ledger,
        cap: int,
        context: ContextConfig,
        rows: Cassette,
    ) -> None:
        """创建回放会话池（严格模式）。需要近似回放时把 nearest 设为 True。"""
        super().__init__(None, work, ledger, cap, context)
        self.rows = rows
        self.nearest = False
        self.approximate: list[str] = []
        self.used: list[str] = []
        self._by_sha = {r["request_sha"]: r for r in rows if r.get("request_sha")}
        self._by_label = {(r["agent"], r["label"]): r for r in rows}
        self._counter = 0

    def _transport(self, agent: str, session: str, message: str, label: str) -> Transport:
        row = self._by_sha.get(messages.request_sha(agent, message))
        same_label = self._by_label.get((agent, label))
        if row is None and same_label is not None and not same_label.get("request_sha"):
            row = same_label
        if row is None and self.nearest:
            row = same_label or self._nearest(agent, label)
            if row is not None:
                self.approximate.append(f"{label}←{row['label']}")
        if row is None:
            raise CassetteMissError(f"录制里没有这次调用：{agent} {label}")
        self.used.append(label)
        with self.lock:
            self._counter += 1
            sid = session or f"ses_replay_{self._counter:04d}"
        events = [
            {"type": "text", "sessionID": sid, "part": {"text": row["text"]}},
            {"type": "step_finish", "sessionID": sid, "part": {"tokens": {}}},
        ]
        stdout = "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        return Transport(stdout, 0, "", replayed=True)

    def _nearest(self, agent: str, label: str) -> dict[str, Any] | None:
        """近似回放：同一小节最近一次录下的回复（续写批次除外）。只用于历史录制。"""
        section = _SECTION_OF.match(label)
        if not section:
            return None
        prefix = section.group(1) + "-"
        same = [
            r
            for r in self.rows
            if r["agent"] == agent and r["label"].startswith(prefix) and "-续" not in r["label"]
        ]
        return same[-1] if same else None
