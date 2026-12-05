"""只读看板回放。用同一投影解释已归档事件，展示时钟为快速事件留出阅读时间。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from presales import flow_projection
from presales.flowtree import core
from presales.probe.business import business_tree, input_nodes, intake_canvas, intake_moments
from presales.storage import flow_store
from presales.storage.files import read_json


def board_replay(run_dir: Path, events: list[dict[str, Any]]) -> dict[str, Any]:
    """按归档顺序返回五阶段开场与增量帧，seq 标识可见的最后一条运行记录。"""
    archive = run_dir / "input/intake.json"
    inputs = input_nodes(read_json(archive) if archive.is_file() else None)
    initial = input_nodes({"status": "extracted"})
    shell = intake_canvas(initial)
    frames: list[dict[str, Any]] = []
    previous = shell

    def frame(at: float, tree: core.State, seq: int, label: str) -> None:
        nonlocal previous
        frames.append(
            {
                "at": round(at, 3),
                "seq": seq,
                "label": label,
                "delta": [] if previous is tree else core.diff(previous, tree),
            }
        )
        previous = tree

    intake = read_json(archive) if archive.is_file() else {}
    moments = intake_moments(intake)
    at = 0.0
    last: float | None = None
    for when, label, state in moments:
        # 整理阶段按记下的真实时间依次出现（间隔压缩到便于观看）
        stamp = datetime.fromisoformat(when).timestamp()
        at += 1.5 if last is None else min(2.5, max(0.6, stamp - last))
        last = stamp
        frame(at, intake_canvas(input_nodes(state)), -1, label)
    if not moments:
        # 老任务没有整理步骤时间：开场说明是载入归档，不冒充 Agent 调用
        opening_id = "input" if archive.is_file() else "brief"
        opening_label = "载入归档资料" if archive.is_file() else "载入场景交底"
        opening = [dict(n) for n in initial]
        for node in opening:
            if node["id"] == opening_id:
                node.update(
                    label=opening_label,
                    status="running",
                    message=core.message("replay.loading", "回放开场 · 读取本轮已有交底"),
                )
        frame(1.5, intake_canvas(opening), -1, opening_label)
        at = 1.5
    raw, _ = core.apply(core.empty(), flow_projection.baseline())
    at += 1.5
    frame(at, business_tree(raw, inputs), -1, "交底就绪")
    last_time = None
    through = -1
    for index, entry in enumerate(events):
        through = entry.get("seq", index)
        ag = entry.get("ag")
        if not ag:
            continue
        try:
            stamped = {**ag, "timestamp": entry["time"]} if entry.get("time") else ag
            ops = flow_projection.project(raw, stamped, entry.get("writer"))
        except flow_store.Rejected:
            continue
        changed = None
        if ops:
            raw, changed = core.apply(raw, ops)
        if not changed and ag.get("name") != "section.text":
            continue
        timestamp = datetime.fromisoformat(entry["time"]).timestamp()
        gap = timestamp - last_time if last_time is not None else 0
        at += min(2.5, max(0.30, gap))
        last_time = timestamp
        tree = business_tree(raw, inputs) if changed else previous
        label = entry.get("message") or entry.get("label") or "运行中"
        if ag.get("name") == "work.planned":
            label = tree["nodes"]["allocation"]["message"]["text"]
        frame(at, tree, through, label)
        if ag.get("name") == "work.planned":
            at += 1.6  # let the new lanes be seen before the first chapter starts
    if not any(f["seq"] >= 0 for f in frames):
        raise ValueError("本任务缺少可回放的结构化执行记录。")
    frame(at + 0.5, previous, through, "记录结束")
    return {"shell": shell, "frames": frames}
