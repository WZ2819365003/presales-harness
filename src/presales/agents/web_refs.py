"""大纲定下之后的补充检索：按测算缺口和客户点名要的资料，联网查公开参考数据。

查到的每一条都带来源链接、原文和适用条件，作为“公开参考”交给取参和写作；它不是本客户数据，
取参时客户规模量仍只认客户资料（公开单价可以乘客户规模量），写作时要写成行业参考。
查不到、来源对不上的就不用，缺口照样留着，不为凑测算去编。

只问豆包自带的联网搜索（与整理阶段补资源清单同一接口），三个方向并行各问一次；
结果存 logs/web-refs.json，续跑直接复用。回放和没配豆包时整步跳过。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from presales.domain.plan import load_json
from presales.intake.param_search import cited_links, host
from presales.scenario.outline import Outline
from presales.storage.files import read_json, write_json

WebAsk = Callable[[str], Mapping[str, Any]]
SAVED = "logs/web-refs.json"
_BRIEF_CHARS = 2000
_MAX_ROWS = 8
_CELL = 160

_ROW = """只输出一个 JSON 对象：
{"参考": [{"指标": "查到的是什么", "数值": "数字或区间", "单位": "…",
           "适用条件": "这个数在什么场景、什么口径下成立", "来源": "实际引用的网页链接",
           "原文": "来源里含这个数的一句话"}]%s}
