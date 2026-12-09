"""多章售前方案的流水线：校验输入 → 建项目 → 取材 → 规划 → 两批写作 → 配图 → 装配发布 → 学经验。"""

from __future__ import annotations

import concurrent.futures
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from presales.agents import library, planner, writer
from presales.agents.context import FINANCE_KIND, EventFn, RunContext, SectionSpec
from presales.agents.prompts import WRITER_SYSTEM
from presales.config import AppConfig
from presales.domain import length as length_rules
from presales.domain import messages
from presales.domain import plan as plan_rules
from presales.domain import run_events as ag
from presales.domain.evidence import SectionEvidence, compile_sections
from presales.domain.scenario import FINANCIAL_FIELDS, MODEL_DEFAULTS, stated_values
from presales.figures import images, placement
from presales.finance import report
from presales.gates import minimums
from presales.llm import openviking
from presales.publish import assemble
from presales.runtime import harness, opencode, sessions
from presales.scenario import edits as edit_rules
from presales.scenario import outline as outlines
from presales.scenario import retrieval, template
from presales.settings import Settings, StorageKind
from presales.storage.files import read_json, write_json
from presales.storage.lessons_store import LessonsStore
from presales.storage.object_store import S3ObjectStore

FIELDS = FINANCIAL_FIELDS
_CAPTION_MAX, _PROMPT_MAX = 64, 2600
_RESOURCE_ROWS, _RESOURCE_CELL_MAX = (1, 12), 120
PLANNER_SESSIONS = 1


class InvalidPayloadError(ValueError):
    """提交的情景不完整或超出范围。"""


class OutlineReviewError(RuntimeError):
    """打开了大纲确认闸：规划已存进写作检查点，停下等用户确认（不配图、不写正文）。"""

    status = "outline_review"
    message = "大纲待确认：看过大纲后，同意或写下修改意见再开写。"


class EditReviewError(OutlineReviewError):
    """改稿轮拟好了修改单：停下等用户确认（勾掉不想改的项），确认后才改。"""

    status = "edit_review"
    message = "修改单待确认：看过要改的节，勾掉不想改的项后确认，才开始改稿。"


def outline_pending(job: Mapping[str, Any]) -> bool:
    """这一轮是否还要停下等用户确认大纲。"""
    return bool(job.get("outline_gate")) and not job.get("outline_confirmed")


@dataclass(frozen=True)
class Paths:
    """流水线用到的目录：Harness 快照、篇幅标尺、图片缓存、经验库。"""

    engine: Path
    ruler: Path
    image_cache: images.CacheLike
    lessons: Path


def paths_from(settings: Settings) -> Paths:
    """从运行配置取流水线用到的目录。"""
    remote = S3ObjectStore.from_settings(settings) if settings.storage is StorageKind.S3 else None
    return Paths(
        settings.vendor_harness_dir,
        settings.length_ruler,
        images.ImageCache(settings.image_cache_dir, remote),
        settings.lessons_path,
    )


def _check_financial(financial: dict) -> None:
    if set(financial) - FIELDS.keys() or FIELDS.keys() - financial.keys() - MODEL_DEFAULTS.keys():
        raise InvalidPayloadError("请填写完整的试算参数。")
    for key, value in financial.items():
        low, high = FIELDS[key]
        if type(value) not in (int, float) or not low <= value <= high:
            raise InvalidPayloadError(f"{key}超出试算范围。")
    if not isinstance(financial["系统折旧年限"], int):
        raise InvalidPayloadError("折旧期须为整年。")
    if "测算期" in financial and type(financial["测算期"]) is not int:
        raise InvalidPayloadError("测算期须为整年。")


def _check_images(found: Any, slots: set[str]) -> None:
    if not isinstance(found, dict) or set(found) != slots:
        raise InvalidPayloadError("请填写站区、架构与试点流程三个图位。")
    for row in found.values():
        ok = isinstance(row, dict) and all(
            isinstance(row.get(k), str) and 1 <= len(row[k].strip()) <= n
            for k, n in (("caption", _CAPTION_MAX), ("prompt", _PROMPT_MAX))
        )
        if not ok or re.search(r"[\[\]|\r\n]", row["caption"]):
            raise InvalidPayloadError("图题与豆包提示词格式无效。")


def _check_resources(resources: Any) -> None:
    def is_cell(cell: Any) -> bool:
        return (
            isinstance(cell, str)
            and 1 <= len(cell.strip()) <= _RESOURCE_CELL_MAX
            and not re.search(r"[|\r\n]", cell)
        )

    ok = (
        isinstance(resources, list)
        and _RESOURCE_ROWS[0] <= len(resources) <= _RESOURCE_ROWS[1]
        and all(
            isinstance(row, list) and len(row) == 3 and all(map(is_cell, row)) for row in resources
        )  # noqa: PLR2004
    )
    if not ok:
        raise InvalidPayloadError("测算资源须提供名称、规模口径与确认依据。")


