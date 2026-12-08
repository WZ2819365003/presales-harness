"""大纲代理：按档位骨架搭大纲（含 Auto 选档）。不合格就退回重写一次，仍不合格回落到四章模板。

大纲存在 logs/outline.json，续跑（含大纲确认后续跑）直接复用；录制回放不调用，直接用四章模板。
"""

from __future__ import annotations

from dataclasses import replace

from presales.agents.context import RunContext
from presales.agents.planner import PLAN_SESSION, PREVIOUS_BOARD
from presales.domain import messages
from presales.domain.plan import load_json
from presales.scenario import calc_catalog
from presales.scenario import outline as outlines
from presales.scenario.outline import Outline

MAX_ATTEMPTS = 2


def make_outline(ctx: RunContext, brief: str, requirements: list[str]) -> Outline:
    """取得大纲：能复用就复用；回放用模板；否则问大纲代理（与规划共用一个会话），至多两次。"""
    saved = outlines.load(ctx.work)
    if saved is not None:
        return saved
    requested = str(ctx.job.get("tier") or outlines.DEFAULT_GRADE)
    if ctx.job.get("replay") or "tier" not in ctx.job:
        # 录制回放、以及加档位之前建的老运行（续跑时检查点按四章写的）：沿用四章模板
        grade = requested if requested in outlines.GRADES else outlines.DEFAULT_GRADE
        return _keep(ctx, outlines.template_outline(grade, "沿用四章模板"))
    catalogs = calc_catalog.load()
    catalog, known = calc_catalog.summary(catalogs), calc_catalog.exclusions(catalogs)
    head = outlines.prompt(brief, requested, requirements, catalog)
    revision = outlines.revision(ctx.work, ctx.job.get("outline_feedback"))
    if revision:
        ctx.event("大纲", "按用户意见修改大纲", ctx.job.get("outline_feedback"))
        head = outlines.prompt(brief, "auto", requirements, catalog) + "\n\n" + revision
        requested = "auto"
        # 意见已经改进了大纲：规划按新大纲重做，不再拿旧规划去改
        (ctx.work / PREVIOUS_BOARD).unlink(missing_ok=True)
    slots = {messages.HEAD: head}
    errors: list[str] = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        reply, _ = ctx.sessions.ask(PLAN_SESSION, f"大纲-{attempt}", slots, agent="planner")
        try:
            value, errors = outlines.from_reply(load_json(reply), requested, known)
        except ValueError:
            value, errors = None, ["回复不是合法 JSON。"]
        if value is not None:
            return _keep(ctx, value)
        ctx.event("大纲", f"第 {attempt} 次大纲未通过校验", "\n".join(errors))
        slots = {
            messages.HEAD: "上一版大纲未通过校验，按下列问题修正后输出完整 JSON：\n"
            + "\n".join(errors)
        }
    fallback = requested if requested in outlines.GRADES else outlines.DEFAULT_GRADE
    ctx.event("大纲", "大纲两次未通过校验，回落到四章模板", "\n".join(errors))
    value = outlines.template_outline(fallback, "AI 大纲未通过校验，回落到四章模板")
    return _keep(ctx, replace(value, calc=calc_catalog.DEFAULT_PLAN))


def _keep(ctx: RunContext, value: Outline) -> Outline:
    outlines.save(ctx.work, value)
    titles = "、".join(title for title, _ in value.chapters)
    ctx.event(
        "大纲",
        f"{value.tier}（{value.reason}）：{len(value.chapters)} 章 "
        f"{len(value.sections())} 节 — {titles}",
    )
    if value.calc:
        picked = "、".join(r["项"] for r in value.calc if r["判断"] == "启用")
        ctx.event(
            "测算",
            f"测算项：启用 {picked}",
            "\n".join(f"{r['项']}：{r['判断']}（{r['理由']}）" for r in value.calc),
        )
    return value