- 只收公开资料里真实写着的数，写明适用条件（地区、行业、设备类型、统计口径）；
- 查不到可靠数据的就不列，不要估、不要编；
- 每个方向最多 %d 条。"""

_TOPICS = {
    "收益": (
        "这类项目通常能测算哪些收益，每项收益的测算方法和行业参考数据。优先找能乘以本项目"
        "规模量（设备台数、产量、工时等）的单位指标：单台设备年故障或停机小时、每小时停机损失、"
        "单台年维修费用，以及故障、停机、维修费用的下降比例。"
        "另外列出这类项目常见、但上面测算项没有覆盖的收益项。",
        ', "建议测算项": [{"项": "收益项名称", "测算方法": "…", "依据": "…"}]',
    ),
    "投资": (
        "同类项目的建设投资和年运维费用参考：优先找按单台设备或单个监测点的价格"
        "（传感器、采集网关、软件许可或订阅、安装调试），以及软件、硬件、实施、运维各部分的构成"
        "和年运维费占投资的比例；国内价格优先。",
        "",
    ),
    "资料": (
        "客户点名要补充的行业数据、政策文件、技术标准和技术资料"
        "（只查客户提到的内容；客户没提就查本项目最常引用的国家或行业标准名称）。",
        "",
    ),
}


def _prompt(topic: str, brief: str, gaps: str, asks: Sequence[str]) -> str:
    task, extra = _TOPICS[topic]
    wanted = "\n".join(f"- {a}" for a in asks[:10]) or "（无）"
    return (
        f"项目背景：\n{brief[:_BRIEF_CHARS]}\n\n测算规划与缺口：\n{gaps or '（无）'}\n\n"
        f"客户提出的具体要求：\n{wanted}\n\n"
        f"请联网检索：{task}\n\n" + _ROW % (extra, _MAX_ROWS)
    )


def gaps(outline: Outline) -> str:
    """大纲测算项规划里要数据的部分：启用和缺参数的项，连同理由。"""
    return "\n".join(
        f"- {r['项']}（{r.get('类') or '建议项'}，{r['判断']}）：{r.get('理由') or ''}"
        for r in outline.calc
        if r["判断"] in ("启用", "缺参数")
    )


def _clean(text: Any) -> str:
    return re.sub(r"[\r\n|]+", " ", str(text or "")).strip()[:_CELL]


def _rows(answer: Mapping[str, Any], topic: str) -> tuple[list[dict[str, str]], list[dict]]:
    """回答里来源能对上实际引用链接的参考行；对不上的不用（防编造的链接）。"""
    raw = str(answer.get("text") or "")
    try:
        value = load_json(raw)
    except ValueError:
        value = _salvage(raw)  # 整段 JSON 坏了一处（如没转义的引号）：逐条救回其余的行
    value = value if isinstance(value, dict) else {}
    cited = list(answer.get("urls") or [])
    rows = []
    for row in value.get("参考") or []:
        if not isinstance(row, Mapping):
            continue
        links = cited_links([row.get("来源")], cited)
        cells = {k: _clean(row.get(k)) for k in ("指标", "数值", "单位", "适用条件", "原文")}
        if not links or not cells["指标"] or not re.search(r"\d", cells["数值"]):
            continue
        rows.append({**cells, "来源": links[0], "方向": topic})
    ideas = [
        {k: _clean(i.get(k)) for k in ("项", "测算方法", "依据")}
        for i in value.get("建议测算项") or []
        if isinstance(i, Mapping) and _clean(i.get("项"))
    ]
    return rows[:_MAX_ROWS], ideas


_OBJECT = re.compile(r'\{\s*"(?:指标|项)"\s*:.*?\}(?=\s*[,\]])', re.S)


def _salvage(raw: str) -> dict[str, list[dict[str, Any]]]:
    """逐个对象解析，坏掉的那条丢掉。"""
    out: dict[str, list[dict[str, Any]]] = {"参考": [], "建议测算项": []}
    for match in _OBJECT.finditer(raw):
        try:
            row = json.loads(match.group(0), strict=False)
        except ValueError:
            continue
        if isinstance(row, dict):
            out["参考" if "指标" in row else "建议测算项"].append(row)
    return out


def text(saved: Mapping[str, Any]) -> str:
    """给取参和写作看的参考清单：每条一行，来源和适用条件写在同一行里（摘录时整行带上）。"""
    lines = [
        f"P{n} {r['指标']}：{r['数值']}{r['单位']}（公开参考，来源：{host(r['来源'])}；"
        f"适用条件：{r['适用条件'] or '未说明'}）"
        for n, r in enumerate(saved.get("参考") or [], 1)
    ]
    return "\n".join(lines)


def ideas_text(saved: Mapping[str, Any]) -> str:
    """检索建议补充的测算项（每项一行）。"""
    return "\n".join(
        f"- {i['项']}：{i['测算方法']}（{i['依据']}）".replace("：（", "（")
        for i in saved.get("建议测算项") or []
    )


def search(
    ctx: Any, outline: Outline, brief: str, asks: Sequence[str], ask: WebAsk | None
) -> dict[str, Any] | None:
    """有测算章或客户点名要资料时联网补参考；没有搜索接口返回 None。失败只记一笔，不拦写作。"""
    path = ctx.work / SAVED
    if path.is_file():
        return read_json(path)
    if ask is None:
        return None
    topics = [t for t in _TOPICS if outline.calc or t == "资料"]
    gap = gaps(outline)

    def one(topic: str) -> tuple[str, Mapping[str, Any] | str]:
        try:
            return topic, ask(_prompt(topic, brief, gap, asks))
        except Exception as error:  # noqa: BLE001 - 检索失败不拦写作
            return topic, f"{type(error).__name__}: {str(error)[:200]}"

    with ThreadPoolExecutor(len(topics)) as pool:
        answers = dict(pool.map(one, topics))
    rows: list[dict[str, str]] = []
    ideas: list[dict[str, str]] = []
    for topic, answer in answers.items():
        if isinstance(answer, Mapping):
            found, more = _rows(answer, topic)
            rows += found
            ideas += more
    saved = {
        "参考": rows,
        "建议测算项": ideas,
        "检索": {
            t: a if isinstance(a, str) else {k: a.get(k) for k in ("urls", "searches", "usage")}
            for t, a in answers.items()
        },
        "回答": {t: a.get("text") for t, a in answers.items() if isinstance(a, Mapping)},
    }
    write_json(path, saved)
    failed = [t for t, a in answers.items() if isinstance(a, str)]
    ctx.event(
        "联网补充",
        f"按测算缺口和客户要求检索 {len(topics)} 个方向，采用 {len(rows)} 条有来源的公开参考"
        + (f"，建议补充测算项 {len(ideas)} 个" if ideas else "")
        + (f"；{'、'.join(failed)} 方向检索失败" if failed else ""),
    )
    return saved
