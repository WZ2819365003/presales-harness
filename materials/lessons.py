"""P4 cross-run writing lessons.

Lessons live outside any single run in ``.runtime/lessons.json``. Each lesson keeps
its source runs, hit count, last-seen time and a status:

* ``生效``   – injected into writer messages (mechanical gate lessons start here,
               because the gates themselves are the ground truth);
* ``待确认`` – proposed from scorer issues; a person approves it before use;
* ``降级``   – not hit for ``DECAY_RUNS`` consecutive runs, no longer injected.
               A new hit restores it to ``生效``.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path

import runtime

STORE = runtime.ROOT / ".runtime/lessons.json"
from presales.config import default_config
from presales.domain import lessons as _rules

DECAY_RUNS = default_config().lessons.decay_runs
INJECT_LIMIT = default_config().lessons.inject_limit
LOCK = threading.Lock()


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load() -> dict:
    if STORE.is_file():
        return json.loads(STORE.read_text())
    return {"说明": __doc__.strip().splitlines()[0], "经验": {}}


def save(data: dict):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    runtime.dump(STORE, data)


def _gate_lessons(problem: str, body_lines: list[str]) -> list[tuple[str, str, str, str]]:
    """（键, 类别, 规则, 示例）。规则已迁到 presales.domain.lessons。"""
    return [(h.key, h.category, h.rule, h.sample) for h in _rules.extract_hits(problem, body_lines)]


def learn_from_run(work: Path, run_id: str) -> dict:
    """读一轮运行的逐稿日志，更新经验库。"""
    hits = []
    for file in sorted((work / "logs").glob("section-*-attempt-*.json")):
        data = json.loads(file.read_text())
        body = file.with_suffix(".md")
        lines = body.read_text().splitlines() if body.is_file() else []
        for problem in data.get("problems", []):
            hits.extend(_rules.extract_hits(problem, lines))
    with LOCK:
        state = load()
        summary = _rules.apply_run(state, hits, run_id, now=_now(), decay_runs=DECAY_RUNS)
        if not summary.get("跳过"):
            save(state)
    return summary


def propose_from_score(answer: dict, run_id: str) -> int:
    """评分里严重或重要的内容类问题记为待确认经验。"""
    with LOCK:
        state = load()
        added = _rules.apply_score(state, answer.get("issues", []), run_id, now=_now())
        save(state)
    return added


def set_status(key: str, status: str) -> dict:
    with LOCK:
        data = load()
        if key not in data["经验"]:
            raise KeyError(f"没有经验条目 {key}")
        data["经验"][key]["状态"] = status
        save(data)
        return data["经验"][key]


def active() -> list[tuple[str, dict]]:
    return _rules.select_active(load(), INJECT_LIMIT)


def slot_text() -> tuple[str, list[str]]:
    rows = active()
    return _rules.slot_text(rows), [k for k, _ in rows]
