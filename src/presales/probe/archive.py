"""将独立采集的正文与只读业务归档按原始顺序合并。"""

import fcntl
import json
import os
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from presales.domain import run_events as ag
from presales.storage.files import read_json

_PREVIEWS = "workspace/logs/draft-previews.jsonl"


@contextmanager
def _view_lock(run_dir: Path, mode: int) -> Iterator[None]:
    # 只有探针和读者使用这把锁，Worker 替换 status.json 始终独立。
    fd = os.open(run_dir, os.O_RDONLY)
    try:
        fcntl.flock(fd, mode)
        yield
    finally:
        os.close(fd)


def append_preview(run_dir: Path, writer: str | None, value: dict[str, Any]) -> None:
    """用最近的业务序号定位正文。同一读者已经看到的历史前缀不会被插入新记录。"""
    with _view_lock(run_dir, fcntl.LOCK_EX):
        job = read_json(run_dir / "status.json")
        events = job["events"]
        if job["status"] != "writing" or not events or events[-1].get("writer") != writer:
            return
        now = datetime.now().astimezone()
        event = ag.custom("section.text", value)
        event["timestamp"] = int(now.timestamp() * 1000)
        row = {
            "after": events[-1]["seq"],
            "time": now.isoformat(),
            "label": "正文",
            "message": f"{value['section']} 第 {value['draft']} 稿正在写作",
            "ag": event,
        }
        # 前置换行使进程中断留下的半行不会污染下一条记录。
        with (run_dir / _PREVIEWS).open("ab") as out:
            out.write(b"\n" + json.dumps(row, ensure_ascii=False).encode() + b"\n")


def read_archive(run_dir: Path) -> dict[str, Any]:
    """读取一致的公共事件前缀。历史任务内嵌的正文记录原样返回。"""
    with _view_lock(run_dir, fcntl.LOCK_SH):
        job = read_json(run_dir / "status.json")
        path = run_dir / _PREVIEWS
        if not path.is_file():
            return job
        lines = path.read_bytes().splitlines()
    previews: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for line in lines:
        if line:
            try:
                row = json.loads(line)
                previews[row.pop("after")].append(row)
            except (ValueError, KeyError, TypeError):
                continue  # 进程被杀时，最后一次增量可能只写了一半
    combined = []
    for index, entry in enumerate(job["events"]):
        seq = entry.get("seq", index)
        for item in (entry, *previews.get(seq, [])):
            combined.append({**item, "seq": len(combined)})
    return {**job, "events": combined}
