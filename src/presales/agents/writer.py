"""写作代理：按批起草一节、按检查意见定点修订、逐节写作循环。

* 起草：先写二级标题、引子段和前几个单元，再在同一会话里接着写后续单元。
* 定点修订：代码按检查意见定位到单元，只让模型重写这些单元，再拼回原稿。
* 篇幅只作建议：低于目标一定比例时给一次扩写机会，之后不论字数都放行。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from presales.agents import prompts
from presales.agents.context import RunContext, SectionSpec
from presales.domain import messages, text
from presales.domain import run_events as ag
from presales.domain.evidence import brief_text
from presales.domain.section import DraftPart
from presales.gates.sections import banned_phrases, check_section, scrub
from presales.llm.models import MODELS
from presales.scenario.retrieval import get_contract
from presales.storage.files import write_json

_FENCE = re.compile(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$", re.I)
_PER_UNIT = re.compile(r"每单元约 (\d+) 字")
MAX_ATTEMPTS = 4
WHOLE = "整节"


def section_slots(ctx: RunContext, spec: SectionSpec) -> dict[str, str]:
    """一节第一稿的写作消息槽位。"""
    fill, block = get_contract(ctx.engine, spec.kind)
    scope = spec.scope
    summary = ctx.work / "logs/calc-summary.md"
    if spec.is_finance and summary.is_file():
        scope += (
            "\n\n测算口径（程序已按资料和三条底线定好，按此写，不另编数字）：\n"
            + summary.read_text()
        )
    return {
        messages.HEAD: f"现在撰写：## {spec.heading}",
        "小节目标": scope,
        "成稿要求": prompts.instructions(spec, ctx.config.length.lead_chars),
        "经验": ctx.lessons_text,
        "禁用词": banned_phrases(ctx.work),
        # 有冻结事实时，交底槽给客户原文和本章已核验事实（每会话只发一次）；本节主述放“小节事实”槽
        # 资料多时交底槽给资料库导引（总览、目录、翻查方法），写作自己按需翻查，不再整份给原文
        "交底": ctx.job["brief"]
        if ctx.evidence is None
        else brief_text(
            ctx.evidence,
            ctx.customer_text,
            ctx.library.writer_brief() if ctx.library is not None else None,
            finance=spec.is_finance,
        ),
        "公开参考": ctx.web_refs,
        "样板": json.dumps(spec.profile, ensure_ascii=False) + "\n" + spec.card,
        "契约": block + "\n" + fill,
    }


def _ask(
    ctx: RunContext,
    spec: SectionSpec,
    attempt: int,
    slots: Mapping[str, str],
    part: int = 0,
) -> tuple[str, dict]:
    label = f"材料-{spec.key}-{attempt}" + (f"-续{part}" if part else "")
    return ctx.sessions.ask(
        spec.chapter, label, slots, draft_part=DraftPart(spec.key, attempt, part)
    )


def draft(
    ctx: RunContext, spec: SectionSpec, attempt: int, slots: Mapping[str, str]
) -> tuple[str, dict[str, Any]]:
    """写一稿：多单元时分批，第一批带二级标题和引子段，后续批次在同一会话里接着写。"""
    batch = ctx.config.writing.batch_units
    request = dict(slots)
    if spec.units:
        request[messages.HEAD] += (
            "。本次先返回 ## 标题行、引子段和以下单元，到最后一个列出的单元为止：\n"
            + prompts.unit_list(spec.units, 0, batch)
        )
    raw, receipt = _ask(ctx, spec, attempt, request)
    body = text.clean(raw, spec.heading)
    for start in range(batch, len(spec.units), batch):
        more, _ = _ask(
            ctx,
            spec,
            attempt,
            {
                messages.HEAD: f"接着写 ## {spec.heading} 的以下单元，"
                "只返回这些 ### 单元，不重复已写内容：\n"
                + prompts.unit_list(spec.units, start, start + batch)
            },
            part=start // batch,
        )
        body = body.rstrip() + "\n\n" + text.clean(more, spec.heading, partial=True)
    return text.clean(body, spec.heading, spec.titles), receipt


def _revision_request(spec: SectionSpec, targets: Sequence[str], problems: Sequence[str]) -> str:
    cover = {u["标题"]: u["覆盖"] for u in spec.units}
    per = next((int(m.group(1)) for p in problems if (m := _PER_UNIT.search(p))), 0)
    grow = f"，扩写到约 {per} 字" if per else ""
    asks = [
        f"引子段（连同 ## {spec.heading} 标题行返回）"
        if t == text.LEAD
        else f"### {t}（覆盖：{cover.get(t, '')}{grow}）"
        for t in targets
    ]
    return (
        f"上一稿 ## {spec.heading} 未通过检查。只重写下列部分，按顺序返回这些部分的完整内容，"
        "引子段连同 ## 标题行、单元连同 ### 标题行，其余部分保持不变不要返回：\n" + "\n".join(asks)
    )


def merge_revision(spec: SectionSpec, body: str, reply: str, targets: Sequence[str]) -> str:
    """把模型重写的块换回原稿；只采纳被要求重写的块，缺失的单元按规划顺序补入。"""
    reply = _FENCE.sub("", reply.strip())
    if not reply.startswith("## "):
        reply = "## " + spec.heading + "\n\n" + reply
    returned = dict(text.blocks(reply))
    merged = []
    for name, old in text.blocks(body):
        new = returned.get(name)
        if (
            name == text.LEAD
            and text.LEAD in targets
            and returned.get(text.LEAD, "").strip() != "## " + spec.heading
        ):
            new = returned[text.LEAD]
        merged.append((name, new if (new and name in targets) else old))
    titles = spec.titles
    if not titles or [n for n, _ in merged][1:] != titles:
        have = dict(merged)
        have.update({n: t for n, t in returned.items() if n in titles})
        merged = [(text.LEAD, have.get(text.LEAD, ""))] + [
            (t, have[t]) for t in titles if t in have
        ]
    return text.join(merged)


def revise(
    ctx: RunContext, spec: SectionSpec, attempt: int, body: str, problems: Sequence[str]
) -> tuple[str, dict[str, Any], list[str]]:
    """定点修订：只重写被定位到的块，代码换回原稿。定位不到时整节修改。

    Returns:
        (新正文, 回执, 重写了哪些块)
    """
    targets = text.locate(problems, body, spec.titles)
    feedback = messages.compact_feedback(problems, ctx.config.context.budgets["退改"])
    touched = list(targets) or [WHOLE]
    # 在调用模型之前发：看板要在改稿期间显示“第 n 稿写作中”，而不是改完才显示
    ctx.event(
        "写作",
        f"{spec.key} 第 {attempt} 稿只重写：{'、'.join(touched)}",
        ag=ag.custom("section.draft", {"section": spec.key, "draft": attempt, "rewrite": touched}),
    )
    if not targets:
        head = f"上一稿 ## {spec.heading} 未通过检查。只改下列句子，其余保持原样，返回完整小节。"
        raw, receipt = _ask(ctx, spec, attempt, {messages.HEAD: head, "退改": feedback})
        return text.clean(raw, spec.heading, spec.titles), receipt, [WHOLE]
    request = {messages.HEAD: _revision_request(spec, targets, problems), "退改": feedback}
    raw, receipt = _ask(ctx, spec, attempt, request)
    merged = merge_revision(spec, body, raw, targets)
    return text.clean(merged, spec.heading, spec.titles), receipt, list(targets)


def _cached_body(ctx: RunContext, spec: SectionSpec) -> tuple[str | None, list[str]]:
    """续跑时复用已通过的稿；旧稿过不了现在的检查就返回其问题。"""
    saved_path = ctx.logs / f"section-{spec.key}.json"
    if not saved_path.is_file():
        return None, []
    body = json.loads(saved_path.read_text())["body"]
    if ctx.job.get("edit"):
        return body, []  # 改稿轮：没勾选的节一字不动，不按新口径重查
    problems = check_section(ctx.work, spec, body, ctx.config.writing)
    return (body, []) if not problems else (None, problems)


def _first_attempt(ctx: RunContext, key: str) -> int:
    done = [int(f.stem.rsplit("-", 1)[1]) for f in ctx.logs.glob(f"section-{key}-attempt-*.json")]
    return max(done, default=0) + 1


def _advice(ctx: RunContext, spec: SectionSpec, body: str) -> str | None:
    rules = ctx.config.length
    return text.length_advice(
        body,
        spec.target,
        len(spec.units),
        advice_ratio=rules.advice_ratio,
        lead_chars=rules.lead_chars,
    )


def _log_attempt(ctx: RunContext, spec: SectionSpec, attempt: int, record: dict[str, Any]) -> None:
    body = record.pop("body")
    (ctx.logs / f"section-{spec.key}-attempt-{attempt}.md").write_text(body)
    write_json(
        ctx.logs / f"section-{spec.key}-attempt-{attempt}.json",
        {
            **record,
            "target": spec.target,
            "han": text.prose_han(body),
            "units": spec.titles,
            "figures_required": spec.figures,
            "figures_marked": len(text.FIGURE_MARK.findall(body)),
        },
    )


def write_section(
    ctx: RunContext, spec: SectionSpec, done_in_chapter: Sequence[str], extra: Mapping[str, str]
) -> str:
    """写好一节：起草 → 检查 → 定点修订（至多四稿），通过后存档并返回正文。

    Args:
        ctx: 这一轮的环境。
        spec: 这一节的要求。
        done_in_chapter: 同章已定稿的小节正文（会话里没有时作为衔接材料）。
        extra: 额外槽位，如全文分工、其他章摘要卡。

    多稿后仍有问题时按初稿放行（见 _release），不让整轮失败。
    """
    cached, cached_problems = _cached_body(ctx, spec)
    if cached is not None:
        ctx.event("写作", f"{spec.key} 复用已通过检查的旧稿",
                  ag=ag.custom("section.reused", {"section": spec.key}))  # fmt: skip
        return cached
    if cached_problems:
        ctx.event("退改", f"{spec.key} 旧稿在同口径草稿检查中退回", "\n".join(cached_problems))
    slots = section_slots(ctx, spec)
    if ctx.sessions.sessions.get(spec.chapter) in (None, "") and done_in_chapter:
        slots["衔接"] = "\n\n".join(done_in_chapter)
    slots.update(extra)
    return _attempt_loop(ctx, spec, slots)


def _attempt_loop(ctx: RunContext, spec: SectionSpec, slots: Mapping[str, str]) -> str:
    model = MODELS[ctx.job["writer"]]
    start = _first_attempt(ctx, spec.key)
    body: str | None = None
    problems: list[str] = []
    expanded = False
    for attempt in range(start, start + MAX_ATTEMPTS):
        if body is None:
            ctx.event(
                "写作",
                f"{model.label} 开始 {spec.key} {spec.heading} 第 {attempt} 稿"
                f"（第 {spec.chapter} 章会话，"
                f"{len(spec.units) or 1} 个单元，目标约 {spec.target or '—'} 字）",
                ag=ag.step_started(
                    ag.SECTION + spec.key,
                    heading=spec.heading,
                    chapter=spec.chapter,
                    draft=attempt,
                    units=len(spec.units) or 1,
                    target=spec.target,
                ),
            )
            body, receipt = draft(ctx, spec, attempt, slots)
            touched = [WHOLE]
        else:
            body, receipt, touched = revise(ctx, spec, attempt, body, problems)
        problems = check_section(ctx.work, spec, body, ctx.config.writing)
        advice = _advice(ctx, spec, body)
        _log_attempt(
            ctx,
            spec,
            attempt,
            {"body": body, "receipt": receipt, "model": model.model_id, "problems": problems,
             "advice": advice, "rewrote": touched},
        )  # fmt: skip
        if not problems and advice and not expanded and attempt < start + MAX_ATTEMPTS - 1:
            expanded = True
            problems = [advice]
            ctx.event(
                "篇幅",
                f"{spec.key} 约 {text.prose_han(body)} 字，目标约 {spec.target} 字，按建议扩写一次",
                ag=_checked(spec, attempt, body, "expand", []),
            )
            continue
        if not problems:
            return _accept(ctx, spec, body, {"receipt": receipt, "attempt": attempt})
        ctx.event(
            "退改",
            f"{spec.key} 第 {attempt} 稿退回",
            "\n".join(problems),
            ag=_checked(spec, attempt, body, "returned", problems),
        )
    return _release(ctx, spec, attempt, body, receipt)


def _release(ctx: RunContext, spec: SectionSpec, attempt: int, body: str, receipt: Any) -> str:
    """多稿仍有问题时按初稿放行：删掉不宜进成品的句子，其余问题记进机制层，不让整轮失败。

    初稿要体现的是逻辑而不是完美；剩下的结构问题（缺图、缺表等）留给用户意见和修改轮。
    """
    cleaned, removed = scrub(ctx.work, body)
    left = check_section(ctx.work, spec, cleaned, ctx.config.writing)
    ctx.event(
        "放行",
        f"{spec.key} 第 {attempt} 稿后按初稿放行"
        + (f"，删去 {len(removed)} 处不宜进成品的句子" if removed else ""),
        "\n".join(left),
        ag=_checked(spec, attempt, cleaned, "released", left),
    )
    return _accept(ctx, spec, cleaned,
                   {"receipt": receipt, "attempt": attempt, "released_with": left,
                    "removed": removed})  # fmt: skip


def _checked(
    spec: SectionSpec, attempt: int, body: str, outcome: str, problems: list[str]
) -> dict[str, Any]:
    """一稿逐节检查的结论（expand：篇幅不足按建议扩写；returned：有阻断问题退回）。"""
    return ag.custom(
        "section.checked",
        {
            "section": spec.key,
            "draft": attempt,
            "outcome": outcome,
            "han": text.prose_han(body),
            "target": spec.target,
            "problems": [p[:200] for p in problems[:5]],
        },
    )


_EXCERPT_CHARS = 600


def _excerpt(body: str) -> str:
    """定稿正文开头一段（去掉标题、表格和图位标记），给看板的小节面板。"""
    lines = [
        line
        for line in body.splitlines()
        if line.strip() and not line.startswith(("#", "|", "[", "!"))
    ]
    return "\n".join(lines)[:_EXCERPT_CHARS]


def _accept(ctx: RunContext, spec: SectionSpec, body: str, record: dict[str, Any]) -> str:
    han = text.prose_han(body)
    write_json(
        ctx.logs / f"section-{spec.key}.json",
        {"body": body, **record, "han": han, "target": spec.target},
    )
    note = f"（篇幅达成 {han / spec.target:.0%}）" if spec.target else ""
    ctx.event(
        "写作",
        f"{spec.key} 已通过逐节检查{note}",
        ag=ag.step_finished(
            ag.SECTION + spec.key,
            draft=record.get("attempt"),
            han=han,
            target=spec.target,
            excerpt=_excerpt(body),
        ),
    )
    return body


def supplement(ctx: RunContext, spec: SectionSpec, body: str, add: int, reason: str) -> str:
    """档位下限补写：在本节已有内容上扩写约 add 字。补写稿过不了逐节检查就保留原稿。"""
    attempt = _first_attempt(ctx, spec.key)
    han = text.prose_han(body)
    head = (
        f"补写 ## {spec.heading}。{reason}本节现约 {han} 字，请扩写到约 {han + add} 字："
        "标题结构保持不变：不新增、不删除、不改写任何标题；"
        "在现有各段落和单元里补充具体对象、判据、责任方、产物和异常处置，每个单元至少写两段；"
        "不重复已有内容，不凑字，不编资料里没有的数字。"
        "返回完整小节（含 ## 标题和原有表格、图位标记，原样保留）。"
    )
    ctx.event("补写", f"{spec.key} {spec.heading} 补写约 {add} 字",
              ag=ag.custom("section.draft", {"section": spec.key, "draft": attempt,
                                             "rewrite": [WHOLE], "supplement": add}))  # fmt: skip
    raw, receipt = _ask(ctx, spec, attempt, {messages.HEAD: head})
    longer = text.clean(raw, spec.heading, spec.titles)
    problems = check_section(ctx.work, spec, longer, ctx.config.writing)
    model = MODELS[ctx.job["writer"]].model_id
    _log_attempt(ctx, spec, attempt, {"body": longer, "receipt": receipt, "problems": problems,
                                      "supplement": add, "model": model, "advice": None,
                                      "rewrote": [WHOLE]})  # fmt: skip
    if problems or text.prose_han(longer) <= han:
        ctx.event("补写", f"{spec.key} 补写稿未通过检查或没有变长，保留原稿", "\n".join(problems))
        return body
    return _accept(ctx, spec, longer, {"receipt": receipt, "attempt": attempt, "supplement": add})
