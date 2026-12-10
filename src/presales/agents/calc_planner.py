"""测算取参代理：大纲定了测算哪些项之后，从本客户资料里逐个取参数，每个都写出处。

与大纲、规划共用一个会话（PLAN_SESSION），它已经读过客户资料。回答存在 logs/calc-plan.json，
续跑直接复用；对大纲提了意见时由流程删掉它，按新大纲重取。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from presales.agents import web_refs
from presales.agents.context import RunContext
from presales.agents.planner import PLAN_SESSION
from presales.domain import calc_rules, messages
from presales.domain.plan import load_json
from presales.scenario import calc_catalog
from presales.scenario.outline import Outline
from presales.storage.files import read_json, write_json

SAVED = "logs/calc-plan.json"


def calc_notes(job: Mapping[str, Any]) -> list[str]:
    """这一版有效的历次测算意见（从早到晚）：改稿轮从上一版继承，本轮有新意见时追加在最后。"""
    return list((job.get("edit") or {}).get("calc_notes") or [])


def cited(record: Mapping[str, Any], note: str) -> list[str]:
    """测算记录里引用了这条意见原话的参数标签（核对用户改的数真的落到了参数上）。"""
    text = calc_rules.plain(note)
    return [
        str(p.get("标签") or p.get("参数ID"))
        for p in record.get("参数") or []
        if any(q and calc_rules.plain(q) in text
               for q in calc_rules.quote_texts(str(p.get("出处") or "")))
    ]  # fmt: skip


def with_notes(source: str, job: Mapping[str, Any]) -> str:
    """取参出处的原文：客户资料，加上历次测算意见（意见里给的数字可以作出处）。

    改稿只调结构、沿用上一版取参时，上一版引用的意见原话仍要在这里，否则锁好的数会退成待补。
    """
    notes = calc_notes(job)
    return source + "".join(f"\n\n{NOTE_TITLE}\n{_clauses(text)}" for text in notes)


def _clauses(note: str) -> str:
    """意见按分句各占一行：出处只摘含这个数的那一句，不把同一条意见里改别处的话带进参数表。"""
    parts = re.split(r"(?<=[；;。\n])", note)
    return "\n".join(p.strip() for p in parts if p.strip())


NOTE_TITLE = "用户修改意见："
"""改稿轮用户对测算口径的意见：拼进取参的出处原文，意见里给的数字可以直接引用。"""
MAX_ATTEMPTS = 2

_TASK = """测算章已定，下面是要测算的项。请从本客户资料里给每个参数取值，并写出处。

{detail}
{added}
取值规则：
- 来源层 L3（客户规模：电量、容量、面积、投资额等）：要有本客户资料的依据。
  资料直接写了这个数：“出处”逐字摘录含这个数的一句话。
  要汇总、换单位或计算才得到（如两站容量相加、800 kW × 年利用 1100 h）：
  “原文”列出用到的每句原文（逐字摘录），“推导”写只含数字和 + - × ÷ 的算式，算出来等于取值。
  资料里没有依据就给 null，不要估。
- 来源层 L1、L2（价格、系数、年限等）：资料里有就用资料的并摘原文；没有可以按行业常见口径
  取一个保守值，“出处”写“假设：……依据”。
- 单位按参数后面括号里的单位换算好再填，例如资料写 60 万 kWh、参数单位是 kWh/年，就填 600000。
- 新增项要写成公式：{{"名称", "类": "收益、成本或投资", "expr": "参数ID 之间的四则运算",
  "参数": [{{"参数ID": "英文小写下划线", "标签", "单位", "来源层", "取值", "出处"}}]}}。
  公式里除了单位换算常数（如 12、365、1000、10000），不能直接写数字。
  结果单位按性质：收益、成本是年度金额（元/年）；投资是一次性总额（元），
  另给 "折旧年限参数": 某个单位为“年”的参数ID。
- 同一个客户规模量（如年可迁移电量、系统总投资）在收益或成本里只能用一次，
  已由上面的项计入的，新增项不要再用，否则会被判为重复计算、不计入。
- 测算期（年）、折现率（%）：资料写明了就填并摘原文；没写就不填这两项，按默认口径算。
- 收益爬坡：投运后逐年达到稳定收益的比例，例如 [0.5, 0.85, 1]，最后一年是 1，写一句依据。

只输出 JSON：
{{"参数": {{"参数ID": {{"取值": 数字或 null, "出处": "…",
            "原文": ["推导时才写"], "推导": "推导时才写"}}}},
 "新增项": [],
 "收益爬坡": [0.5, 0.85, 1], "爬坡依据": "…",
 "测算期": {{"取值": 年数, "出处": "…"}}, "折现率": {{"取值": 百分数, "出处": "…"}}}}"""


def _added_text(outline: Outline) -> str:
    ideas = outline.added()
    if not ideas:
        return ""
    lines = ["大纲里提出的新增项（请写成公式，放进“新增项”，“名称”照抄下面的写法）："]
    lines += [f"- {r['项']}（{r['类']}）：{r['理由']}" for r in ideas]
    return "\n".join(lines) + "\n"


_REFERENCE = """
联网检索到的公开参考（行业公开资料，不是本客户数据）：
{rows}

用公开参考的规则：
- 单价、损失率、故障降幅、费用比例、单台费用这类 L1、L2 参数，可以取上面的数，
  “出处”逐字摘录对应的整行（含来源和适用条件）；适用条件和本项目差得远的不要用。