def figure_mode(value: Any) -> str:
    """校验配图模式；空值取默认。"""
    if value in (None, ""):
        return images.DEFAULT_MODE
    if value not in images.MODES:
        raise InvalidPayloadError("配图模式须为 cache-first、cache-only、generate 或 placeholder。")
    return value


def validate_payload(payload: Mapping[str, Any], config: AppConfig) -> dict[str, Any]:
    """校验情景里的技术图位、资源表、篇幅与配图模式（老情景还有测算参数），返回规整后的字段。

    新运行不带测算参数：大纲定了测算项之后由测算取参代理从资料里取。录制回放和老情景
    仍带五个固定参数，照旧校验，走原来的移峰测算。

    Raises:
        InvalidPayloadError: 不完整或超出范围（篇幅越界时是 InvalidTargetError）。
    """
    checked = {
        "images": payload.get("images"),
        "resources": payload.get("resources"),
    }
    _check_images(checked["images"], set(config.figures.technical_slots))
    _check_resources(checked["resources"])
    result = {
        **checked,
        **_size(payload, config),
        "figure_mode": figure_mode(payload.get("figure_mode")),
        "outline_gate": _check_flag(payload.get("outline_gate"), "outline_gate"),
    }
    if payload.get("financial") is None:
        return result
    return {"financial": _legacy_financial(payload), **result}


def _legacy_financial(payload: Mapping[str, Any]) -> dict[str, Any]:
    """老情景的五个固定测算参数（录制回放用）。"""
    financial = payload.get("financial")
    if not isinstance(financial, dict):
        raise InvalidPayloadError("测算参数格式不对。")
    financial = dict(financial)
    for name in MODEL_DEFAULTS.keys() - financial.keys():
        candidates = stated_values(name, str(payload.get("brief", "")))
        if len(candidates) > 1:
            raise InvalidPayloadError(f"交底中的{name}有多个取值，请在测算参数中指定。")
        if candidates:
            value = candidates.pop()
            financial[name] = int(value) if value.is_integer() else value
    _check_financial(financial)
    return financial


def _size(payload: Mapping[str, Any], config: AppConfig) -> dict[str, Any]:
    """档位与篇幅目标：没给篇幅就按档位取。越界报成提交错误（接口回 400）。"""
    try:
        tier = length_rules.validate_tier(payload.get("tier"))
        length = payload.get("length") or length_rules.tier_target(tier, config.length)
        return {
            "tier": tier,
            "length": length_rules.validate_target(length, config.length),
            "length_given": bool(payload.get("length")),
        }
    except length_rules.InvalidTargetError as error:
        raise InvalidPayloadError(str(error)) from error


def _check_flag(value: Any, name: str) -> bool:
    if value in (None, False, True):
        return bool(value)
    raise InvalidPayloadError(f"{name} 须为 true 或 false。")


LEGACY_OWNERS = {k: k for k in ("11", "21", "22", "31", "32", "41")}
"""加“图位”之前建的项目：图位号就是节号。"""


def figure_owners(work: Path) -> dict[str, str]:
    """图位 → 放在哪一节（建项目时按大纲算好，存在项目配置里）。"""
    config = read_json(work / "project/配置/项目配置.json")
    return dict(config.get("图位") or LEGACY_OWNERS)


def finance_chapter(work: Path) -> str | None:
    """测算章章号；没有测算章是 None。"""
    config = read_json(work / "project/配置/项目配置.json")
    return next((k[-1] for k, c in sorted(config["章节"].items()) if c.get("测算章")), None)


def _declare_figures(outline: Path, owned: set[str]) -> None:
    """大纲里预声明每节的图表数：有固定图位的节 1 图 1 表，其余 0 图 1 表。"""
    number = ""
    lines = []
    for line in outline.read_text().splitlines():
        match = re.match(r"### (\d+)\.(\d+) ", line)
        if match:
            number = match[1] + match[2]
        if line.startswith("图表："):
            line = "图表：" + ("1 图 1 表" if number in owned else "0 图 1 表")
        lines.append(line)
    outline.write_text("\n".join(lines) + "\n")


