"""全文规划（状态板）：规划提示词、规划结果的规整与校验、分工文本、摘要卡。

规划代理只做一次模型调用；它的输出由这里的代码规整、校验，再分发给各小节。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from presales.config import LengthConfig
from presales.domain import length as length_rules

PLANNER_SYSTEM = (
    "你是售前决策方案的统稿规划人。只从客户交底中提炼要点，不新增事实、数字、日期或标准。"
    "为每个要点指定唯一一个负责完整展开的小节，其余小节最多一句指回，避免全文重复。"
    "同时为每个小节列出它必须展开到可执行程度的内容，让评审人不必二次整理。只输出 JSON。"
)
NUMBER = re.compile(r"\d+(?:\.\d+)?\s*(?:%|万\s*kWh|kWh|元/kWh|万元|元|年|个|档)")
ALIASES = {
    "title": "标题",
    "name": "标题",
    "heading": "标题",
    "单元标题": "标题",
    "cover": "覆盖",
    "coverage": "覆盖",
    "scope": "覆盖",
    "覆盖范围": "覆盖",
    "内容范围": "覆盖",
    "content": "内容",
    "text": "内容",
    "owner": "主述",
    "main": "主述",
    "refer": "指回",
    "refs": "指回",
    "points": "要点",
    "sections": "各节",
    "units": "单元",
    "expand": "须展开",
    "exclude": "不写",
    "requirements": "要求",
}
NOT_APPLICABLE = "不适用"
REASON_MIN_CHARS = 4
POINTS_RANGE = (8, 16)
POINTS_HARD_MAX = 20  # 提示词要 8 至 16 个；略超不退回，免得模型为凑数删掉某节的要点
EXPAND_RANGE = (2, 4)
TITLE_CHARS = (2, 16)
POINT_CHARS = (4, 60)
COVER_MAX_CHARS = 50
EXPAND_CHARS = (4, 50)
CARD_LEAD_CHARS = 160
CARD_NUMBERS = 12

Plan = dict[str, Any]
"""规划结果：{"要点": [...], "各节": {...}, "单元": {...}}。"""


@dataclass(frozen=True)
class UnitBudget:
    """校验单元分配所需的篇幅信息。"""

    target: int
    sizes: Mapping[str, int]
    rules: LengthConfig
    min_inline_figures: int = 0


DEPTH = {
    "简版": "本档给决策者看：方法点到名称和判断依据即可，每节一两句讲清怎么做。",
    "中版": "本档给推进沟通：方法写清步骤和关键指标。",
    "详版": "本档给技术交流：方法写到计算方法、数据要求、验证方式和可参考的标准规范。",
}
"""三档都写方法，区别是颗粒度。"""


def plan_prompt(
    brief: str,
    sections: Mapping[str, Sequence[Any]],
    budget: UnitBudget,
    requirements: Sequence[Mapping[str, str]] = (),
    tier: str | None = None,
) -> str:
    """规划代理的提示词。

    Args:
        brief: 客户交底。
        sections: 小节编号 → (标题, 锚点, 块型, 分工范围)。
        budget: 篇幅目标、各叙述节单元体量与参数。
        requirements: 不再使用（具体要求改在规划之后单独分配，见 assignment_prompt），
            保留参数兼容旧调用。
        tier: 大纲定下的档位；决定方法写到多细，不决定写不写方法。
    """
    rules, sizes, target = budget.rules, budget.sizes, budget.target
    rows = "\n".join(f"- {key}《{u[0]}》：{u[3]}" for key, u in sections.items())
    narrative = ", ".join(f"{k}≈{v}字/单元" for k, v in sizes.items())
    narrative_budget = target - rules.fixed_chars
    avg = max(1, round(narrative_budget / sum(sizes.values())))
    figure_note = (
        f"叙述小节合计至少规划 {budget.min_inline_figures} 个单元，给必需的插图留出位置。\n"
        if budget.min_inline_figures
        else ""
    )
    depth = DEPTH.get(tier or "", DEPTH["中版"])
    return f"""客户交底：
{brief}

