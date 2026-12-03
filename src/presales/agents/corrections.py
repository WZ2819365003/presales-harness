"""找出资料里被后来修正掉的旧数字（只留在机制层，供逐节检查挡住）。

真实资料常见“先估算、后修正”：调研纪要初估 520 万 kWh，能源审计修订版改为 438 万。
成品只写最终采用的数字；旧数字连同对比都不该出现。写作要求里已经这样说了，
但模型有时会把旧数字写成“差异来源待核对”之类，关键词检查挡不住，所以这里先找出旧数字：

1. 逐份资料（分段）列出带估算、修订、更正等说法的数字，以及同一对象出现多个数值的情况；
2. 一次调用把各份资料的候选放在一起比对，判断哪些旧值已被后来的数值取代。

结果写进 logs/superseded.json（对象、旧值、新值、依据），不进成品；同一份资料已找过就复用。
历史案例（别的客户）的数字不参与：它们由“不引用别家数字”的规则管。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from presales.agents.context import RunContext
from presales.agents.library import _by_file, _fingerprint, _parts, _render
from presales.domain import messages
from presales.domain import run_events as ag
from presales.intake.models import Block
from presales.storage.files import read_json, write_json

SUPERSEDED = "logs/superseded.json"
VERSION = 1
SESSION_PREFIX = "fix"
_ATTEMPTS = 2
_JSON = re.compile(r"\{.*\}", re.S)
_SKIP_ROLES = frozenset({"历史案例"})

_CANDIDATES = (
    "只输出一个 JSON 对象："
    '{"数字": [{"对象": "…", "数值": "…", "说法": "…", "块号": "…"}]}\n'
    "列出上面这段资料里可能被前后修正的数字：\n"
    "- 带“初估、估算、预计、原计划、初版、修订、更正、调整为、以……为准、最终”等说法的数字；\n"
    "- 同一个对象（同一设备、同一指标、同一费用）出现了两个不同数值的情况，两个都列。\n"
    "“对象”写清是什么（如“空压站年用电量”），“数值”连单位照抄（如“520万kWh”），"
    "“说法”照抄原文里的定性词（初估、修订版等，没有就写“无”）。没有就给空列表。"
)
_COMPARE = (
    "下面是从同一个客户的各份资料里找出的、可能被前后修正的数字。"
    "判断哪些旧数值已经被后来更权威的数值取代（例如初估被审计修订、初版被修订版更正）。\n"
    "只输出一个 JSON 对象："
    '{"修正": [{"对象": "…", "旧值": "…", "新值": "…", "依据": "…"}]}\n'
    "- 只列同一对象、确有先后取代关系的；口径不同的两个数（如单台与总量、两个不同年份）不算；\n"
    "- “旧值”“新值”连单位照抄；“依据”一句话说明为什么新值取代旧值（如“能源审计修订版”）；\n"
    "- 拿不准就不列。没有就给空列表。"
)


class CorrectionsError(RuntimeError):
    """找旧数字时模型连续给不出合格的 JSON。"""


def find(
    ctx: RunContext, blocks: Sequence[Block], roles: Mapping[str, str]
) -> list[dict[str, str]]:
    """找出被修正掉的旧数字，写进 logs/superseded.json 并返回。"""
    path = ctx.work / SUPERSEDED
    own = [b for b in blocks if roles.get(b.file) not in _SKIP_ROLES]
    fingerprint = _fingerprint(own, roles)
    saved = read_json(path) if path.is_file() else {}
    if saved.get("fingerprint") == fingerprint and saved.get("version") == VERSION:
        rows = list(saved.get("rows") or [])
        _announce(ctx, rows, calls=0, reused=True)
        return rows
    ctx.event("资料整理", "找出资料里被后来修正的旧数字", ag=ag.step_started("corrections"))
    calls = 0
    candidates: list[dict[str, str]] = []
    for name, group in _by_file(own).items():
        for part in _parts(group):
            calls += 1
            material = f"资料名称：{name}\n资料角色：{roles.get(name, '其他')}\n\n{_render(part)}"
            found = _ask(ctx, calls, "候选", f"{material}\n\n{_CANDIDATES}", "数字")
            candidates += [{**row, "资料": name} for row in found]
    rows: list[dict[str, str]] = []
    if len(candidates) >= 2:  # noqa: PLR2004 - 至少两个数才谈得上修正
        calls += 1
        listing = json.dumps(candidates, ensure_ascii=False, indent=1)
        rows = [r for r in _ask(ctx, calls, "比对", f"{listing}\n\n{_COMPARE}", "修正")
                if r.get("旧值") and r.get("新值") and r["旧值"] != r["新值"]]  # fmt: skip
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, {"fingerprint": fingerprint, "version": VERSION, "rows": rows})
    _announce(ctx, rows, calls=calls, reused=False)
    return rows


def _ask(ctx: RunContext, n: int, what: str, prompt: str, key: str) -> list[dict[str, str]]:
    for attempt in range(1, _ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(f"{SESSION_PREFIX}{n}", f"旧数字-{what}-{n}-{attempt}",
                                    {messages.HEAD: prompt}, agent="librarian")  # fmt: skip
        rows = parse(reply, key)
        if rows is not None:
            return rows
        prompt = f'上一次的输出不是合格的 JSON。重新只输出 JSON，顶层字段是 "{key}"（列表）。'
    raise CorrectionsError(f"找旧数字（{what}）连续 {_ATTEMPTS} 次没有给出合格的 JSON。")


def parse(reply: str, key: str) -> list[dict[str, str]] | None:
    """取出 JSON 里的列表，每项的值都转成文字；不是合格 JSON 返回 None。"""
    found = _JSON.search(reply)
    if not found:
        return None
    try:
        value: Any = json.loads(found.group(0), strict=False)
    except ValueError:
        return None
    rows = value.get(key) if isinstance(value, dict) else None
    if not isinstance(rows, list):
        return None
    return [{str(k): str(v).strip() for k, v in r.items()} for r in rows if isinstance(r, dict)]


def _announce(
    ctx: RunContext, rows: Sequence[Mapping[str, str]], *, calls: int, reused: bool
) -> None:
    how = "复用已找出的结果" if reused else f"整理 {calls} 次"
    ctx.event(
        "资料整理",
        f"资料里被后来修正的旧数字 {len(rows)} 处（{how}）",
        ag=ag.step_finished("corrections", superseded=len(rows), calls=calls, reused=reused),
    )