def setup_project(
    work: Path,
    job: Mapping[str, Any],
    engine: Path,
    chapters: Sequence[Any] = template.CHAPTERS,
    calc: Mapping[str, Any] | None = None,
) -> tuple[dict, dict]:
    """按大纲建项目并跑完 p0 至 p3a，返回 (项目配置, 锁定载荷)。calc 见 template.prepare。"""
    project_config, locked = template.prepare(work, job, engine, chapters, calc)
    project = work / "project"
    for folder in ("素材库/AI生图", "中间件/模型包", "中间件/已审"):
        (project / folder).mkdir(exist_ok=True, parents=True)
    write_json(work / "figure-jobs.json", job["images"])
    write_json(work / "figure-policy.json", {"mode": job.get("figure_mode", images.DEFAULT_MODE)})
    _declare_figures(project / "预处理/大纲.md", set(figure_owners(work).values()))
    if locked:
        report.register_locked(work)
    for name, args in (
        ("harness_run.py", ("run", "p0")),
        ("harness_run.py", ("run", "p1")),
        ("figure_plan.py", ()),
        ("harness_run.py", ("run", "p2")),
        ("harness_run.py", ("run", "p3a")),
    ):
        harness.run_gate(work, name, *args)
    return project_config, locked


@dataclass(frozen=True)
class SectionMaterial:
    """一节写作前备好的材料：模板行、认可稿结构画像、写法提炼卡、召回登记。"""

    unit: tuple[Any, ...]
    profile: dict[str, Any]
    card: str
    retrieval: dict[str, Any]


def collect_materials(
    work: Path, chapters: Sequence[Any] = template.CHAPTERS
) -> dict[str, SectionMaterial]:
    """为每节召回写法样板、取认可稿结构画像。"""
    materials = {}
    owned = set(outlines.figure_owners(chapters).values())
    for i, (_, units) in enumerate(chapters, 1):
        for j, unit in enumerate(units, 1):
            key = f"{i}{j}"
            name, ref, kind, _ = unit
            card, found = retrieval.asset_card(work, key, name, ref, kind, figure=key in owned)
            materials[key] = SectionMaterial(unit, template.case_profile(work, ref), card, found)
    write_json(work / "logs/retrieval.json", {k: v.retrieval for k, v in materials.items()})
    return materials


def _unit_sizes(
    work: Path, materials: Mapping[str, SectionMaterial], config: AppConfig
) -> dict[str, int]:
    sizes = {}
    for key, material in materials.items():
        if material.unit[2] == FINANCE_KIND:
            continue
        card = work / "project/中间件/retrieval_log" / f"{key}.md"
        text = card.read_text() if card.is_file() else None
        sizes[key] = length_rules.unit_size_from_card(text, config.length)
    return sizes


def _section_spec(
    key: str,
    material: SectionMaterial,
    value: plan_rules.Plan,
    budget: plan_rules.UnitBudget,
    figures: int,
) -> SectionSpec:
    heading, _, kind, scope = material.unit
    narrative = key in budget.sizes
    return SectionSpec(
        key=key,
        heading=heading,
        kind=kind,
        scope=scope,
        profile=material.profile,
        card=material.card,
        target=(
            length_rules.section_target(
                len(value["单元"][key]), budget.sizes[key], budget.rules.lead_chars
            )
            if narrative
            else None
        ),
        units=tuple(plan_rules.units_of(value, key)) if narrative else (),
        figures=figures,
    )


def _figure_need(
    ctx: RunContext, floor: int, value: plan_rules.Plan, budget: plan_rules.UnitBudget
) -> dict[str, int]:
    owners = figure_owners(ctx.work)
    fixed = len(owners)
    technical = {owners[s] for s in ctx.config.figures.technical_slots}
    alloc = {k: len(value["单元"][k]) for k in budget.sizes}
    extra = budget.min_inline_figures
    if ctx.job.get("tier_planned") in minimums.MINIMUMS and extra > sum(alloc.values()):
        # 大纲的单元装不下档位要的图：能放几张放几张，缺口留给发布实测记录，不让整轮失败
        ctx.event("配图", f"单元只容纳 {sum(alloc.values())} 张插图，档位要 {extra} 张；"
                  "按能放的规划，缺口记入实测")  # fmt: skip
        extra = sum(alloc.values())
    need = length_rules.figure_plan(extra, alloc, technical)
    ctx.event(
        "配图",
        f"图下限 {floor} 张（固定 {fixed} 张），"
        f"各节需自行插图：{'、'.join(f'{k}×{n}' for k, n in need.items() if n) or '无'}",
        ag=ag.custom("figures.planned", {"floor": floor, "fixed": fixed, "need": need}),
    )
    write_json(ctx.logs / "figure-floor.json", {"floor": floor, "fixed": fixed, "need": need})
    return need


