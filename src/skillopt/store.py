"""插件状态：一个 JSON 文件（信号、问题、候选修改）加一个备份目录，读写加文件锁。"""

from __future__ import annotations

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class Store:
    """状态目录：state.json 记录全部数据，backups/ 存应用修改前的原文件（回滚用）。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.file = root / "state.json"
        self.backups = root / "backups"

    def load(self) -> dict[str, Any]:
        """读出状态；还没有时返回空状态。"""
        if self.file.is_file():
            return json.loads(self.file.read_text())
        return {"signals": {}, "cases": {}, "proposals": {}}

    @contextmanager
    def edit(self) -> Iterator[dict[str, Any]]:
        """加锁读出状态，退出时原子写回。"""
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / "state.lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            state = self.load()
            yield state
            temp = self.file.with_suffix(".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False, indent=1))
            os.replace(temp, self.file)
