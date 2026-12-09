"""改稿轮的文件操作：从上一版复制工作目录、同一版只认一份修改单、把确认后的修改单落到工作目录。

改稿轮是挂在上一版下面的新运行（parent_run）。上一版的目录一字不动，旧 Word 一直能下载。
复制过来的工作目录里有上一版的写作会话（.native-state），改稿在原会话里接着问，走缓存。
"""

from __future__ import annotations

import contextlib
import fcntl
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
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


def holder(parent_dir: Path) -> str | None:
    """上一版被哪一轮改稿确认占住了；没人占返回 None。"""
    path = parent_dir / CLAIM
    return str(read_json(path)["run"]) if path.is_file() else None


def claim(
    parent_dir: Path, run_id: str, dropped: Sequence[str], released: Callable[[str], bool]
) -> list[str]:
    """确认修改单：占住上一版（同一版只认一份修改单），返回生效的取消勾选。

    读占位、判断、写占位放在上一版目录的文件锁里一次做完（单机部署，API 和 Worker 共用这把锁），
    并发请求只能一个一个来，不会两个都以为自己占到了。

    - 没人占：写入本轮和取消勾选。
    - 本轮已占（双击、两个标签页）：以第一次记下的取消勾选为准。
    - 占位的那一轮已失败或预算暂停（released 为真）：本轮接手。

    Raises:
        ValueError: 这一版已经按另一份修改单在改或改完了。
    """
    path = parent_dir / CLAIM
    with _locked(parent_dir):
        current = read_json(path) if path.is_file() else None
        if current and current["run"] == run_id:
            return list(current.get("dropped") or [])
        if current and not released(current["run"]):
            raise ValueError(
                f"这一版已经按另一份修改单（{current['run']}）在改或改完了；请在那一版上再提意见。"
            )
        write_json(path, {"run": run_id, "dropped": list(dropped),
                          "at": datetime.now().astimezone().isoformat(),
                          "replaced": current["run"] if current else None})  # fmt: skip
        return list(dropped)


@contextlib.contextmanager
def _locked(parent_dir: Path) -> Iterator[None]:
    with (parent_dir / f".{CLAIM}.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def apply(
    work: Path, parent_work: Path, plan: Mapping[str, Any], dropped: Sequence[str]
) -> list[dict[str, Any]]:
    """把确认后的修改单落到工作目录（做完记一笔，续跑直接返回上次的结果）。

    原文一律从上一版的目录取（上一版不会再变）：中途崩溃后续跑重做一遍，结果和一次做完相同。

    - 调结构：存新大纲；上一版正文按对照放到新节号（改名的换掉 ## 标题）；规划和写作检查点作废，
      旧章稿清掉（发布时按新章节重写）；写作阶段按新大纲重做分工，没改的节直接复用原文。
    - 不调结构：写作检查点保留（规划、会话、正文都复用），只把批次清零，让写作阶段走一遍改稿批次。
    - 要改的节：定点修订把上一版原文存成底稿（section-XX.base.json），重写和新写不留原文。
    - 测算口径变了：删掉取参回答，写作阶段按意见重新取参、锁数。

    Returns:
        要改的节（含依赖）。
    """
    if (work / APPLIED).is_file():
        return read_json(work / edits.EDITS)["改动"]
    logs = work / "logs"
    items = edits.selected(plan, dropped)
    records = _sources(parent_work, plan)
    if plan.get("结构"):
        _restructure(work, parent_work, plan, records)
    elif (work / WAVES).is_file():
        saved = read_json(work / WAVES)
        saved.update(waves_done=[], complete=True)
        write_json(work / WAVES, saved)
    for item in items:
        key = item["节"]
        (logs / f"section-{key}.json").unlink(missing_ok=True)
        if item["动作"] == "定点修订" and key in records:
            write_json(logs / f"section-{key}.base.json", records[key])
    if plan.get("测算"):
        (work / CALC).unlink(missing_ok=True)
    write_json(work / edits.EDITS, {"改动": items, "测算": plan.get("测算")})
    write_json(work / APPLIED, {"改动": [i["节"] for i in items], "删除": plan.get("删除") or []})
    return items