def write_waves(
    ctx: RunContext,
    materials: Mapping[str, SectionMaterial],
    ruler: Mapping[str, Any],
    *,
    review: bool = False,
) -> dict[str, str]:
    """先规划分工与篇幅，再分两批写：第一批写各章第一节，第二批带着第一批的摘要卡写各章其余小节。

    review 为真（大纲确认闸）：规划存进写作检查点后抛 OutlineReviewError，一节也不写。
    """
    sections = {key: m.unit for key, m in materials.items()}
    headings = {key: u[0] for key, u in sections.items()}
    target = ctx.job.get("length") or ctx.config.length.default_target
    figure_rules = ctx.config.figures
    floor = length_rules.figure_floor(target, ruler, figure_rules)
    tier = ctx.job.get("tier_planned")
    if tier in minimums.MINIMUMS:  # 规划的图不少于档位的有效图下限（详版 25 张），与发布实测同口径
        floor = max(floor, minimums.MINIMUMS[tier][2])
    budget = plan_rules.UnitBudget(
        target,
        _unit_sizes(ctx.work, materials, ctx.config),
        ctx.config.length,
        min_inline_figures=floor - len(figure_owners(ctx.work)),
    )
    resume = _resume_waves(ctx)
    if resume:
        ctx.event("规划", "复用检查点里的规划", ag=ag.custom("plan.reused", {}))
    value = resume["plan"] if resume else planner.make_plan(ctx, sections, budget)
    if review:
        # 存成“还没写任何一批”的检查点：确认后续跑直接从第一批写起，不再规划
        _save_waves(ctx, value, ({}, {}), [])
        ctx.event("大纲", "大纲待确认：确认或提意见后才开始写作和配图")
        raise OutlineReviewError("大纲待确认")
    evidence = _section_evidence(ctx, value, headings, resume)
    need = _figure_need(ctx, floor, value, budget)
    changes = _edit_items(ctx)
    waves: dict[int, list[str]] = {}
    if changes is not None:  # 改稿轮：不改的节第 0 批直接复用，要改的节按依赖分批
        waves = edit_rules.edit_waves(list(materials), list(changes.values()))
    else:
        for key in materials:
            waves.setdefault(int(key[1:]), []).append(key)
    # 分工定了、复用哪些批次也定了（检查点和会话已核对）：这是本次写作尝试的起点
    ctx.event(
        "分工",
        "；".join(f"第 {o} 批 {len(keys)} 节" for o, keys in sorted(waves.items())),
        ag=ag.custom(
            "work.planned",
            {
                "waves": {str(o): keys for o, keys in sorted(waves.items())},
                "headings": headings,
                "resumed": resume is not None,
                "reused_waves": list(resume["waves_done"]) if resume else [],
            },
        ),  # fmt: skip
    )
    bodies: dict[str, str] = dict(resume["bodies"]) if resume else {}
    cards: dict[str, dict[str, Any]] = dict(resume["cards"]) if resume else {}
    finished_waves: list[int] = list(resume["waves_done"]) if resume else []
    chapters = len({key[0] for key in materials})
    with concurrent.futures.ThreadPoolExecutor(max_workers=chapters) as pool:
        for order in sorted(waves):
            if order in finished_waves:
                continue
            jobs = {}
            for key in waves[order]:
                spec = _section_spec(key, materials[key], value, budget, need.get(key, 0))
                done = [bodies[k] for k in sorted(bodies) if k[0] == key[0] and k != key]
                others = [cards[k] for k in sorted(cards) if k[0] != key[0]]
                # 全部事实都看得到之后，分工也给完整版：每个要点由哪节主述、哪些节指回
                extra = {"分工": plan_rules.division(value, key, headings)}
                if key in evidence:
                    extra["小节事实"] = evidence[key].text
                asks = plan_rules.assigned(value, key, ctx.requirements or [])
                if asks:
                    extra["小节事实"] = (
                        extra.get("小节事实", "")
                        + "\n\n本节须落实的客户要求（逐条写到，写清具体数字和做法，不要泛化）：\n"
                        + "\n".join(f"- {a}" for a in asks)
                    ).strip()
                if others:
                    extra["定稿摘要"] = plan_rules.board_text(others)
                if changes is not None and key in changes:
                    extra[messages.HEAD] = _edit_head(ctx, key, headings[key], changes[key])
                jobs[key] = pool.submit(writer.write_section, ctx, spec, done, extra)
            for key, future in jobs.items():
                bodies[key] = future.result()
                cards[key] = plan_rules.card(key, headings[key], bodies[key], value)
            planner.save_cards(ctx.work, cards)
            finished_waves.append(order)
            _save_waves(ctx, value, (bodies, cards), finished_waves, complete=order == max(waves))
            # 检查点写成之后才算这一批完成：此前崩溃，续跑会重写这一批
            ctx.event(
                "状态板",
                f"第 {order} 批 {len(jobs)} 节定稿，摘要卡与检查点已保存",
                ag=ag.custom("wave.done", {"wave": order, "sections": list(jobs)}),
            )
    specs = {
        key: _section_spec(key, materials[key], value, budget, need.get(key, 0))
        for key in materials
    }
    if changes is None:  # 改稿轮不补写：没勾选的节一字不动
        _supplement(
            ctx, specs, bodies,
            lambda: _save_waves(ctx, value, (bodies, cards), finished_waves, complete=True),
        )  # fmt: skip
    return bodies