全文小节与分工范围：
{rows}

输出一个 JSON 对象，格式：
{{"要点":[{{"id":"K1","内容":"不超过50字，来自交底","主述":"小节编号","指回":["可一句指回的小节编号"]}}],
 "各节":{{"11":{{"须展开":["不超过40字的展开项，2至4条"],"不写":["交给其他小节的内容，0至3条"]}}}},
 "单元":{{"11":[{{"标题":"不超过16字的三级标题","覆盖":"不超过40字，本单元写什么"}}]}}}}
篇幅：全文目标约 {target} 字，其中叙述小节合计约 {narrative_budget} 字。叙述小节为 {", ".join(sizes)}，
每个单元的体量取自客户认可的写法样板：{narrative}。有多个单元的小节另加约 {rules.lead_chars} 字引子段。
为每个叙述小节给出 1 至 {rules.max_units} 个单元，使各节单元体量之和接近叙述预算（平均每节约 {avg} 个单元，可按轻重增减）；
内容重、决策关键的小节多分单元。只有 1 个单元的小节不加三级标题，单元列表只写 1 项。
测算小节不列单元。
{figure_note}要求：要点 8 至 16 个；每个要点只有一个主述小节；每个小节至少主述一个要点；
交底里贯穿全文的约束（安全边界、控制权、使用限制、暂停条件之类）也列成要点，由最相关的一个小节写全，
其他小节需要时一句带过；各节须展开写本节独有的信息，相邻小节不重复同一组事实。
须展开至少一条写到方法层：这件事具体怎么做（数据怎么采、基线怎么算、窗口或对象怎么识别、效果怎么核验、看哪些指标），
方法可用行业通行做法，项目参数只用交底里的。{depth}
单元标题是客户读到的三级标题：用行业说法点明这一单元讲什么，不用内部过程词堆砌，
如写“数据采集与校核方法”，不写“数据采集放行口径”；单元标题写这一单元的具体内容，不重复所在小节的标题。
内容里出现的数字必须在交底原文中出现过。字符串内不用英文双引号。"""  # noqa: E501


def _clean_title(title: str) -> str:
    title = re.sub(r"^\s*#+\s*", "", title)
    return re.sub(
        r"^(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+、|[（(]\d+[)）])\s*", "", title
    ).strip()


def normalize(value: Any) -> Any:
    """把英文或变体字段名映射成中文，标题去掉 # 和编号。由代码规整，不退回给模型。"""
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for raw_key, raw_value in value.items():
        key = ALIASES.get(raw_key, ALIASES.get(str(raw_key).lower(), raw_key))
        item = normalize(raw_value)
        if key == "标题" and isinstance(item, str):
            item = _clean_title(item)
        if key == "主述" and isinstance(item, int | float):
            item = str(int(item))
        out[key] = item
    return out


