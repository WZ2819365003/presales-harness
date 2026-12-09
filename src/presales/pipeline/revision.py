"""改稿轮的文件操作：从上一版复制工作目录、同一版只认一份修改单、把确认后的修改单落到工作目录。

改稿轮是挂在上一版下面的新运行（parent_run）。上一版的目录一字不动，旧 Word 一直能下载。
复制过来的工作目录里有上一版的写作会话（.native-state），改稿在原会话里接着问，走缓存。
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from presales.scenario import edits
from presales.scenario import outline as outlines
from presales.storage.files import read_json, write_json

SKIP = ("交付", "诊断", "status.json")
"""不复制：上一版的成品、诊断和运行状态。"""
DROP = (
    "logs/context-ledger.jsonl",  # 费用从零记：改稿轮只算自己花的
    "logs/checkpoint-write.json",  # 写作阶段要重跑
    edits.SAVED,
    edits.EDITS,
    "logs/edit-applied.json",
)
APPLIED = "logs/edit-applied.json"
CLAIM = "edit-claim.json"
"""上一版目录里的“已被哪一轮改稿确认”：同一版只认一份修改单。"""
WAVES = "logs/checkpoint-waves.json"
BOARD = "logs/state-board.json"
CALC = "logs/calc-plan.json"


def copy_parent(parent_dir: Path, run_dir: Path) -> None:
    """把上一版的运行目录（成品、诊断、状态除外）复制到改稿轮，清掉只属于上一轮的记录。"""
    run_dir.mkdir(parents=True, mode=0o700)
    for item in parent_dir.iterdir():
        if item.name in SKIP or item.name == CLAIM:
            continue
        target = run_dir / item.name
        if item.is_dir():
            shutil.copytree(item, target, symlinks=True)
        else:
            shutil.copy2(item, target)
    work = run_dir / "workspace"
    for rel in DROP:
        (work / rel).unlink(missing_ok=True)


def history(parent: Mapping[str, Any]) -> list[str]:
    """历次意见（从早到晚）：上一版自己的历史，加上一版这轮的意见。"""
    edit = parent.get("edit") or {}
    return [*edit.get("history", []), *([edit["feedback"]] if edit.get("feedback") else [])]


def claim(parent_dir: Path, run_id: str) -> None:
    """确认修改单前占住上一版：已被别的改稿轮确认过就拒绝（两人从同一版同时提交，只有一人生效）。

    Raises:
        ValueError: 这一版已经按另一份修改单改过。
    """
    path = parent_dir / CLAIM
    try:
        handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        holder = json.loads(path.read_text()).get("run")
        if holder == run_id:
            return
        raise ValueError(
            f"这一版已经按另一份修改单（{holder}）改过了；请在最新一版上再提意见。"
        ) from None
    with os.fdopen(handle, "w") as out:
        json.dump({"run": run_id, "at": datetime.now().astimezone().isoformat()}, out)


def apply(work: Path, plan: Mapping[str, Any], dropped: Sequence[str]) -> list[dict[str, Any]]:
    """把确认后的修改单落到工作目录（只做一次，续跑直接返回上次的结果）。

    - 调结构：存新大纲；旧正文按对照挪到新节号（改名的换掉 ## 标题）；规划和写作检查点作废，
      写作阶段按新大纲重做分工，没改的节直接复用原文。
    - 不调结构：写作检查点保留（规划、会话、正文都复用），只把批次清零，让写作阶段走一遍改稿批次。
    - 要改的节：定点修订把原文挪成底稿（section-XX.base.json），重写和新写删掉原文。
    - 测算口径变了：删掉取参回答，写作阶段按意见重新取参、锁数。

    Returns:
        要改的节（含依赖）。
    """
    if (work / APPLIED).is_file():
        return read_json(work / edits.EDITS)["改动"]
    logs = work / "logs"
    items = edits.selected(plan, dropped)
    if plan.get("结构"):
        _restructure(work, plan)
    elif (work / WAVES).is_file():
        saved = read_json(work / WAVES)
        saved.update(waves_done=[], complete=True)
        write_json(work / WAVES, saved)
    for item in items:
        path = logs / f"section-{item['节']}.json"
        if item["动作"] == "定点修订" and path.is_file():
            path.replace(logs / f"section-{item['节']}.base.json")
        else:
            path.unlink(missing_ok=True)
    if plan.get("测算"):
        (work / CALC).unlink(missing_ok=True)
    write_json(work / edits.EDITS, {"改动": items, "测算": plan.get("测算")})
    write_json(work / APPLIED, {"改动": [i["节"] for i in items], "删除": plan.get("删除") or []})
    return items


def _restructure(work: Path, plan: Mapping[str, Any]) -> None:
    logs = work / "logs"
    new = outlines.from_json(plan["结构"])
    heads = {key: unit[0] for key, unit in new.sections().items()}
    moved: dict[str, dict[str, Any]] = {}
    for key, old in plan["对照"].items():
        if old and (logs / f"section-{old}.json").is_file():
            moved[key] = read_json(logs / f"section-{old}.json")
    for path in logs.glob("section-[0-9][0-9].json"):
        path.unlink()
    for key, record in moved.items():
        record["body"] = retitle(record["body"], heads[key])
        write_json(logs / f"section-{key}.json", record)
    outlines.save(work, new)
    for rel in (WAVES, BOARD):
        (work / rel).unlink(missing_ok=True)


def retitle(body: str, heading: str) -> str:
    """换掉正文开头的 ## 标题（改名的节）；其余一字不动。"""
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("## "):
            lines[i] = f"## {heading}"
            break
    return "\n".join(lines)