SUPPLEMENT_SHARE = 0.6
"""一节最多补写到原篇幅的 1.6 倍：再多就是凑字。"""


def _supplement(
    ctx: RunContext,
    specs: Mapping[str, SectionSpec],
    bodies: dict[str, str],
    save: Callable[[], None],
) -> bool:
    """档位下限核对：正文字不到下限时先找原因，再补写最薄的几节一次。不降档。

    原因按节列出：哪些节离自己的目标最远（规划给的篇幅没写满）。补写挑这些节，
    每节最多补到原篇幅的 1.6 倍；资料撑不起的部分不硬凑，交给发布时的实测记录。

    Returns:
        有没有改动正文（改了要重存检查点）。
    """
    tier = ctx.job.get("tier_planned")
    if tier not in minimums.MINIMUMS:
        return False  # 录制回放、老运行：没有档位
    floor = minimums.MINIMUMS[tier][0]
    need = int(floor * minimums.MARGIN)
    counts = {key: minimums.markdown_chars(body) for key, body in bodies.items()}
    total = sum(counts.values())
    log = ctx.logs / "minimums.json"
    if log.is_file() and read_json(log).get("补写"):
        return False  # 续跑：这一轮已经补写过，不再补第二次
    record: dict[str, Any] = {"档位": tier, "正文字下限": floor, "写作后估算": total, "补写": []}
    if total >= need:
        write_json(log, record)
        ctx.event("下限", f"{tier}正文约 {total} 字，达到下限 {floor} 字")
        return False
    narrative = [k for k in bodies if specs[k].target and not specs[k].is_finance]
    # 原因：规划给的篇幅没写满的节，按写满程度从低到高
    thin = sorted(narrative, key=lambda k: counts[k] / (specs[k].target or 1))
    record["原因"] = [
        {"节": k, "标题": specs[k].heading, "实写": counts[k], "目标": specs[k].target}
        for k in thin
        if counts[k] < (specs[k].target or 0)
    ] or [{"说明": "各节都写满了规划篇幅：规划给的总篇幅低于档位下限"}]
    gap = need - total
    chosen: list[tuple[str, int]] = []
    for key in thin:
        if gap <= 0:
            break
        add = min(gap, max(200, int(counts[key] * SUPPLEMENT_SHARE)))
        chosen.append((key, add))
        gap -= add
    ctx.event(
        "下限",
        f"{tier}正文约 {total} 字，低于下限 {floor} 字；补写 {len(chosen)} 节："
        + "、".join(f"{k}（+{a}）" for k, a in chosen),
        "\n".join(str(r) for r in record["原因"][:8]),
    )
    reason = f"全文正文需达到{tier}下限约 {floor} 字，目前约 {total} 字。"
    # 同一章的节共用一个写作会话：同章逐节补，不同章并行（同一会话并发发消息会失败）
    by_chapter: dict[str, list[tuple[str, int]]] = {}
    for key, add in chosen:
        by_chapter.setdefault(specs[key].chapter, []).append((key, add))

    def one_chapter(rows: list[tuple[str, int]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, add in rows:
            try:
                out[key] = writer.supplement(ctx, specs[key], bodies[key], add, reason)
            except Exception as error:  # noqa: BLE001 - 交给下面统一记成失败、保留原稿
                out[key] = error
        return out

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(by_chapter))) as pool:
        results: dict[str, Any] = {}
        for done in pool.map(one_chapter, by_chapter.values()):
            results.update(done)
        for key, _ in chosen:
            before = counts[key]
            failed = results[key]
            if isinstance(failed, Exception):  # 补写失败（超时、预算等）就保留原稿
                ctx.event("下限", f"{key} 补写没成功，保留原稿", str(failed)[:200])
                record["补写"].append({"节": key, "补写前": before, "失败": str(failed)[:200]})
                continue
            bodies[key] = results[key]
            counts[key] = minimums.markdown_chars(bodies[key])
            record["补写"].append({"节": key, "补写前": before, "补写后": counts[key]})
    record["补写后估算"] = sum(counts.values())
    save()  # 先存补写后的正文，再记“已补写”：两次写入之间崩溃，续跑会再补一次而不是交旧稿
    write_json(log, record)
    ctx.event("下限", f"补写后正文约 {record['补写后估算']} 字（下限 {floor} 字）")
    return True