- 客户规模（L3：台数、产量、工时，以及客户自己的投资总额、费用总额）仍只能取自本客户资料，
  不能把公开参考的数当成客户的数。客户的总额资料里没有时，可以推导：
  “原文”同时摘本客户资料里的规模句和公开参考的单价行，“推导”写 客户规模 × 公开单价。
- 每个参数单独判断：有依据就填，不因为同一项的别的参数缺而留空。公开参考给的是区间时
  取保守的一端，并在出处里保留整行。
- 新增项的公式尽量写成“客户规模量 × 单位指标”（如 机床台数 × 单台年停机小时 × 每小时损失
  × 降幅），单位指标作 L2 参数取公开参考，台数等作 L3 取客户资料；不要把客户没给的总额
  设成一个 L3 参数。
- 三类依据分开写：客户资料（摘原文）、公开参考（摘整行）、工程假设（汇率、折旧年限、
  每台设备测点数、一个网关带几个测点这类方案设计取值，L1、L2，“出处”写“假设：……依据”）。
  工程假设照常可以用；客户的经营数据（停机损失、维修费用、库存金额等）不能假设。
- 比例类参数单位写“1”，填小数（降低 30% 填 0.3）。
- 公开参考也找不到依据、又不是工程假设的，照样给 null，缺口留着，不要为了算出结果去估。
- 取值给 null 的参数（客户经营数据、投资金额等），能合理设定范围的，另给情景值：
  "情景": {{"低": 数, "中": 数, "高": 数, "依据": "依据哪条公开参考或哪条工程经验，适用条件"}}。
  情景值只用于情景测算和盈亏平衡，不进正式测算；范围宁宽勿窄，没有合理依据的不给。
  电价、气价、人工单价这类市场价格，客户没给时一定给情景值（按项目所在地区的公开价格
  或常见范围）；缺的参数有一个没有情景值，整套情景测算就做不出来。
  投资尽量写成“数量 × 单价”的分项公式（数量取客户资料或工程假设，单价取公开参考），
  数量和单价按同一计量对象（单价按“元/套”而一套含几台时，数量写套数，不写台数），
  分项算不出时再给总额的情景值。
{gaps}"""


def _reference_text(outline: Outline, refs: Mapping[str, Any] | None) -> str:
    """有公开参考时：参考清单、用法，以及大纲判了缺参数的项和检索建议的测算项（有依据才写）。"""
    rows = web_refs.text(refs or {})
    if not rows:
        return ""
    lacking = [r for r in outline.calc if r["判断"] == "缺参数"]
    extra = [f"- {r['项']}（{r.get('类') or '建议项'}）：{r['理由']}" for r in lacking]
    ideas = web_refs.ideas_text(refs or {})
    gaps = ""
    if extra or ideas:
        gaps = (
            "\n下面这些项大纲因缺数据没有启用，或是检索建议补充的测算项：确属本项目、"
            "且本客户资料加公开参考足以支撑的，写成公式放进“新增项”（“名称”照抄）；"
            "支撑不了的不写。\n" + "\n".join([*extra, *ideas.splitlines()])
        )
    return _REFERENCE.format(rows=rows, gaps=gaps)


def plan(
    ctx: RunContext, outline: Outline, refs: Mapping[str, Any] | None = None
) -> dict[str, Any] | None:
    """取测算参数。没有启用的测算项（没有测算章、或回放沿用老模板）返回 None。

    refs 是大纲后联网检索到的公开参考（见 web_refs）：可作单价、系数，并让大纲判了缺参数的项
    有机会写成公式。
    """
    reference = _reference_text(outline, refs)
    if not outline.calc or (not outline.enabled() and not outline.added() and not reference):
        return None
    saved = ctx.work / SAVED
    if saved.is_file():
        return read_json(saved)
    catalogs = calc_catalog.load()
    detail = calc_catalog.detail(catalogs, outline.enabled())
    head = _TASK.format(detail=detail, added=_added_text(outline)) + reference
    notes = calc_notes(ctx.job)
    if notes:  # 改稿轮：按用户历次测算意见重新取参，意见优先于原资料，新意见覆盖旧意见
        head += (
            "\n\n用户看过前几版后对测算口径提过修改意见（从早到晚，后面的覆盖前面的；"
            "与原资料冲突时按意见）。意见里给的数字可以直接取用，"
            "“出处”逐字摘录意见里含这个数的一句话：\n"
            + "\n".join(f"{n}. {text}" for n, text in enumerate(notes, 1))
        )
    slots = {messages.HEAD: head}
    answer: dict[str, Any] = {}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"测算取参-{attempt}", slots, agent="planner")
        try:
            value = load_json(reply)
        except ValueError:
            value = None
        if isinstance(value, dict) and isinstance(value.get("参数"), dict):
            answer = value
            break
        ctx.event("测算", f"第 {attempt} 次取参回复不是要求的 JSON")
        slots = {messages.HEAD: "上一次回复不是要求的 JSON，请只输出 JSON。"}
    taken = sum(
        isinstance(v, dict) and v.get("取值") is not None
        for v in (answer.get("参数") or {}).values()
    )
    if not answer:  # 两次都不是 JSON：不存盘，续跑时重新取，别把空结果永久复用
        ctx.event("测算", "取参没有拿到合格回答，本轮按全部待补处理；续跑会重新取参")
        return answer
    ctx.event(
        "测算", f"取参完成：{taken} 个参数有取值，新增项 {len(answer.get('新增项') or [])} 个"
    )
    write_json(saved, answer)
    return answer