def _sources(parent_work: Path, plan: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """新节号 → 上一版对应节的存档（调结构时换成新标题）；新节没有。"""
    logs = parent_work / "logs"
    heads = (
        {key: unit[0] for key, unit in outlines.from_json(plan["结构"]).sections().items()}
        if plan.get("结构")
        else {}
    )
    records = {}
    for key, old in (plan.get("对照") or {}).items():
        if old and (logs / f"section-{old}.json").is_file():
            record = read_json(logs / f"section-{old}.json")
            if key in heads:
                record["body"] = retitle(record["body"], heads[key])
            records[key] = record
    return records


def _restructure(
    work: Path, parent_work: Path, plan: Mapping[str, Any], records: Mapping[str, Any]
) -> None:
    logs = work / "logs"
    for path in logs.glob("section-[0-9][0-9].json"):
        path.unlink()
    for key, record in records.items():
        write_json(logs / f"section-{key}.json", record)
    for folder in ("project/草稿", "project/中间件/已审"):  # 旧章名的章稿会被发布回扫当成正文
        for path in (work / folder).glob("[0-9][0-9]_*.md"):
            path.unlink()
    write_json(work / outlines.SAVED, outlines.to_json(outlines.from_json(plan["结构"])))
    (work / WAVES).unlink(missing_ok=True)  # 写作会话按章分，章号变了要重开
    board = parent_work / BOARD
    if board.is_file():
        write_json(work / BOARD, remap_board(read_json(board), plan))
    else:
        (work / BOARD).unlink(missing_ok=True)


def remap_board(board: Mapping[str, Any], plan: Mapping[str, Any]) -> dict[str, Any]:
    """把上一版的统稿规划挪到新节号上，不重新规划。

    重新规划会把要点、客户要求改派给没勾选的节，而这些节的正文原样复用、不会补写，
    摘要卡就会声称写了其实没写的内容。所以：保留的节沿用原分工；删掉的节主述的要点去掉，
    分给它的客户要求记为“不适用”（用户删的）；新节按修改单的要求和范围写。
    """
    new = outlines.from_json(plan["结构"]).sections()
    back = {old: key for key, old in plan["对照"].items() if old}
    asks = {i["节"]: i["要求"] for i in plan.get("改动") or []}
    old_plan = board["plan"]
    points = []
    for point in old_plan.get("要点") or []:
        if point.get("主述") in back:
            refs = [back[k] for k in point.get("指回") or [] if k in back]
            points.append({**point, "主述": back[point["主述"]], "指回": refs})
    sections: dict[str, Any] = {}
    units: dict[str, Any] = {}
    for key, (title, _ref, _number, scope) in new.items():
        old = plan["对照"].get(key)
        if old and old in (old_plan.get("各节") or {}):
            sections[key] = old_plan["各节"][old]
            if old in (old_plan.get("单元") or {}):
                units[key] = old_plan["单元"][old]
            continue
        expand = [x[:50] for x in (asks.get(key, ""), scope) if len(x) >= 4]  # noqa: PLR2004
        expand += [f"围绕“{title}”展开本节内容"[:50]] * (2 - len(expand))
        sections[key] = {"须展开": expand, "不写": []}
        units[key] = [{"标题": (title + "要点")[:16], "覆盖": (scope or title)[:50]}]
    required = {}
    for rid, owner in (old_plan.get("要求") or {}).items():
        if owner in back:
            required[rid] = back[owner]
        elif str(owner).startswith("不适用"):
            required[rid] = owner
        else:
            required[rid] = f"不适用：用户改稿时删去了原第 {owner} 节"
    return {
        **board,
        "plan": {**old_plan, "要点": points, "各节": sections, "单元": units, "要求": required},
        "cards": {},
        "remapped": True,
    }


def retitle(body: str, heading: str) -> str:
    """换掉正文开头的 ## 标题（改名的节）；其余一字不动。"""
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("## "):
            lines[i] = f"## {heading}"
            break
    return "\n".join(lines)