def _section_evidence(
    ctx: RunContext, plan: plan_rules.Plan, headings: Mapping[str, str], resume: dict | None
) -> dict[str, SectionEvidence]:
    if ctx.evidence is None:
        return {}
    topics = {
        key: heading
        + "。"
        + "。".join(point["内容"] for point in plan["要点"] if point["主述"] == key)
        + "。"
        + "。".join(plan["各节"][key]["须展开"])
        for key, heading in headings.items()
    }
    where = {"finance": finance_chapter(ctx.work), "resource": figure_owners(ctx.work)["11"]}
    if ctx.library is not None:
        records = compile_sections(
            ctx.evidence, topics, library=ctx.library.writer_brief(), **where
        )
    else:
        records = compile_sections(ctx.evidence, topics, ctx.customer_text, **where)
    contents = {key: record.model_dump() for key, record in records.items()}
    path = ctx.logs / "section-context.json"
    if resume and path.is_file() and read_json(path) != contents:
        raise RuntimeError("小节事实清单与续跑检查点不一致。")
    write_json(path, contents)
    ctx.event(
        "上下文",
        f"{len(ctx.evidence.facts)} 条事实按证据编号分发到 {len(records)} 节。",
        ag=ag.custom(
            "context.routed",
            {
                "facts": len(ctx.evidence.facts),
                "sections": {
                    k: {
                        "facts": len(r.fact_ids),
                        "shared_chars": len(r.shared_text),
                        "focus_chars": len(r.text),
                    }
                    for k, r in records.items()
                },
                "customer_text": bool(ctx.customer_text),
            },
        ),
    )
    return records


def _edit_items(ctx: RunContext) -> dict[str, dict[str, Any]] | None:
    """改稿轮确认后要改的节（节号 → 改动）；不是改稿轮返回 None。"""
    path = ctx.work / edit_rules.EDITS
    if not ctx.job.get("edit") or not path.is_file():
        return None
    return {item["节"]: item for item in read_json(path)["改动"]}


def _edit_head(ctx: RunContext, key: str, heading: str, item: Mapping[str, Any]) -> str:
    """改稿的写作指令：定点修订带上原稿，只改要求涉及的地方；重写、新写按要求写整节。"""
    base = ctx.logs / f"section-{key}.base.json"
    if item["动作"] == "定点修订" and base.is_file():
        return (
            f"按用户意见修订：## {heading}\n修改要求：{item['要求']}\n\n"
            "在下面的原稿上只改修改要求涉及的句子、表格或数字，其余句子、标题、表格和图位标记原样保留，"
            "返回完整小节。\n\n原稿：\n" + read_json(base)["body"]
        )
    verb = "重写" if item["动作"] == "重写本节" else "撰写"
    return f"现在{verb}：## {heading}\n按用户意见，要求：{item['要求']}"


WAVE_CHECKPOINT = "logs/checkpoint-waves.json"


def _save_waves(
    ctx: RunContext,
    value: Mapping[str, Any],
    written: tuple[dict[str, str], dict[str, dict[str, Any]]],
    done: list[int],
    *,
    complete: bool = False,
) -> None:
    """每批定稿后保存。最后一批完成后，续跑可直接复用正文与插图提示词。

    存的是续写下一批所需的全部状态：规划、已定稿正文与摘要卡、会话编号、已发过的一次性槽位、
    注入的经验原文，以及每个会话此刻的消息条数（续跑时用来判断会话是否干净）。
    """
    bodies, cards = written
    pool = ctx.sessions
    write_json(
        ctx.work / WAVE_CHECKPOINT,
        {
            "plan": value,
            "bodies": bodies,
            "cards": cards,
            "waves_done": done,
            "sessions": dict(pool.sessions),
            "sent": {k: sorted(v) for k, v in pool.sent.items()},
            "messages": {} if complete else pool.message_counts(),
            "complete": complete,
            "lessons_text": ctx.lessons_text,
        },
    )
    next_step = "续跑直接继续配图" if complete else "续跑可从下一批接着写"
    ctx.event("检查点", f"已完成第 {', '.join(map(str, done))} 批，{next_step}")


