"""规划代理：一次模型调用提炼要点、分配主述小节与三级单元，结果由代码规整与校验。

状态板（规划 + 摘要卡）存在 logs/state-board.json，续跑时直接复用。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from presales.agents.context import RunContext
from presales.domain import length as length_rules
from presales.domain import messages, plan
from presales.domain import run_events as ag
from presales.domain.plan import Plan, UnitBudget

MAX_ATTEMPTS = 3
PLAN_SESSION = "plan"
_ERRORS_FED_BACK = 12
_ERRORS_REPORTED = 6
_JSON_CONTEXT_BEFORE, _JSON_CONTEXT_AFTER = 60, 20


class PlanningFailedError(RuntimeError):
    """规划连续多次没通过校验。"""


PREVIOUS_BOARD = "logs/state-board.previous.json"
"""用户对大纲提了意见时，原规划挪到这里，规划代理据此按意见改。"""


def _revision(work: Path, feedback: str | None) -> str | None:
    """有意见、且原规划还在时，给规划代理的改大纲要求；其余情况返回 None。"""
    previous = work / PREVIOUS_BOARD
    if not feedback or not previous.is_file():
        return None
    old = json.loads(previous.read_text()).get("plan")
    return (
        "下面是上一版规划（JSON）和用户对它的意见。按意见修改，意见没提到的部分保持不变，"
        "输出完整 JSON。\n\n上一版规划：\n"
        + json.dumps(old, ensure_ascii=False)
        + "\n\n用户意见：\n"
        + feedback
    )


def _board_path(work: Path) -> Path:
    return work / "logs/state-board.json"


def _save_board(work: Path, value: Plan, budget: UnitBudget) -> None:
    path = _board_path(work)
    remapped = path.is_file() and json.loads(path.read_text()).get("remapped")
    board = {"plan": value, "cards": {}, "target": budget.target, "sizes": dict(budget.sizes)}
    if remapped:  # 改稿沿用的分工：补分要求后仍按沿用处理
        board["remapped"] = True
    _board_path(work).write_text(json.dumps(board, ensure_ascii=False, indent=1))


def _reuse_saved(work: Path, brief: str, keys: Sequence[str], budget: UnitBudget) -> Plan | None:
    path = _board_path(work)
    if not path.is_file():
        return None
    saved = json.loads(path.read_text())
    if saved.get("remapped") and set(saved["plan"].get("各节") or {}) == set(keys):
        # 改稿调结构：上一版的分工挪到了新节号，原样沿用（没勾选的节正文不重写，分工也不能变）
        return saved["plan"]
    if not saved.get("plan") or saved.get("target") != budget.target:
        return None
    errors = plan.validate(saved["plan"], brief, keys, budget)
    return saved["plan"] if plan.is_allocation_only(errors) else None


def _parse(
    reply: str,
    brief: str,
    keys: Sequence[str],
    budget: UnitBudget,
    requirement_ids: Sequence[str] = (),
) -> tuple[Plan, list[str]]:
    try:
        value = plan.normalize(plan.load_json(reply))
    except ValueError as error:
        raw = reply[reply.find("{") :]
        pos = getattr(error, "pos", 0)
        near = raw[max(0, pos - _JSON_CONTEXT_BEFORE) : pos + _JSON_CONTEXT_AFTER]
        return {}, [f"JSON 无法解析：{error}。出错位置附近：{near}。检查括号是否配对。"]
    return value, plan.validate(value, brief, keys, budget, requirement_ids)


def _assignment_complete(
    value: Plan, keys: Sequence[str], requirements: Sequence[Mapping[str, str]]
) -> bool:
    given = value.get("要求") or {}
    return all(plan.valid_assignment(given, keys, r["id"]) for r in requirements)


def assign_requirements(
    ctx: RunContext,
    value: Plan,
    sections: Mapping[str, Sequence[Any]],
    requirements: Sequence[Mapping[str, str]],
) -> dict[str, str]:
    """规划定稿后单独一次调用，把具体要求逐条分到小节；最多问三次，每次只追问还没分好的。

    三次后仍没分好的按字面重合度分给最相关的小节——这一步永远不会让整轮失败。
    """
    keys = list(sections)
    given: dict[str, str] = {}
    pending = list(requirements)
    for attempt in range(1, MAX_ATTEMPTS + 1):
        prompt = plan.assignment_prompt(value, sections, pending)
        if attempt > 1:
            prompt = (
                f"上一次有 {len(pending)} 条没分好（格式不对或小节编号不存在），只分这些：\n"
                + prompt
            )
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"要求分配-{attempt}", {messages.HEAD: prompt},
                                    agent="planner")  # fmt: skip
        answer = plan.parse_assignment(reply)
        for r in pending:
            if plan.valid_assignment(answer, keys, r["id"]):
                given[r["id"]] = answer[r["id"]]
        pending = [r for r in requirements if r["id"] not in given]
        if not pending:
            break
    for r in pending:
        given[r["id"]] = plan.fallback_assignment(value, sections, r)
    skipped = [i for i, v in given.items() if v.startswith(plan.NOT_APPLICABLE)]
    ctx.event(
        "规划",
        f"资料里的 {len(requirements)} 条具体要求：分到小节 {len(given) - len(skipped)} 条，"
        f"不适用 {len(skipped)} 条"
        + (f"，其中 {len(pending)} 条模型没分好、按字面相关度补分" if pending else ""),
        "\n".join(f"{i}：{given[i]}" for i in skipped),
    )
    return {r["id"]: given[r["id"]] for r in requirements}


def _note_orphans(ctx: RunContext, value: Plan, keys: Sequence[str]) -> None:
    missing = plan.orphans(value, keys)
    if missing:
        ctx.event("规划", f"小节 {'、'.join(missing)} 没有主述要点，按须展开项写")


def _announce(
    ctx: RunContext,
    value: Plan,
    budget: UnitBudget,
    headings: Mapping[str, str],
    *,
    reused: bool = False,
) -> None:
    rules = budget.rules
    alloc = {k: len(v) for k, v in value["单元"].items()}
    planned = rules.fixed_chars + sum(
        length_rules.section_target(n, budget.sizes[k], rules.lead_chars) for k, n in alloc.items()
    )
    ctx.event(
        "规划",
        f"{'复用已保存的规划：' if reused else ''}提炼 {len(value['要点'])} 个要点；"
        f"篇幅目标 {budget.target} 字，"
        f"单元分配 {'、'.join(f'{k}×{n}' for k, n in alloc.items())}，预计 {planned} 字",
        ag=ag.step_finished(
            ag.PLAN,
            points=len(value["要点"]),
            units=alloc,
            planned_chars=planned,
            orphans=plan.orphans(value, list(value["各节"])),
            reused=reused,
            sections={
                key: {
                    "heading": headings.get(key, ""),
                    "points": [p["内容"] for p in value["要点"] if p["主述"] == key],
                    "expand": list(row.get("须展开") or []),
                }
                for key, row in value["各节"].items()
            },
        ),
    )


def make_plan(ctx: RunContext, sections: Mapping[str, Sequence[Any]], budget: UnitBudget) -> Plan:
    """取得全文规划：能复用就复用，否则让规划代理出稿，至多三次。

    Args:
        ctx: 这一轮的环境。
        sections: 小节编号 → (标题, 锚点, 块型, 分工范围)。
        budget: 篇幅目标、单元体量与参数。

    Raises:
        PlanningFailedError: 三次都没通过结构校验。
    """
    # 资料多时按资料库规划（总览 + 各资料概览）；附件输入时按客户原文规划：整理后的交底丢了数字
    shelf = getattr(ctx, "library", None)
    brief = shelf.planner_brief() if shelf is not None else ctx.customer_text or ctx.job["brief"]
    keys = list(sections)
    headings = {key: str(unit[0]) for key, unit in sections.items()}
    requirements = getattr(ctx, "requirements", None) or []
    saved = _reuse_saved(ctx.work, brief, keys, budget)
    if saved is not None:
        if requirements and not _assignment_complete(saved, keys, requirements):
            saved["要求"] = assign_requirements(ctx, saved, sections, requirements)
            _save_board(ctx.work, saved, budget)
        _announce(ctx, saved, budget, headings, reused=True)
        return saved
    ctx.event("规划", "统稿规划开始", ag=ag.step_started(ag.PLAN, sections=keys))
    # 规划只管全文分工；资料里的具体要求等规划定稿后单独分配（见 assign_requirements）
    head = plan.plan_prompt(brief, sections, budget, tier=ctx.job.get("tier_planned"))
    revision = _revision(ctx.work, ctx.job.get("outline_feedback"))
    if revision:
        ctx.event("规划", "按用户意见修改大纲", ctx.job.get("outline_feedback"))
        head += "\n\n" + revision
    slots = {messages.HEAD: head}
    errors: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"规划-{attempt}", slots, agent="planner")
        value, errors = _parse(reply, brief, keys, budget)
        accept = not errors or (
            attempt == MAX_ATTEMPTS and value and plan.is_allocation_only(errors)
        )
        if accept:
            if errors:
                # 篇幅总量只作建议：结构合格、只差总量时按规划接受，不让整轮失败。
                ctx.event("规划", "单元总量与篇幅目标仍有偏差，按规划接受", "\n".join(errors))
            if requirements:
                value["要求"] = assign_requirements(ctx, value, sections, requirements)
            _note_orphans(ctx, value, keys)
            _save_board(ctx.work, value, budget)
            _announce(ctx, value, budget, headings)
            return value
        ctx.event(
            "规划",
            f"第 {attempt} 次规划未通过校验",
            "\n".join(errors),
            ag=ag.custom(
                "plan.rejected", {"attempt": attempt, "errors": errors[:_ERRORS_REPORTED]}
            ),
        )
        feedback = "\n".join(errors[:_ERRORS_FED_BACK])
        slots = {
            messages.HEAD: "上一版规划未通过校验，按下列问题修正后输出完整 JSON：\n" + feedback
        }
    raise PlanningFailedError("规划连续三次未通过校验：" + "；".join(errors[:_ERRORS_REPORTED]))


def save_cards(work: Path, cards: Mapping[str, Mapping[str, Any]]) -> None:
    """把摘要卡写回状态板。"""
    path = _board_path(work)
    data = json.loads(path.read_text())
    data["cards"] = dict(cards)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))


FIGURE_BRIEF = """下面是方案里已经定稿的一节，以及这张配图原定的想法。请重写这张图的画面描述，让图准确表达这一节的技术逻辑：
- 图里的对象、层级数、步骤和先后关系与正文一致：正文写了几层就画几层，正文没有的不画；
- 先想清楚读者看一眼要记住什么，写成“读者要看出……”；讲关系（谁流向谁、谁审批谁、哪些不相连），不罗列清单；
- 图上要出现的文字用「」括起来，每个不超过 10 字，全图不超过 12 个；
- 不写版式、配色和风格词，不写日期和金额。
只输出画面描述一段，120 到 220 字，不加解释。

图题：{caption}
原定想法：{idea}

定稿正文：
{body}"""  # noqa: E501
_BRIEF_CHARS = (60, 400)


def figure_brief(ctx: RunContext, slot: str, caption: str, idea: str, body: str) -> str | None:
    """技术图按定稿正文重写画面描述（用空闲的规划会话）；没拿到合格描述返回 None，沿用原想法。"""
    body = body[:6000]
    prompt = FIGURE_BRIEF.format(caption=caption, idea=idea, body=body)
    try:
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"配图-{slot}", {messages.HEAD: prompt},
                                    agent="planner")  # fmt: skip
    except Exception as error:  # noqa: BLE001 - 对齐只是提质，失败就用原描述出图
        ctx.event("配图", f"{slot} 按原定想法出图（对齐正文没成：{type(error).__name__}）")
        return None
    text = " ".join(reply.split()).strip('“”"')
    return text if _BRIEF_CHARS[0] <= len(text) <= _BRIEF_CHARS[1] else None
