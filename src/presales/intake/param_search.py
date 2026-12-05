"""资料里没有的测算参数：联网检索公开数据给出建议值，检索不到就按行业经验估算。

售前方案是“敲门砖”：先把逻辑显式写出来，再和客户多轮纠偏。所以参数缺了不卡住，
而是给出一个有出处（或注明是估算）的建议值，用户在确认页认可或改填后才用：

- 一次调用把缺的参数一起问（豆包自带的联网搜索），回答里的链接逐条对上引用；
- 每个参数给三样：数值（基本单位）、写进方案的一句正式表述、取值依据；
- 正式表述进交底和成品；“联网检索 / 估算”、依据和链接只留在确认页和机制层（Param 的 origin、
  note、references 与 logs/param-search.json）。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from presales.domain.scenario import FINANCIAL_FIELDS, FINANCIAL_UNITS, MODEL_DEFAULTS
from presales.intake.models import SECTIONS, Draft, Param

WebAsk = Callable[[str], Mapping[str, Any]]
"""问一次联网搜索：返回 text（回答正文）、urls（引用链接）等。"""

MEANINGS = {
    "年迁移电量": "方案每年产生收益的电量。移峰类项目是每年可从高价时段转到低价时段的电量；"
    "节能类项目是年节电量",
    "综合价差": "每 kWh 收益电量对应的电费差。移峰类项目是峰谷有效价差；节能类项目是平均购电单价",
    "系统建设投资": "方案的一次性建设投资（设备、软件、施工、调试合计）",
    "固定年运营费": "系统投运后每年固定的运维、平台、人工等支出",
    "系统折旧年限": "系统按多少年折旧",
}
_BANNED = ("估算", "联网", "检索", "待确认", "假设", "暂按", "推测")
_JSON = re.compile(r"\{.*\}", re.S)


def missing(draft: Draft) -> list[str]:
    """资料里没找到数值的测算参数（数值为空）。"""
    return [
        name
        for name, p in draft.financial.items()
        if p.value is None and name not in MODEL_DEFAULTS
    ]


def prompt(draft: Draft, names: Sequence[str]) -> str:
    """一次问清所有缺的参数。项目背景只给交底里的现状、目标、边界和已有参数。"""
    background = "\n".join(
        f"- {section}：{item.text}"
        for section in SECTIONS[:3]
        for item in draft.sections.get(section, [])[:8]
    )
    known = "\n".join(
        f"- {k}：{p.quote or format(p.value, 'g') + ' ' + FINANCIAL_UNITS[k]}"
        for k, p in draft.financial.items()
        if p.value is not None
    )
    wanted = "\n".join(
        f"- {n}（{FINANCIAL_UNITS[n]}，取值范围 "
        f"{FINANCIAL_FIELDS[n][0]:g}–{FINANCIAL_FIELDS[n][1]:g}）：{MEANINGS[n]}"
        for n in names
    )
    return (
        f"项目：{draft.name}\n客户：{draft.customer}\n项目背景：\n{background or '（无）'}\n"
        f"已有参数：\n{known or '（无）'}\n\n"
        f"客户资料里缺下面这些测算参数，请联网查找公开数据（地区电价、同类项目投资和运维水平等），"
        f"给出适合这个项目的取值；查不到可靠数据时按行业经验估算并说明理由：\n{wanted}\n\n"
        "只输出一个 JSON 对象："
        '{"参数": [{"名称": "…", "数值": 0, "方案写法": "…", "依据": "…", "来源": ["https://…"]}]}\n'
        "- 数值用括号里的基本单位（元、kWh、元/kWh、年），不要用万元、万 kWh；\n"
        "- 方案写法：写进方案的一句正式表述，说明取值口径和参照对象，例如"
        "“参照上海市 2025 年代理购电工商业分时电价，综合价差按 0.50 元/kWh 测算”；"
        "可以用万元、万 kWh 等常用写法但必须与数值一致；"
        f"不出现{'、'.join(_BANNED)}等字样；\n"
        "- 依据：一两句说明为什么取这个值（引用了哪份公开资料、怎么换算），给内部核对用；\n"
        "- 来源：实际引用的网页链接，没有就给空列表。"
    )


def apply(
    draft: Draft, answer: Mapping[str, Any], names: Sequence[str]
) -> tuple[Draft, list[dict[str, Any]]]:
    """把联网回答落到草稿：合格的参数填上建议值（仍“待确认”），不合格的原样留空。

    Returns:
        新草稿，以及每个参数的处理记录（写进机制层日志）。
    """
    found = _JSON.search(str(answer.get("text") or ""))
    rows: list[Any] = []
    if found:
        try:
            value = json.loads(found.group(0), strict=False)
            rows = value.get("参数") or [] if isinstance(value, dict) else []
        except ValueError:
            rows = []
    cited = list(answer.get("urls") or [])
    financial = dict(draft.financial)
    log = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("名称") or "").strip()
        if name not in names:
            continue
        param, reason = _suggestion(name, row, cited)
        log.append({"名称": name, "采用": param is not None, "原因": reason, "回答": row})
        if param is not None:
            financial[name] = param
    return draft.model_copy(update={"financial": financial}), log


def _suggestion(
    name: str, row: Mapping[str, Any], cited: Sequence[str]
) -> tuple[Param | None, str]:
    try:
        value = float(row.get("数值"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, "数值不是数字"
    low, high = FINANCIAL_FIELDS[name]
    if not low <= value <= high:
        return None, f"数值 {value:g} 超出范围 {low:g}–{high:g}"
    quote = str(row.get("方案写法") or "").strip()
    if not quote or any(word in quote for word in _BANNED):
        return None, "方案写法为空或不是正式表述"
    basis = str(row.get("依据") or "").strip().rstrip("。.；;")
    links = _cited_links(row.get("来源") or [], cited)
    if links:
        origin, note = "联网检索", f"资料里没有，按公开资料取值：{basis}"
    else:
        origin = "估算"
        note = f"资料里没有，也没有检索到可直接引用的公开数据，按行业经验估算：{basis}"
    references = [{"title": urlsplit(u).hostname or u, "url": u} for u in links[:5]]
    param = Param(value=value, quote=quote, status="待确认", note=note + "。请核对后认可或改填。",
                  origin=origin, references=references)  # fmt: skip
    return param, origin


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.")


def _cited_links(listed: Any, cited: Sequence[str]) -> list[str]:
    """模型列的来源常被截成网站首页：按网站对上搜索实际引用的网页，返回那些完整链接。"""
    hosts = {_host(str(u)) for u in listed if isinstance(listed, list)} - {""}
    return [u for u in cited if _host(u) in hosts]


def fill(draft: Draft, ask: WebAsk) -> tuple[Draft, dict[str, Any] | None]:
    """缺参数就联网问一次；不缺返回原草稿和 None。"""
    names = missing(draft)
    if not names:
        return draft, None
    answer = ask(prompt(draft, names))
    filled, rows = apply(draft, answer, names)
    log = {"缺的参数": names, "回答": answer, "处理": rows}
    return filled, log