def _resume_waves(ctx: RunContext) -> dict[str, Any] | None:
    """读写作检查点。会话里多出检查点之后的消息（上次死在半截）就丢弃，整段重写。

    这样续写时模型看到的上下文与一口气写完完全相同；不干净时宁可多花一遍，也不带着半截对话写。
    """
    path = ctx.work / WAVE_CHECKPOINT
    if not path.is_file():
        return None
    saved = read_json(path)
    pool = ctx.sessions
    pool.sessions = dict(saved["sessions"])
    pool.sent = {k: set(v) for k, v in saved["sent"].items()}
    if not saved.get("complete") and pool.message_counts() != saved["messages"]:
        pool.sessions, pool.sent = {}, {}
        path.unlink()
        ctx.event("检查点", "会话里有检查点之后的半截对话，丢弃检查点，写作阶段整段重写")
        return None
    ctx.lessons_text = saved["lessons_text"]
    ctx.event("检查点", f"从检查点续写：跳过第 {', '.join(map(str, saved['waves_done']))} 批")
    return saved


AGENTS = {
    "writer": opencode.AgentSpec("按任务资料撰写指定章节，只返回正文 Markdown。", WRITER_SYSTEM),
    "planner": opencode.AgentSpec("统稿规划：分配要点到主述小节。", plan_rules.PLANNER_SYSTEM),
    "librarian": opencode.AgentSpec("整理客户资料包的摘要与概览。", library.LIBRARIAN_SYSTEM),
}
WRITER_READ_STEPS = 12
"""写作代理翻资料库时的最多步数（每读一次文件算一步，最后一步写正文）。"""


def agents(*, use_library: bool, viking: bool = False) -> dict[str, opencode.AgentSpec]:
    """这一轮的代理：用资料库时写作代理可以只读 资料库/；用 OpenViking 时只能用它的只读检索工具。"""
    writer = AGENTS["writer"]
    if viking:
        reader = opencode.AgentSpec(writer.description, writer.system, WRITER_READ_STEPS,
                                    tools=tuple(openviking.tool_names()))  # fmt: skip
        return {**AGENTS, "writer": reader}
    if not use_library:
        return AGENTS
    reader = opencode.AgentSpec(writer.description, writer.system, WRITER_READ_STEPS,
                                reads=library.FOLDER)  # fmt: skip
    return {**AGENTS, "writer": reader}


def inject_lessons(ctx: RunContext, store: LessonsStore) -> None:
    """本轮开始时读一次往次经验，各节看到的经验一致。"""
    text, keys = store.slot_text()
    ctx.lessons_text = text
    write_json(ctx.logs / "lessons-injected.json", {"keys": keys, "text": text})
    if keys:
        ctx.event("经验", f"向写作会话注入 {len(keys)} 条往次经验")


@dataclass(frozen=True)
class LiveRuntime:
    """真实运行需要的东西：OpenCode 可执行文件与模型路由。"""

    binary: Path
    route: opencode.ModelRoute
    image_generator: Callable[[str], tuple[bytes, dict[str, Any]]] | None = None


@dataclass(frozen=True)
class Prepared:
    """建项目与取材的结果。"""

    project_config: dict[str, Any]
    locked: dict[str, Any]
    materials: dict[str, SectionMaterial]


def prepare(  # noqa: PLR0913
    work: Path,
    job: Mapping[str, Any],
    event: EventFn,
    engine: Path,
    chapters: Sequence[Any] = template.CHAPTERS,
    calc: Mapping[str, Any] | None = None,
) -> Prepared:
    """按大纲建项目、跑前置闸门、为每节取材。"""
    event("建档", "启动多章售前流程。", ag=ag.step_started(ag.MATERIAL))
    project_config, locked = setup_project(work, job, engine, chapters, calc)
    record = project_config.get("测算")
    if record:
        counted = "、".join(r["名称"] for r in record["计入"]) or "无"
        event(
            "测算",
            f"测算计入 {counted}；未计入 {len(record['未计入'])} 项，待补参数 "
            f"{len(record['待补'])} 个"
            + ("" if record["完整"] else "；必要成本缺数据，不出净收益"),
        )
    materials = collect_materials(work, chapters)
    total = sum(m.retrieval["样板数"] for m in materials.values())
    event(
        "取材",
        f"为 {len(materials)} 节召回 {total} 条写法样板",
        ag=ag.step_finished(ag.MATERIAL, sections=len(materials), samples=total),
    )
    return Prepared(project_config, locked, materials)


