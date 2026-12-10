"""按用户意见局部改稿：修改单的提示词、校验、结构对照和执行顺序（纯逻辑，不调模型）。

修改单由 AI 判断改哪里、怎么改；代码只核格式（节号在不在、字段齐不齐），并补两类必做项：
- 结构调整后新加的节要新写；
- 测算口径变了，测算章的节要按新锁定的数字重写。

节号仍是“章号 + 节序”。调结构时 AI 给出新大纲，保留下来的节注明原节号（"原"），
程序据此把旧正文、改名后的标题挪到新节号上；没勾选的节正文一字不动。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from presales.scenario import outline as outlines
from presales.scenario.outline import Chapter, Outline, Unit

ACTIONS = ("定点修订", "重写本节")
NEW = "新写"
SAVED = "logs/edit-plan.json"
EDITS = "logs/edits.json"
"""确认后要改的节：节号 → {动作, 要求, 依赖}。写作阶段按它只改这些节。"""
RERUN_SHARE = 0.5
"""改动超过原节数的一半，修改单上建议整份重跑（只是建议，用户仍可确认）。"""

_FINANCE_ASK = (
    "测算口径已按修改意见重新锁定，按新口径重写本节：数字一律以测算口径里的参数取值为准，"
    "原稿和原资料里与之冲突的旧数字不再使用。"
)
_KIND_NAMES = {number: name for name, (number, _) in outlines.KINDS.items()}

_TASK = (
    "用户看过上一版方案后提了修改意见。请判断要改哪些节、怎么改，输出一份修改单（JSON）。\n\n"
    "规则：\n"
    "1. 只改意见涉及的地方和被它牵连的地方"
    "（例如别处引用了被改的数字、结论或章节名）。"
    "没牵连的节不要列。\n"
    "2. 历次意见已经体现在当前正文里。新意见和旧意见冲突时以新意见为准，"
    "在“覆盖”里写明推翻了哪条旧意见；不冲突的旧意见继续有效。\n"
    "3. 动作二选一：“定点修订”（措辞、数字、个别段落，"
    "其余原样保留）；"
    "“重写本节”（内容方向不对、缺论证）。\n"
    "4. 一处改动要等另一处先改完才能写准时（例如摘要要引用新增节的结论），"
    "在“依赖”里写先改的节号。\n"
    "5. 意见涉及投资、收益、成本、单价、测算期、折现率等测算口径时，"
    "把用户对测算的要求原话写进“测算”；"
    "测算章由程序按新口径重算重写，你只需列出别处引用了这些数字的节。\n"
    "6. 意见要求增删节、调顺序、改标题、合并节时才给“结构”：给出调整后的完整章节列表。"
    '保留下来的节写 {"原": 原节号}（改名再加 "标题"），'
    '新节写 {"标题", "块型", "范围"}，删掉的节不写；'
    '测算章原样写 {"测算章": true}，位置可以调。“改动”里的节号按调整后的编号写。\n'
    "7. 不能为了凑全而改没涉及的节。\n\n"
    "块型：%(kinds)s\n\n"
    "只输出 JSON：\n"
    '{"摘要": "一句话说明这次改什么",\n'
    ' "覆盖": "推翻了哪条旧意见；没有就空字符串",\n'
    ' "测算": null,\n'
    ' "结构": null,\n'
    ' "改动": [{"节": "32", "动作": "定点修订", "要求": "具体改什么", "理由": "为什么改这一节",'
    ' "依赖": []}]}\n'
)


def prompt(
    feedback: str,
    outline: Outline,
    cards: Mapping[str, Mapping[str, Any]],
    calc_summary: str,
    history: Sequence[str],
) -> str:
    """给改稿规划的消息：规则、当前大纲、各节摘要卡、测算口径、历次意见、本次意见。"""
    lines = [_TASK % {"kinds": "、".join(outlines.KINDS)}, "当前大纲（节号 标题｜块型｜范围）："]
    for i, (title, units) in enumerate(outline.chapters, 1):
        lines.append(f"第{i}章 {title}")
        lines += [
            f"  {i}{j} {u[0]}｜{_KIND_NAMES.get(u[2], '测算')}｜{u[3][:120]}"
            for j, u in enumerate(units, 1)
        ]
    if cards:
        lines += ["", "各节摘要卡（判断、已展开要点、用到的数字口径）："]
        lines += [
            f"{key}《{c.get('标题', '')}》判断：{c.get('判断', '')}"
            f"｜要点：{'；'.join(c.get('已主述') or []) or '—'}"
            f"｜口径：{'、'.join(c.get('数字口径') or []) or '—'}"
            for key, c in sorted(cards.items())
        ]
    if calc_summary:
        lines += ["", "当前测算口径：", calc_summary.strip()]
    if history:
        lines += ["", "历次意见（从早到晚，已体现在正文里）："]
        lines += [f"{n}. {text}" for n, text in enumerate(history, 1)]
    lines += ["", "本次意见（最新，以此为准）：", feedback.strip()]
    return "\n".join(lines)


def parse(
    data: Any, outline: Outline, *, last_try: bool = False
) -> tuple[dict[str, Any] | None, list[str]]:
    """核对 AI 交回的修改单；合格时返回整理后的修改单，不合格返回 (None, 问题清单)。

    依赖成环先退回 AI 改；last_try（最后一次）时不再退回，由程序拆环：
    两节互相引用只影响改的先后，不该让整轮改稿失败。

    整理后的修改单：摘要、覆盖、测算、结构（新大纲的存盘格式或 None）、对照（新节号 → 原节号，
    新节为 None）、改动（含程序补的必做项，必做项带 "必做": True）、删除（原节号）。
    """
    if not isinstance(data, Mapping):
        return None, ["要输出一个 JSON 对象。"]
    errors: list[str] = []
    calc = str(data.get("测算") or "").strip() or None
    if calc and outlines.finance_number(outline.chapters) is None:
        errors.append("这份方案没有测算章，测算意见无法局部重算；去掉“测算”，或建议用户整份重跑。")
    new_outline, mapping, structure_errors = _structure(data.get("结构"), outline)
    errors += structure_errors
    if new_outline is None:
        new_outline = outline
        mapping = {key: key for key in outline.sections()}
    keys = list(new_outline.sections())
    items, item_errors = _items(data.get("改动"), keys, mapping)
    errors += item_errors
    if errors:
        return None, errors
    items = _required(items, new_outline, mapping, calc)
    loop = _cycle(items)
    if loop and not last_try:
        return None, [f"依赖成环：{' → '.join(loop)}；请去掉其中一条依赖。"]
    items = _break_cycles(items)
    restructured = outlines.to_json(new_outline) != outlines.to_json(outline)  # 原样交回不算调整
    if not items and calc is None and not restructured:
        return None, ["修改单里没有要改的节，也没有测算或结构调整；请按意见列出要改的节。"]
    kept = {old for old in mapping.values() if old}
    deleted = [key for key in outline.sections() if key not in kept]
    changed = len(items) + len(deleted)
    return {
        "摘要": str(data.get("摘要") or "").strip(),
        "覆盖": str(data.get("覆盖") or "").strip(),
        "测算": calc,
        "结构": outlines.to_json(new_outline) if restructured else None,
        "对照": mapping,
        "改动": items,
        "删除": deleted,
        "建议重跑": changed > len(outline.sections()) * RERUN_SHARE,
    }, []


def _structure(
    value: Any, outline: Outline
) -> tuple[Outline | None, dict[str, str | None], list[str]]:
    """把 AI 的新章节列表变成新大纲和“新节号 → 原节号”对照；没给结构返回 (None, {}, [])。"""
    if value is None:
        return None, {}, []
    chapters_in = value.get("章") if isinstance(value, Mapping) else value
    if not isinstance(chapters_in, list):
        return None, {}, ['“结构”须为 {"章": [...]}。']
    old = outline.sections()
    finance_no = outlines.finance_number(outline.chapters)
    finance_title = outlines.finance_chapter()[0]
    errors: list[str] = []
    chapters: list[Chapter] = []
    origins: list[list[str | None]] = []
    used: set[str] = set()
    seen: set[str] = set()
    marks = 0
    for i, chapter in enumerate(chapters_in, 1):
        if not isinstance(chapter, Mapping):
            errors.append(f"第 {i} 章格式不对。")
            continue
        if chapter.get(outlines.FINANCE_MARK):
            marks += 1
            chapters.append(outlines.finance_chapter())
            count = len(outlines.finance_chapter()[1])
            origins.append(
                [f"{finance_no}{j}" if finance_no else None for j in range(1, count + 1)]
            )
            continue
        title = outlines.clean_title(str(chapter.get("标题") or ""))
        units_in = chapter.get("节")
        if not title or not isinstance(units_in, list) or not units_in:
            errors.append(f"第 {i} 章缺标题或“节”列表。")
            continue
        if title == finance_title:
            errors.append('测算章请写成 {"测算章": true}。')
            continue
        if title in seen:
            errors.append(f"章标题“{title}”重复。")
        seen.add(title)
        if len(units_in) > outlines.MAX_SECTIONS:
            errors.append(f"“{title}”最多 {outlines.MAX_SECTIONS} 节。")
        units: list[Unit] = []
        origin: list[str | None] = []
        for unit in units_in:
            made, source, error = _unit(unit, old, finance_no, used)
            if error:
                errors.append(f"“{title}”：{error}")
                continue
            units.append(made)
            origin.append(source)
        chapters.append((title, tuple(units)))
        origins.append(origin)
    if marks != (1 if finance_no else 0):
        errors.append(
            '测算章要原样保留一个 {"测算章": true}。'
            if finance_no
            else "这份方案没有测算章，局部改稿不能新增测算章；需要测算请整份重跑。"
        )
    others = len(chapters) - marks
    if not outlines.MIN_OTHER_CHAPTERS <= others <= outlines.MAX_CHAPTERS - marks:
        errors.append(
            f"除测算章外须有 {outlines.MIN_OTHER_CHAPTERS}–{outlines.MAX_CHAPTERS - marks} 章。"
        )
    if errors:
        return None, {}, errors
    mapping = {
        f"{i}{j}": source
        for i, origin in enumerate(origins, 1)
        for j, source in enumerate(origin, 1)
    }
    new = Outline(outline.tier, outline.reason, tuple(chapters), outline.source, outline.calc)
    return new, mapping, []


def _unit(
    unit: Any, old: Mapping[str, Unit], finance_no: str | None, used: set[str]
) -> tuple[Unit, str | None, str | None]:
    """一节：保留的旧节（可改名、改范围）或新节。返回 (节, 原节号或 None, 问题)。"""
    empty: Unit = ("", "", 0, "")
    if not isinstance(unit, Mapping):
        return empty, None, "有一节格式不对。"
    title = outlines.clean_title(str(unit.get("标题") or ""))
    scope = str(unit.get("范围") or "").strip()
    source = str(unit.get("原") or "").strip()
    if source:
        if source not in old or (finance_no and source[0] == finance_no):
            return empty, None, f"原节号 {source} 不存在或属于测算章。"
        if source in used:
            return (
                empty,
                None,
                f"原节号 {source} 用了两次；合并两节请保留一节、在改动里重写它，另一节删掉。",
            )
        used.add(source)
        before = old[source]
        return (title or before[0], before[1], before[2], scope or before[3]), source, None
    kind = str(unit.get("块型") or "")
    if not title or not scope or kind not in outlines.KINDS:
        return empty, None, f"新节要有标题、范围，块型须为 {'、'.join(outlines.KINDS)} 之一。"
    number, ref = outlines.KINDS[kind]
    return (title, ref, number, scope), None, None


def _items(
    rows: Any, keys: Sequence[str], mapping: Mapping[str, str | None]
) -> tuple[list[dict[str, Any]], list[str]]:
    """改动列表：节号要在新大纲里，动作要认得；同一节只留一条。"""
    if rows is None:
        return [], []
    if not isinstance(rows, list):
        return [], ["“改动”须为列表。"]
    items: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        key = str(row.get("节") or "").strip()
        action = str(row.get("动作") or "")
        ask = str(row.get("要求") or "").strip()
        if key not in keys:
            errors.append(f"改动里的节号 {key} 不在（调整后的）大纲里。")
            continue
        if mapping.get(key) is None:
            action = NEW  # 新节只能新写
        elif action not in ACTIONS:
            errors.append(f"{key} 的动作须为 {'、'.join(ACTIONS)} 之一。")
            continue
        if not ask:
            errors.append(f"{key} 缺“要求”。")
            continue
        raw = row.get("依赖")
        deps = raw if isinstance(raw, list) else []
        items[key] = {
            "节": key,
            "动作": action,
            "要求": ask,
            "理由": str(row.get("理由") or "").strip(),
            "依赖": [str(d) for d in deps if str(d) in keys and str(d) != key],
        }
    return [items[k] for k in keys if k in items], errors


def _required(
    items: list[dict[str, Any]],
    outline: Outline,
    mapping: Mapping[str, str | None],
    calc: str | None,
) -> list[dict[str, Any]]:
    """补必做项：新节要新写；测算口径改了，测算章各节按新数字重写；必做项依赖的节也必做。"""
    listed = {i["节"]: i for i in items}
    sections = outline.sections()
    finance_no = outlines.finance_number(outline.chapters)
    for key, source in mapping.items():
        if source is None and key not in listed:
            listed[key] = {"节": key, "动作": NEW, "要求": sections[key][3],
                           "理由": "结构调整新加的节", "依赖": []}  # fmt: skip
        if source is None:
            listed[key]["必做"] = True
        if calc and finance_no and key[0] == finance_no:
            own = listed.get(key)  # AI 对这一节的要求保留，并在前面加上按新口径重写
            ask = f"{_FINANCE_ASK}用户对测算的修改意见：{calc}"
            listed[key] = {"节": key, "动作": "重写本节",
                           "要求": ask + (f"\n另：{own['要求']}" if own else ""),
                           "理由": (own or {}).get("理由") or "测算口径变了",
                           "依赖": (own or {}).get("依赖", []), "必做": True}  # fmt: skip
    for item in listed.values():
        item["依赖"] = [d for d in item["依赖"] if d in listed]
    changed = True
    while changed:  # 必做项要等的节取消不得：它们也必做
        changed = False
        for item in [i for i in listed.values() if i.get("必做")]:
            for dep in item["依赖"]:
                if not listed[dep].get("必做"):
                    listed[dep]["必做"] = True
                    listed[dep]["理由"] = (
                        listed[dep]["理由"] + f"（{item['节']} 要等它改完）"
                    ).strip()
                    changed = True
    return [listed[k] for k in sections if k in listed]


def _break_cycles(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """依赖成环时自动拆开：环上靠前的节不再等靠后的节（按阅读顺序先改前面的）。

    两节互相引用只影响改的先后，不影响改什么，不值得让整份修改单作废。
    """
    while loop := _cycle(items):
        edges = list(zip(loop, loop[1:], strict=False))
        key, dep = next(((k, d) for k, d in edges if k < d), edges[0])
        for item in items:
            if item["节"] == key:
                item["依赖"] = [d for d in item["依赖"] if d != dep]
    return items


def _cycle(items: Sequence[Mapping[str, Any]]) -> list[str] | None:
    """依赖里有环就返回环上的节号（首尾相同），没有返回 None。"""
    deps = {i["节"]: list(i["依赖"]) for i in items}
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(key: str) -> list[str] | None:
        state[key] = 1
        path.append(key)
        for dep in deps.get(key, []):
            if state.get(dep) == 1:
                return path[path.index(dep) :] + [dep]
            if dep not in state and (found := visit(dep)):
                return found
        state[key] = 2
        path.pop()
        return None

    for key in deps:
        if key not in state and (found := visit(key)):
            return found
    return None


def dropped_with_dependents(plan: Mapping[str, Any], dropped: Sequence[str]) -> set[str]:
    """用户取消的节，加上（层层）依赖它们的节：前置改动没做，后面依赖它的改动也不能照原要求做。

    必做项不会被取消（它依赖的节在拟单时已升为必做）。
    """
    items = {i["节"]: i for i in plan["改动"]}
    gone = {k for k in dropped if k in items and not items[k].get("必做")}
    changed = True
    while changed:
        changed = False
        for key, item in items.items():
            if key not in gone and not item.get("必做") and gone & set(item["依赖"]):
                gone.add(key)
                changed = True
    return gone


def selected(plan: Mapping[str, Any], dropped: Sequence[str]) -> list[dict[str, Any]]:
    """用户确认后要做的改动：去掉用户取消勾选的节和依赖它们的节（必做项不能取消）。"""
    gone = dropped_with_dependents(plan, dropped)
    return [dict(i) for i in plan["改动"] if i["节"] not in gone]


def edit_waves(keys: Sequence[str], items: Sequence[Mapping[str, Any]]) -> dict[int, list[str]]:
    """改稿时的写作批次：第 0 批是不改的节（直接复用原文），之后按依赖分批。

    被依赖的节先改；同一章的节不进同一批（同一章共用一个写作会话，不能并发）。
    依赖成环在拟单时已退回；这里仍兜底：环上靠前的节不再等依赖。
    """
    deps = {i["节"]: [d for d in i.get("依赖") or [] if d != i["节"]] for i in items}
    waves: dict[int, list[str]] = {0: [k for k in keys if k not in deps]}
    layer: dict[str, int] = {}
    last: dict[str, int] = {}
    pending = [k for k in keys if k in deps]
    while pending:
        progressed = False
        for key in list(pending):
            if any(d not in layer for d in deps[key]):
                continue
            n = max([layer[d] + 1 for d in deps[key]] + [last.get(key[0], 0) + 1])
            layer[key], last[key[0]] = n, n
            pending.remove(key)
            progressed = True
        if not progressed:
            deps[pending[0]] = []
    for key in keys:
        if key in layer:
            waves.setdefault(layer[key], []).append(key)
    return {n: ks for n, ks in sorted(waves.items()) if ks}


def card_text(plan: Mapping[str, Any]) -> str:
    """给事件记录看的一行摘要。"""
    return json.dumps(
        {k: plan[k] for k in ("摘要", "测算", "删除") if plan.get(k)}
        | {"改动": [f"{i['节']} {i['动作']}" for i in plan["改动"]]},
        ensure_ascii=False,
    )
