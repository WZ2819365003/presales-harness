"""跨运行写作经验库的存取：一个 JSON 文件加文件锁，规则在 presales.domain.lessons。

迁移阶段 P2 会把它换成 PostgreSQL 表，对外的方法保持不变。
"""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from presales.config import LessonsConfig
from presales.domain import lessons as rules
from presales.storage.files import write_json

DESCRIPTION = "跨运行写作经验库：机械检查经验自动生效，评分经验待确认，久未命中自动降级。"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class UnknownLessonError(KeyError):
    """没有这条经验。"""


class LessonsStore:
    """经验库。"""

    def __init__(self, path: Path, config: LessonsConfig) -> None:
        """经验库存在 path 指向的 JSON 文件里。"""
        self.path = path.resolve()
        self.config = config

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # JSON 文件会被原子替换，锁固定在相邻文件上，供 App 和 CLI 共享。
        lock_path = self.path.with_name(self.path.name + ".lock")
        with lock_path.open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            yield

    def load(self) -> dict[str, Any]:
        """读出整个经验库；文件不存在时返回空库。"""
        if self.path.is_file():
            return json.loads(self.path.read_text())
        return {"说明": DESCRIPTION, "经验": {}}

    def _save(self, state: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_json(self.path, state)

    def learn_from_run(self, work: Path, run_id: str) -> dict[str, Any]:
        """读一轮运行的逐稿日志，用阻断级退改更新经验库，返回摘要。"""
        hits = []
        for file in sorted((work / "logs").glob("section-*-attempt-*.json")):
            data = json.loads(file.read_text())
            body = file.with_suffix(".md")
            lines = body.read_text().splitlines() if body.is_file() else []
            for problem in data.get("problems", []):
                hits.extend(rules.extract_hits(problem, lines))
        with self._transaction():
            state = self.load()
            summary = rules.apply_run(
                state, hits, run_id, now=_now(), decay_runs=self.config.decay_runs
            )
            if not summary.get("跳过"):
                self._save(state)
        return summary

    def propose_from_score(self, answer: dict[str, Any], run_id: str) -> int:
        """评分里严重或重要的内容类问题记为待确认经验，返回新增条数。"""
        with self._transaction():
            state = self.load()
            added = rules.apply_score(state, answer.get("issues", []), run_id, now=_now())
            self._save(state)
        return added

    def set_status(self, key: str, status: str) -> dict[str, Any]:
        """人工确认或否决一条经验。

        Raises:
            UnknownLessonError: 没有这条经验。
        """
        with self._transaction():
            state = self.load()
            if key not in state["经验"]:
                raise UnknownLessonError(f"没有经验条目 {key}")
            state["经验"][key]["状态"] = status
            self._save(state)
            return state["经验"][key]

    def active(self) -> list[tuple[str, dict[str, Any]]]:
        """要注入写作消息的生效经验。"""
        return rules.select_active(self.load(), self.config.inject_limit)

    def slot_text(self) -> tuple[str, list[str]]:
        """（写作消息里的“经验”槽位文字, 注入了哪些经验键）。"""
        rows = self.active()
        return rules.slot_text(rows), [k for k, _ in rows]
