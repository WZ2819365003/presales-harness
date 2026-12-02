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


def _board_path(work: Path) -> Path:
    return work / "logs/state-board.json"


def _save_board(work: Path, value: Plan, budget: UnitBudget) -> None:
    board = {"plan": value, "cards": {}, "target": budget.target, "sizes": dict(budget.sizes)}
    _board_path(work).write_text(json.dumps(board, ensure_ascii=False, indent=1))


def _reuse_saved(work: Path, brief: str, keys: Sequence[str], budget: UnitBudget) -> Plan | None:
    path = _board_path(work)
    if not path.is_file():
        return None
    saved = json.loads(path.read_text())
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


def _note_requirements(ctx: RunContext, value: Plan, ids: Sequence[str]) -> None:
    if not ids:
        return
    given = value.get("要求") or {}
    skipped = [i for i in ids if str(given.get(i, "")).startswith(plan.NOT_APPLICABLE)]
    ctx.event(
        "规划",
        f"资料里的 {len(ids)} 条具体要求：分到小节 {len(ids) - len(skipped)} 条，"
        f"不适用 {len(skipped)} 条",
        "\n".join(f"{i}：{given.get(i)}" for i in skipped),
    )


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
    saved = _reuse_saved(ctx.work, brief, keys, budget)
    if saved is not None:
        _announce(ctx, saved, budget, headings, reused=True)
        return saved
    ctx.event("规划", "统稿规划开始", ag=ag.step_started(ag.PLAN, sections=keys))
    requirements = shelf.requirements if shelf is not None else []
    ids = [r["id"] for r in requirements]
    slots = {messages.HEAD: plan.plan_prompt(brief, sections, budget, requirements)}
    errors: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"规划-{attempt}", slots, agent="planner")
        value, errors = _parse(reply, brief, keys, budget, ids)
        if not errors:
            _note_requirements(ctx, value, ids)
            _note_orphans(ctx, value, keys)
            _save_board(ctx.work, value, budget)
            _announce(ctx, value, budget, headings)
            return value
        if attempt == MAX_ATTEMPTS and value and plan.is_allocation_only(errors):
            # 篇幅总量只作建议：结构合格、只差总量时按规划接受，不让整轮失败。
            ctx.event("规划", "单元总量与篇幅目标仍有偏差，按规划接受", "\n".join(errors))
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