def _is_valid_unit(row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    title, cover = row.get("标题"), row.get("覆盖")
    if not isinstance(title, str) or not isinstance(cover, str):
        return False
    return (
        TITLE_CHARS[0] <= len(title) <= TITLE_CHARS[1]
        and len(cover) <= COVER_MAX_CHARS
        and not re.search(r"[#\d.、]", title[:2])
    )


def _trim_cover(row: Any) -> Any:
    """覆盖范围超长时截到上限，尽量停在标点处（只是写作提示，不必退回重规划）。"""
    if not isinstance(row, dict) or not isinstance(row.get("覆盖"), str):
        return row
    cover = row["覆盖"].strip()
    if len(cover) <= COVER_MAX_CHARS:
        return row
    head = cover[:COVER_MAX_CHARS]
    for mark in "。；，、":  # 先找句读，没有再退到顿号
        cut = head.rfind(mark)
        if cut >= COVER_MAX_CHARS // 2:
            return {**row, "覆盖": head[:cut]}
    return {**row, "覆盖": head}


def _check_units(plan: Plan, budget: UnitBudget) -> list[str]:
    errors: list[str] = []
    table = plan.get("单元")
    if not isinstance(table, dict):
        errors.append("缺少「单元」。")
        table = {}
    alloc = {}
    for key in budget.sizes:
        rows = table.get(key)
        if isinstance(rows, list):
            # 代码能规整的不退回模型：单元超数取前几项，覆盖超长截到上限
            rows = table[key] = [_trim_cover(r) for r in rows[: budget.rules.max_units]]
        if not isinstance(rows, list) or not 1 <= len(rows) <= budget.rules.max_units:
            errors.append(f"{key} 的单元须为 1 至 {budget.rules.max_units} 项。")
            continue
        titles = []
        for row in rows:
            if not _is_valid_unit(row):
                errors.append(
                    f"{key} 单元格式无效：{str(row)[:60]}。每个单元须是 "
                    '{"标题":"2 至 16 字","覆盖":"不超过 50 字"}，键名用中文「标题」「覆盖」。'
                )
                continue
            titles.append(row["标题"])
        if len(set(titles)) != len(titles):
            errors.append(f"{key} 单元标题重复。")
        alloc[key] = len(rows)
    if len(alloc) == len(budget.sizes):
        if sum(alloc.values()) < budget.min_inline_figures:
            errors.append(
                f"需要插图：叙述小节合计只有 {sum(alloc.values())} 个单元，"
                f"至少需 {budget.min_inline_figures} 个单元才能安排必需的插图。"
            )
        errors.extend(
            length_rules.check_allocation(budget.target, alloc, budget.sizes, budget.rules)
        )
    for extra in set(table) - set(budget.sizes):
        table.pop(extra)
    return errors


def _is_valid_point(point: Any, keys: Sequence[str]) -> bool:
    return (
        isinstance(point, dict)
        and point.get("主述") in keys
        and isinstance(point.get("内容"), str)
        and POINT_CHARS[0] <= len(point["内容"]) <= POINT_CHARS[1]
    )


def _check_points(plan: Plan, keys: Sequence[str], texts: list[str]) -> list[str]:
    errors: list[str] = []
    points = plan.get("要点")
    if not isinstance(points, list) or not POINTS_RANGE[0] <= len(points) <= POINTS_HARD_MAX:
        count = len(points) if isinstance(points, list) else 0
        errors.append(
            f"要点须为 8 至 16 个，这一版有 {count} 个。超出时合并同一小节主述的相近要点。"
        )
        points = points if isinstance(points, list) else []
    for point in points:
        if not _is_valid_point(point, keys):
            errors.append(f"要点格式无效：{str(point)[:80]}")
            continue
        point["指回"] = [k for k in point.get("指回") or [] if k in keys and k != point["主述"]]
        texts.append(point["内容"])
    return errors


def orphans(plan: Plan, keys: Sequence[str]) -> list[str]:
    """没有主述任何要点的小节。

    只作提示，不退回模型：要点上限内模型常漏掉测算类小节，补上又超数、删掉又漏，
    三次重试都在这里打转。漏掉的小节照「须展开」写，由代码改派要点又常派错。
    """
    owners = {p["主述"] for p in plan.get("要点") or [] if _is_valid_point(p, keys)}
    return [k for k in keys if k not in owners]


def _check_sections(plan: Plan, keys: Sequence[str], texts: list[str]) -> list[str]:
    errors: list[str] = []
    sections = plan.get("各节")
    if not isinstance(sections, dict) or set(sections) != set(keys):
        errors.append(f"各节须恰好包含 {'、'.join(keys)}。")
        sections = sections if isinstance(sections, dict) else {}
    for key, row in sections.items():
        expand = row.get("须展开") if isinstance(row, dict) else None
        ok = (
            isinstance(expand, list)
            and EXPAND_RANGE[0] <= len(expand) <= EXPAND_RANGE[1]
            and all(
                isinstance(x, str) and EXPAND_CHARS[0] <= len(x) <= EXPAND_CHARS[1] for x in expand
            )
        )
        if not ok:
            errors.append(f"{key} 的须展开须为 2 至 4 条、每条不超过 40 字。")
            continue
        row["不写"] = [x for x in row.get("不写") or [] if isinstance(x, str)][:3]
        texts.extend(expand)  # type: ignore[arg-type]
    return errors


def _check_numbers(brief: str, texts: Sequence[str]) -> list[str]:
    flat = re.sub(r"\s", "", brief)
    return [
        f"数字「{number}」不在交底中：{text}"
        for text in texts
        for number in NUMBER.findall(text)
        if re.sub(r"\s", "", number) not in flat
    ]


def _check_requirements(plan: Plan, keys: Sequence[str], ids: Sequence[str]) -> list[str]:
    """每条具体要求都要分给一个小节，或写明不适用的理由。"""
    if not ids:
        return []
    given = plan.get("要求")
    if not isinstance(given, dict):
        return [f"缺少“要求”分配：{', '.join(ids)} 每条都要分给一个小节。"]
    errors = []
    for rid in ids:
        value = str(given.get(rid) or "").strip()
        if value in keys:
            continue
        if value.startswith(NOT_APPLICABLE):
            if len(value[len(NOT_APPLICABLE) :].strip("：: ")) >= REASON_MIN_CHARS:
                continue
            errors.append(f"要求 {rid} 写了{NOT_APPLICABLE}但没写理由。")
        elif not value:
            errors.append(f"要求 {rid} 没有分配到小节。")
        else:
            errors.append(f"要求 {rid} 分到了不存在的小节「{value}」。")
    return errors


def assignment_prompt(
    plan: Plan,
    sections: Mapping[str, Sequence[Any]],
    requirements: Sequence[Mapping[str, str]],
) -> str:
    """规划定稿之后单独一次调用：把资料里的具体要求逐条分给最该落实它的小节。

    规划一次同时出全文分工和几十条要求的分配，输出太长容易 JSON 损坏，还会把要求塞进须展开导致超长；
    拆开后规划回到原来的样子，这一步只输出一张“要求编号 → 小节编号”的小表。
    """
    rows = []
    for key, unit in sections.items():
        own = [p["内容"] for p in plan.get("要点") or [] if p.get("主述") == key]
        expand = (plan.get("各节") or {}).get(key, {}).get("须展开") or []
        own_text, expand_text = "；".join(own) or "无", "；".join(expand)
        rows.append(f"- {key}《{unit[0]}》：{unit[3]}；主述：{own_text}；须展开：{expand_text}")
    listed = "\n".join(f"- {r['id']}（{r['source']}）：{r['text']}" for r in requirements)
    return f"""全文各小节（编号、标题、分工范围、主述要点、须展开）：
{chr(10).join(rows)}

客户资料里的具体要求：
{listed}

把每条要求分给最该落实它的一个小节（写作时这一节会逐条写到）。
只输出一个 JSON 对象：{{"R1":"小节编号","R2":"小节编号"}}，每条要求都要有；
只有确实和本方案无关时才写 "{NOT_APPLICABLE}：理由"。不要输出别的内容。"""


def parse_assignment(reply: str) -> dict[str, str]:
    """要求分配的回复 → {要求编号: 小节编号或“不适用：理由”}；解析不了就是空表。"""
    found = re.search(r"\{.*\}", reply, re.S)
    if not found:
        return {}
    try:
        value = json.loads(found.group(0), strict=False)
    except ValueError:
        return {}
    if not isinstance(value, dict):
        return {}
    if isinstance(value.get("要求"), dict):  # 有时会多包一层
        value = value["要求"]
    return {str(k).strip(): str(v).strip() for k, v in value.items() if isinstance(v, str | int)}


def valid_assignment(given: Mapping[str, str], keys: Sequence[str], rid: str) -> bool:
    """一条分配是否合格：分到存在的小节，或写明不适用的理由。"""
    value = str(given.get(rid) or "").strip()
    if value in keys:
        return True
    reason = value[len(NOT_APPLICABLE) :].strip("：: ") if value.startswith(NOT_APPLICABLE) else ""
    return len(reason) >= REASON_MIN_CHARS


def fallback_assignment(
    plan: Plan,
    sections: Mapping[str, Sequence[Any]],
    requirement: Mapping[str, str],
) -> str:
    """模型几次都没分好的要求：按字面重合度分给最相关的小节（不判不适用，宁可多写一句）。"""

    def pairs(text: str) -> set[str]:
        return {text[i : i + 2] for i in range(len(text) - 1) if text[i : i + 2].isalpha()}

    words = pairs(requirement["text"])
    best, score = next(iter(sections)), -1
    for key, unit in sections.items():
        own = [p["内容"] for p in plan.get("要点") or [] if p.get("主述") == key]
        expand = (plan.get("各节") or {}).get(key, {}).get("须展开") or []
        text = "".join([str(unit[0]), str(unit[3]), *own, *expand])
        overlap = len(words & pairs(text))
        if overlap > score:
            best, score = key, overlap
    return best


def assigned(plan: Plan, key: str, requirements: Sequence[Mapping[str, str]]) -> list[str]:
    """分给某个小节的具体要求（写作时逐条落实）。"""
    given = plan.get("要求") or {}
    return [str(r["text"]) for r in requirements if str(given.get(r["id"])) == key]


def validate(
    plan: Plan,
    brief: str,
    keys: Sequence[str],
    budget: UnitBudget | None = None,
    requirement_ids: Sequence[str] = (),
) -> list[str]:
    """校验规划结果，返回问题清单（空表示通过）。会就地清理指回和多余的单元键。

    Args:
        plan: 规整后的规划结果。
        brief: 客户交底，规划里的数字必须出自这里。
        keys: 全部小节编号。
        budget: 篇幅信息；不给时不校验单元。
        requirement_ids: 资料里具体要求的编号；给了就要求每条都分到小节或写明不适用的理由。
    """
    errors = _check_units(plan, budget) if budget else []
    texts: list[str] = []
    errors += _check_points(plan, keys, texts)
    errors += _check_sections(plan, keys, texts)
    errors += _check_requirements(plan, keys, requirement_ids)
    return errors + _check_numbers(brief, texts)


def is_allocation_only(errors: Sequence[str]) -> bool:
    """问题是否只剩单元总量偏差（篇幅只作建议，可以按规划接受）。"""
    return all(e.startswith("各叙述节单元合计") for e in errors)


def division(
    plan: Plan, key: str, headings: Mapping[str, str], *, explicit_refs: bool = False
) -> str:
    """一个小节在写作消息里看到的全文分工。"""
    own = [p for p in plan["要点"] if p["主述"] == key]
    others = [
        p
        for p in plan["要点"]
        if p["主述"] != key and (not explicit_refs or key in p.get("指回", ()))
    ]
    row = plan["各节"][key]
    lines = (
        ["本节主述（须完整展开）：", *(f"- {p['内容']}" for p in own)]
        if own
        else ["本节没有单独主述的要点，按下列须展开项写。"]
    )
    lines += ["本节须展开到可执行程度：", *(f"- {readable(x, headings)}" for x in row["须展开"])]
    if others:
        lines.append(
            "以下要点由其他小节主述，本节需要时最多一句指回（写章节标题，不写编号），不展开："
        )
        lines += [f"- {p['内容']}（见“{headings[p['主述']]}”）" for p in others]
    if row.get("不写"):
        lines.append("本节不写：" + "；".join(readable(x, headings) for x in row["不写"]))
    return "\n".join(lines)


_KEY_BEFORE_TITLE = re.compile(r"(?<![\d.])[1-9][1-9]\s*《([^》]*)》")
_KEY_AFTER_WORD = re.compile(
    r"(由|见|交给|交由|归入|参见)\s*([1-9][1-9])(?!\s*(?:[\d.%]|[万个台套座项年月天元吨米人家处条次]|[kKM]W|小时))\s*(?:小节|节)?"
)
_KEY_SECTION = re.compile(r"(?<![\d.])([1-9][1-9])\s*(?:小节|节)")


def readable(text: str, headings: Mapping[str, str]) -> str:
    """规划里的小节编号是内部用的：交给写作前换成章节标题，免得编号被照抄进正文。

    只换明确指向小节的写法（“51《…》”“由 51”“21 节”），不碰“62 万 kWh”这类数字。
    """
    text = _KEY_BEFORE_TITLE.sub(r"“\1”", text)

    def name(key: str, keep: str) -> str:
        return f"“{headings[key]}”" if key in headings else keep

    text = _KEY_AFTER_WORD.sub(lambda m: m.group(1) + name(m.group(2), m.group(2)), text)
    return _KEY_SECTION.sub(lambda m: name(m.group(1), m.group(0)), text)


def units_of(plan: Plan, key: str) -> list[dict[str, str]]:
    """某节的三级单元；只有一个单元时返回空（不加三级标题）。"""
    rows = (plan.get("单元") or {}).get(key) or []
    return rows if len(rows) > 1 else []


def card(key: str, heading: str, body: str, plan: Plan) -> dict[str, Any]:
    """由代码从定稿正文提取的摘要卡（不调用模型）。"""
    paras = [
        p.strip() for p in body.split("\n\n") if p.strip() and not p.startswith(("#", "|", "["))
    ]
    lead = paras[0] if paras else ""
    if len(lead) > CARD_LEAD_CHARS:
        lead = lead[:CARD_LEAD_CHARS] + "……"
    numbers = list(dict.fromkeys(re.sub(r"\s", "", n) for n in NUMBER.findall(body)))[:CARD_NUMBERS]
    owned = [p["id"] + " " + p["内容"] for p in plan["要点"] if p["主述"] == key]
    tables = re.findall(r"\[TABLE:\s*([^\]]+)\]", body)
    return {
        "小节": key,
        "标题": heading,
        "判断": lead,
        "数字口径": numbers,
        "已主述": owned,
        "表": tables,
    }


_POINT_ID = re.compile(r"^K\d+\s*")


def board_text(cards: Sequence[Mapping[str, Any]]) -> str:
    """把摘要卡拼成写作消息里的“定稿摘要”。"""
    return "\n".join(
        f"“{c['标题']}”已定稿。判断：{c['判断']}\n"
        f"已完整展开：{'；'.join(_POINT_ID.sub('', p) for p in c['已主述']) or '—'}。"
        f"已用口径：{'、'.join(c['数字口径']) or '—'}。表：{'、'.join(c['表']) or '—'}。"
        for c in cards
    )


def balance(raw: str) -> str:
    """修补括号：丢掉不配对的闭括号，补齐缺的（只看字符串之外）。"""
    out: list[str] = []
    stack: list[str] = []
    in_string = escaped = False
    pairs = {"}": "{", "]": "["}
    for ch in raw:
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack or stack[-1] != pairs[ch]:
                continue
            stack.pop()
        out.append(ch)
    out.extend("}" if c == "{" else "]" for c in reversed(stack))
    return "".join(out)


_DOUBLED_KEY = re.compile(r'"(?:content|text)"\s*:\s*"(?:"\s*:\s*")?(内容|标题|覆盖)"\s*:')
"""模型偶尔把字段名写两遍：“"content":"内容":…”或“"content":"":"内容":…”，

规划因此连续 JSON 损坏。
"""


def load_json(text: str) -> Any:
    """从模型回复里取出 JSON：修重复字段名、去尾逗号，解析失败时再修补括号。"""
    raw = text[text.find("{") : text.rfind("}") + 1]
    raw = _DOUBLED_KEY.sub(r'"\1":', raw)
    raw = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(raw)
    except ValueError:
        return json.loads(balance(raw))
