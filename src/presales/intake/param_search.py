"""资料里没有资源清单时：联网检索公开数据列出建议的资源行，检索不到就按同类项目估算。

只在用户资料里一行资源都没有时才检索；用户资料优先，两者冲突暂不处理（2026-12-06 用户定）。
建议行仍是“待确认”，用户在确认页认可或改填后才用；“联网检索 / 估算”、依据和链接只留在
确认页和机制层（ResourceRow 的 origin、note、references 与 logs/param-search.json）。

测算参数不在整理时取：大纲定了测算哪些项之后，由测算取参代理按项从资料里取（见
presales.agents.calc_planner）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from presales.intake.models import SECTIONS, Draft, ResourceRow

WebAsk = Callable[[str], Mapping[str, Any]]
"""问一次联网搜索：返回 text（回答正文）、urls（引用链接）等。"""

_BANNED = ("估算", "联网", "检索", "待确认", "假设", "暂按", "推测")
_JSON = re.compile(r"\{.*\}", re.S)
_RESOURCE_COLUMNS = ("名称", "规模口径", "确认依据")
_RESOURCE_ROWS = (3, 8)
_CELL_MAX = 120


def wanted(draft: Draft) -> bool:
    """资料里没有列资源清单才联网。用户资料里有就不检索（用户资料优先，冲突暂不处理）。"""
    return not draft.resources


def prompt(draft: Draft) -> str:
    """问资源清单。项目背景只给交底里的现状、目标、边界。"""
    background = "\n".join(
        f"- {section}：{item.text}"
        for section in SECTIONS[:3]
        for item in draft.sections.get(section, [])[:8]
    )
    low, high = _RESOURCE_ROWS
    banned = "、".join(_BANNED)
    return (
        f"项目：{draft.name}\n客户：{draft.customer}\n项目背景：\n{background or '（无）'}\n\n"
        "客户资料里没有列本项目涉及的资源（站点、机房、设备、系统、能源设施等）。"
        "请联网查找这个项目或所在地区同类设施的公开信息，列出方案要覆盖的主要资源，"
        f"{low} 至 {high} 项；查不到时按同类项目的常见构成估算。\n\n"
        '只输出一个 JSON 对象：{"资源": [{"名称": "…", "规模口径": "…", "确认依据": "…", '
        '"依据": "…", "来源": ["https://…"]}]}\n'
        "- 资源的名称、规模口径、确认依据写进方案表格，用正式表述，每格不超过 60 字，"
        f"不用竖线和换行，不出现{banned}等字样；规模口径写数量或容量怎么算，"
        "确认依据写以后向客户核实的方式（如“以客户提供的机房平面图为准”）；\n"
        "- 依据：一两句说明参照了什么、怎么推的，给内部核对用；"
        "来源：实际引用的网页链接，没有就给空列表。"
    )


def apply(draft: Draft, answer: Mapping[str, Any]) -> tuple[Draft, list[dict[str, Any]]]:
    """把联网回答里的资源清单落到草稿（仍“待确认”）。

    Returns:
        新草稿，以及处理记录（写进机制层日志）。
    """
    value = _answer_json(answer)
    found, notes = _resources(value.get("资源"), list(answer.get("urls") or []))
    log = [{"名称": "资源清单", "采用": bool(found), "原因": notes}]
    return (draft.model_copy(update={"resources": found}) if found else draft), log


def _answer_json(answer: Mapping[str, Any]) -> dict[str, Any]:
    found = _JSON.search(str(answer.get("text") or ""))
    if not found:
        return {}
    try:
        value = json.loads(found.group(0), strict=False)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _resources(rows: Any, cited: Sequence[str]) -> tuple[list[ResourceRow], str]:
    """联网给的资源行：三格都是正式表述才采用（仍“待确认”）；不足 3 行整份不用。"""
    found: list[ResourceRow] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        cells = [str(row.get(k) or "").strip() for k in _RESOURCE_COLUMNS]
        if not all(cells) or any(
            len(c) > _CELL_MAX or re.search(r"[|\r\n]", c) or any(w in c for w in _BANNED)
            for c in cells
        ):
            continue
        links = cited_links(row.get("来源") or [], cited)
        origin = "联网检索" if links else "估算"
        basis = str(row.get("依据") or "").strip().rstrip("。.；;")
        lead = (
            "资料里没有资源清单，按公开资料列出" if links else "资料里没有资源清单，按同类项目估算"
        )
        found.append(
            ResourceRow(
                cells=cells,
                status="待确认",
                origin=origin,
                note=f"{lead}：{basis}。请核对后认可或改填。" if basis else f"{lead}。请核对。",
                references=[{"title": urlsplit(u).hostname or u, "url": u} for u in links[:5]],
            )
        )
        if len(found) == _RESOURCE_ROWS[1]:
            break
    if len(found) < _RESOURCE_ROWS[0]:
        return [], f"合格的只有 {len(found)} 行，少于 {_RESOURCE_ROWS[0]} 行，不采用"
    return found, f"采用 {len(found)} 行"


def host(url: str) -> str:
    """网址的站点名（去掉 www.）。"""
    name = (urlsplit(url).hostname or "").lower()
    return name.removeprefix("www.")


def cited_links(listed: Any, cited: Sequence[str]) -> list[str]:
    """模型列的来源常被截成网站首页：按网站对上搜索实际引用的网页，返回那些完整链接。"""
    hosts = {host(str(u)) for u in listed if isinstance(listed, list)} - {""}
    return [u for u in cited if host(u) in hosts]


def fill(draft: Draft, ask: WebAsk) -> tuple[Draft, dict[str, Any] | None]:
    """缺资源清单就联网问一次；不缺返回原草稿和 None。"""
    if not wanted(draft):
        return draft, None
    answer = ask(prompt(draft))
    filled, rows = apply(draft, answer)
    return filled, {"缺资源清单": True, "回答": answer, "处理": rows}
