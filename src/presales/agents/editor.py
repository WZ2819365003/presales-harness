"""改稿规划代理：读用户意见，判断改哪些节、怎么改，交回修改单。

与大纲、规划、测算取参共用一个会话（PLAN_SESSION）：改稿轮复制了上一版的会话，
它已经读过客户资料、定过大纲，问修改单时这些都走缓存。修改单存在 logs/edit-plan.json，
等用户确认；续跑直接复用。
"""

from __future__ import annotations

from typing import Any

from presales.agents.context import RunContext
from presales.agents.planner import PLAN_SESSION
from presales.domain import messages
from presales.domain.plan import load_json
from presales.scenario import edits
from presales.scenario.outline import Outline
from presales.storage.files import read_json, write_json

MAX_ATTEMPTS = 2


class EditPlanningError(RuntimeError):
    """两次都没交回合格的修改单。"""


def plan(
    ctx: RunContext,
    outline: Outline,
    cards: dict[str, dict[str, Any]],
    feedback: str,
    history: list[str],
) -> dict[str, Any]:
    """取得修改单：能复用就复用，否则问改稿规划，至多两次。

    Raises:
        EditPlanningError: 两次都不合格（问题记在事件里，用户可以换个说法再提）。
    """
    saved = ctx.work / edits.SAVED
    if saved.is_file():
        return read_json(saved)
    summary = ctx.work / "logs/calc-summary.md"
    calc_text = summary.read_text() if summary.is_file() else ""
    slots = {messages.HEAD: edits.prompt(feedback, outline, cards, calc_text, history)}
    errors: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"改稿-{attempt}", slots, agent="planner")
        try:
            value, errors = edits.parse(load_json(reply), outline, last_try=attempt == MAX_ATTEMPTS)
        except ValueError:
            value, errors = None, ["回复不是合法 JSON。"]
        if value is not None:
            value["意见"] = feedback
            write_json(saved, value)
            ctx.event("改稿", "修改单已拟好，等用户确认", edits.card_text(value))
            return value
        ctx.event("改稿", f"第 {attempt} 次修改单未通过校验", "\n".join(errors))
        slots = {
            messages.HEAD: "上一版修改单未通过校验，按下列问题修正后输出完整 JSON：\n"
            + "\n".join(errors)
        }
    raise EditPlanningError("修改单两次未通过校验：" + "；".join(errors[:3]))