def _align_technical(ctx: RunContext, slots: Sequence[str], sections: Mapping[str, str]) -> None:
    """技术图的画面描述原是建项目时定的；所在小节定稿后按正文改写，图与正文讲同一套结构。"""
    jobs = read_json(ctx.work / "figure-jobs.json")
    owners = figure_owners(ctx.work)
    for slot in slots:
        job, body = jobs.get(slot), sections.get(owners.get(slot, ""))
        if not job or not body:
            continue
        brief = planner.figure_brief(ctx, slot, job["caption"], job["prompt"], body)
        if brief:
            jobs[slot] = {**job, "prompt": placement.IMAGE_STYLE + brief + placement.IMAGE_TAIL,
                          "idea": job["prompt"]}  # fmt: skip
    write_json(ctx.work / "figure-jobs.json", jobs)


@dataclass
class Written:
    """写作阶段的产出：写作完成时的正文快照、要插图的正文、全部图片登记。"""

    snapshot: dict[str, str]
    sections: dict[str, str]
    figures: dict[str, dict[str, Any]]


def write_all(ctx: RunContext, store: LessonsStore, paths: Paths, prepared: Prepared) -> Written:
    """注入经验 → 技术图位与两批写作并行 → 插图（就地把标记换成图片行）。"""
    inject_lessons(ctx, store)
    ruler = read_json(paths.ruler)
    if outline_pending(ctx.job):
        write_waves(ctx, prepared.materials, ruler, review=True)
    slots = sorted(ctx.config.figures.technical_slots)
    ctx.event(
        "配图",
        f"技术图 {len(slots)} 张在所在小节定稿后按正文生成",
        ag=ag.custom("figures.declared", {"kind": "technical",
                                          "slots": [{"slot": s} for s in slots]}),
    )  # fmt: skip
    sections = write_waves(ctx, prepared.materials, ruler)
    _align_technical(ctx, slots, sections)
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(slots))) as pool:
        technical = {
            slot: pool.submit(
                placement.render_technical,
                ctx.work,
                slot,
                ctx.event,
                paths.image_cache,
                generator=ctx.image_generator,
            )
            for slot in slots
        }
        planned = read_json(ctx.logs / "figure-floor.json")["need"]
        snapshot = dict(sections)
        inline = placement.render_marked(
            ctx.work,
            sections,
            ctx.event,
            paths.image_cache,
            generator=ctx.image_generator,
            need=planned,
            extra=ctx.config.figures.inline_extra,
        )
        figures = {key: future.result() for key, future in technical.items()}
    figures.update(inline)
    opened = len([s for s in ctx.sessions.sessions.values() if s])
    ctx.event("会话", f"模型会话 {opened} 个（上限 {ctx.sessions.cap}，含规划 1 个）")
    return Written(snapshot, sections, figures)


def publish_all(ctx: RunContext, prepared: Prepared, written: Written) -> dict[str, Any]:
    """装配四章、跑写后钩子与 Harness 出件，交付 Word。"""
    parts = assemble.Assembly(
        prepared.project_config, prepared.locked, written.sections, written.figures
    )
    approved = assemble.finalize(ctx.work, ctx.job, parts)
    return assemble.publish(ctx.work, prepared.project_config, approved, written.figures, ctx.event)


def learn(store: LessonsStore, work: Path, event: EventFn) -> None:
    """本轮结束后从退改里学习经验。"""
    learned = store.learn_from_run(work, work.parent.name)
    if not learned.get("跳过"):
        event(
            "经验",
            f"从本轮退改学习：命中 {learned['命中']} 类，新增 {learned['新增']}，"
            f"恢复 {learned['恢复']}，降级 {learned['降级']}",
        )


def execute(
    work: Path,
    job: Mapping[str, Any],
    event: EventFn,
    config: AppConfig,
    deps: tuple[Paths, LiveRuntime],
) -> dict[str, Any]:
    """真实跑完整一轮（会调用模型 API），返回发布结果（Word 文件名等）。"""
    paths, live = deps
    prepared = prepare(work, job, event, paths.engine)
    store = LessonsStore(paths.lessons, config.lessons)
    config_path = opencode.write_config(work, live.route, job["writer"], AGENTS)
    env = opencode.server_env(work, config_path, live.route)
    cap = outlines.MAX_CHAPTERS + PLANNER_SESSIONS
    with opencode.OpencodeServer(live.binary, work, env) as server:
        pool = sessions.ChapterSessions(server, work, sessions.Ledger(work), cap, config.context)
        ctx = RunContext(
            work, job, event, pool, config, paths.engine, image_generator=live.image_generator
        )
        result = publish_all(ctx, prepared, write_all(ctx, store, paths, prepared))
    learn(store, work, event)
    return result
