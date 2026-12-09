"""装配与发布：画测算图、把图放进正文、拼测算章、落盘四章、跑写后钩子与 Harness 出件，交付 Word。"""

from __future__ import annotations

import hashlib
import importlib
import re
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from presales.domain import run_events
from presales.domain.text import insert_blocks
from presales.finance import charts, report
from presales.gates import minimums
from presales.gates.sections import scrub
from presales.runtime import harness, harness_hooks
from presales.scenario import template
from presales.scenario.retrieval import FIGURE_SLOTS
from presales.storage.files import read_json, write_json

EventFn = Callable[..., None]
NUMERIC_SLOTS = ("31", "32", "41")
LEGACY_OWNERS = {k: k for k in ("11", "21", "22", *NUMERIC_SLOTS)}
_CHART_LEAD = "稳定年运营现金支出按项目自用口径单独列示"
_STAGING_MANIFEST = Path("中间件/待发布/最近装配.json")
_DRAWING_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
_TABLE_CAPTION = re.compile(r"\[TABLE:[^\]\r\n]+\]", re.I)
_TRAILING_CAPTION = re.compile(
    r"(?m)^(?P<rows>(?:[ \t]*\|[^\r\n]*\n)+)(?:[ \t]*\n)*"
    r"[ \t]*(?P<caption>\[TABLE:[^\]\r\n]+\])[ \t]*$",
    re.I,
)
_RELEASE_STEPS = (
    ("harness_run.py", ("run", "p3")),
    ("release.py", ("--stage-only",)),
    ("harness_run.py", ("run", "p4")),
    ("harness_run.py", ("run", "p5")),
)


class PublishError(RuntimeError):
    """装配或发布失败。"""


@dataclass
class Assembly:
    """装配需要的全部材料。sections、figures 会被就地补充。"""

    project_config: Mapping[str, Any]
    locked: Mapping[str, Any]
    sections: dict[str, str]
    figures: dict[str, dict[str, Any]]

    @property
    def owners(self) -> dict[str, str]:
        """图位 → 放在哪一节（项目配置里的“图位”；旧项目图位号就是节号）。"""
        return dict(self.project_config.get("图位") or LEGACY_OWNERS)

    @property
    def finance(self) -> str | None:
        """测算章章号；没有测算章是 None。"""
        chapters = self.project_config["章节"]
        return next((k[-1] for k, c in sorted(chapters.items()) if c.get("测算章")), None)


def _place_numeric_charts(work: Path, parts: Assembly) -> list[dict[str, Any]]:
    names = {key: FIGURE_SLOTS[key][1] for key in NUMERIC_SLOTS}
    scenarios = charts.create(work, dict(parts.locked), names)
    write_json(work / "logs/locked-scenarios.json", scenarios)
    for key, filename in names.items():
        parts.figures[key] = {
            "filename": filename,
            "caption": FIGURE_SLOTS[key][2],
            "model": "Harness 锁定测算引擎",
        }
    return scenarios


def _place_figures(work: Path, parts: Assembly) -> None:
    assets = work / "project/素材库/AI生图"
    owners = parts.owners
    for key, fig in parts.figures.items():
        fig["source"] = str((assets / fig["filename"]).relative_to(work))
        if key == "31" or fig.get("inline"):
            continue
        section = owners.get(key, key)
        line = f"[IMAGE_ASSET: 素材库/AI生图/{fig['filename']} | {fig['caption']}]"
        parts.sections[section] = insert_blocks(
            parts.sections[section], "", f"{fig['caption']}如下图所示。\n{line}"
        )


def _finance_chapter(work: Path, parts: Assembly, resources: Any) -> str:
    first, second = (f"{parts.finance}1", f"{parts.finance}2")
    params, cash_table = report.numeric_material(parts.locked, template.cost_fragments(work))
    with_cash = insert_blocks(parts.sections[second], cash_table, "")
    assembled = report.compose(parts.sections[first], with_cash, params, parts.locked, resources)
    fig = parts.figures["31"]
    insertion = (
        "稳定年毛收益、固定支出和净现金流的关系如下图所示。\n"
        f"[IMAGE_ASSET: 素材库/AI生图/{fig['filename']} | {fig['caption']}]\n\n"
        "净现金流用于观察稳定年的运营净额，建设支出在投资年度单列。\n\n"
    )
    if _CHART_LEAD not in assembled:
        raise PublishError("无法定位测算图位。")
    return assembled.replace(_CHART_LEAD, insertion + _CHART_LEAD, 1)


def move_trailing_table_captions(body: str) -> str:
    """将紧随无表题表格的表题移到表前，保留已配对的表题和原表内容。"""

    def move(match: re.Match[str]) -> str:
        before = body[: match.start()].rstrip().splitlines()
        after = body[match.end() :].lstrip()
        if (before and _TABLE_CAPTION.fullmatch(before[-1].strip())) or after.startswith("|"):
            return match[0]
        return f"{match['caption']}\n{match['rows'].rstrip()}"

    return _TRAILING_CAPTION.sub(move, body)


_STRAY = re.compile(r"^[\s\]\[)(）（.。,，;；:：、]*$")


def _cells(row: str) -> list[str]:
    inner = row.strip()
    inner = inner[1:] if inner.startswith("|") else inner
    inner = inner[:-1] if inner.endswith("|") else inner
    return [c.strip() for c in inner.split("|")]


def repair_tables(body: str) -> str:
    """让每个表格的各行列数和表头一致（模型偶尔多写一个“]”之类，Word 装配会因此崩溃）。

    多出的单元格只有标点就丢掉；有内容就并进最后一格，不丢字；少的补空格。
    """
    lines = body.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            out.append(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].lstrip().startswith("|"):
            j += 1
        block = lines[i:j]
        width = len(_cells(block[0]))
        for row in block:
            cells = _cells(row)
            if len(cells) == width:
                out.append(row)  # 列数对的行原样保留
                continue
            if len(cells) > width:
                extra = [c for c in cells[width:] if not _STRAY.match(c)]
                cells = cells[:width]
                if extra:
                    cells[-1] = "；".join([cells[-1], *extra]).strip("；")
            elif len(cells) < width:
                cells += [""] * (width - len(cells))
            out.append("| " + " | ".join(cells) + " |" if not set("".join(cells)) <= set("-: ")
                       else "|" + "|".join(c or "---" for c in cells) + "|")  # fmt: skip
        i = j
    return "\n".join(out)


def finalize(
    work: Path, job: Mapping[str, Any], parts: Assembly, event: EventFn | None = None
) -> dict[str, dict[str, str]]:
    """画测算图、放图、拼测算章，把各章候选稿写进 中间件/已审。没有测算章时只放技术图和插图。

    Returns:
        已审清单：章号 → {"draft": 草稿文件名}。
    """
    if parts.finance is None:
        _place_figures(work, parts)
        return _approve(work, parts, None)
    record = parts.project_config.get("测算")
    if record is not None:
        return _approve(work, parts, _planned_finance(work, parts, record, event))
    if event is not None:
        slots = [{"slot": k, "caption": FIGURE_SLOTS[k][2]} for k in NUMERIC_SLOTS]
        event(
            "测算图",
            f"绘制测算图 {len(slots)} 张",
            ag=run_events.custom("figures.declared", {"kind": "calc", "slots": slots}),
        )
    scenarios = _place_numeric_charts(work, parts)
    for key in NUMERIC_SLOTS if event is not None else ():
        event("测算图", f"{key} 由锁定测算引擎绘制",
              ag=run_events.custom("figure", {"slot": key, "kind": "calc",
                                              "caption": FIGURE_SLOTS[key][2]}))  # fmt: skip
    _place_figures(work, parts)
    low = min(row["净现值万元"] for row in scenarios)
    high = max(row["净现值万元"] for row in scenarios)
    parts.sections[parts.owners["41"]] += (
        f"\n\n迁移电量或价差分别变动 20% 时，试算净现值区间为 {low:.2f} 至 {high:.2f} 万元。"
        "尽调应分别锁定生产班次可调电量及适用价差，再据此复核资金承诺。"
    )
    return _approve(work, parts, _finance_chapter(work, parts, job["resources"]))


def _planned_finance(
    work: Path, parts: Assembly, record: Mapping[str, Any], event: EventFn | None
) -> str:
    """AI 测算项规划的测算章：按记录画图、放图，按披露档拼章。"""
    planned = list(record["图"])
    names = {key: FIGURE_SLOTS[key][1] for key in planned}
    if event is not None and planned:
        slots = [{"slot": k, "caption": record["图题"][k]} for k in planned]
        declared = run_events.custom("figures.declared", {"kind": "calc", "slots": slots})
        event("测算图", f"绘制测算图 {len(slots)} 张", ag=declared)
    scenarios = charts.create_planned(work, dict(parts.locked), names, dict(record))
    write_json(work / "logs/locked-scenarios.json", scenarios)
    for key in planned:
        parts.figures[key] = {
            "filename": names[key],
            "caption": record["图题"][key],
            "model": "Harness 锁定测算引擎",
        }
        if event is not None:
            event("测算图", f"{key} 由锁定测算引擎绘制",
                  ag=run_events.custom("figure", {"slot": key, "kind": "calc",
                                                  "caption": record["图题"][key]}))  # fmt: skip
    _place_figures(work, parts)
    if scenarios:
        low = min(row["净现值万元"] for row in scenarios)
        high = max(row["净现值万元"] for row in scenarios)
        names_text = "或".join(dict.fromkeys(row["变量"] for row in scenarios))
        parts.sections[parts.owners["41"]] += (
            f"\n\n{names_text}分别变动 20% 时，试算净现值区间为 {low:.2f} 至 {high:.2f} 万元。"
            "尽调应优先核定这几个参数，再据此复核资金承诺。"
        )
    chart = ""
    if "31" in planned:
        chart = (
            f"{record['图题']['31']}如下图所示。\n"
            f"[IMAGE_ASSET: 素材库/AI生图/{names['31']} | {record['图题']['31']}]\n\n"
            "蓝色为收益项，橙色为成本项，各项金额与下表一致。"
        )
    first, second = (f"{parts.finance}1", f"{parts.finance}2")
    return report.compose_planned(
        parts.sections[first], parts.sections[second], parts.locked, record,
        template.cost_fragments(work), chart,
    )  # fmt: skip


def _approve(work: Path, parts: Assembly, finance_text: str | None) -> dict[str, dict[str, str]]:
    """把各章候选稿写进 中间件/已审，返回已审清单。"""
    project = work / "project"
    approved = {}
    for key, chapter in sorted(parts.project_config["章节"].items()):
        i = int(key)
        draft = chapter["draft"]
        if chapter.get("测算章") and finance_text is not None:
            body = finance_text
        else:
            # 大纲定的节数：按节序拼（节号 = 章号 + 节序，过渡期最多 9 章 9 节）
            keys = sorted((k for k in parts.sections if k[0] == str(i)), key=lambda k: int(k[1:]))
            body = "\n\n".join(parts.sections[k] for k in keys)
        (project / "中间件/已审" / draft).write_text(
            repair_tables(move_trailing_table_captions(body)).strip() + "\n"
        )
        approved[key] = {"draft": draft}
    write_json(work / "approved.json", approved)
    write_json(work / "logs/figures.json", parts.figures)
    return approved


def _commit_chapters(work: Path, approved: Mapping[str, Mapping[str, str]], event: EventFn) -> None:
    project = work / "project"
    for ack in ("逐块撰写", "收益测算"):
        (project / "配置" / f".skill_ack_{ack}").touch()
    event("Hook", f"{len(approved)} 章依次过写后检查",
          ag=run_events.custom("gates.declared", {"chapters": list(approved)}))  # fmt: skip
    for key in approved:
        if harness_hooks.chapter_checked(work, key):
            released = harness_hooks.release_reason(work, key)
            value = {"chapter": key, "passed": True, "reused": True}
            if released is not None:
                value.update(outcome="released", reason=released[-200:])
            reused = run_events.custom("gate.chapter", value)
            event("Hook", f"第 {key} 章上次已过写后检查，复用", ag=reused)
            continue
        event(
            "Hook",
            f"第 {key} 章写后检查开始",
            ag=run_events.custom("gate.chapter", {"chapter": key, "phase": "started"}),
        )
        outcome = _check_chapter(work, key)
        if outcome["outcome"] == "passed":
            passed = run_events.custom("gate.chapter", {"chapter": key, "passed": True})
            event("Hook", f"第 {key} 章写后检查通过（五个原有钩子）", ag=passed)
            continue
        removed = outcome.get("removed") or []
        reason = outcome.get("reason") or ""
        note = f"，删去 {len(removed)} 处不宜进成品的句子" if removed else ""
        event("放行", f"第 {key} 章写后检查未通过，按初稿放行{note}", reason[-3300:],
              ag=run_events.custom("gate.chapter", {"chapter": key, "passed": True,
                                                    "outcome": outcome["outcome"],
                                                    "reason": reason[-200:],
                                                    "removed": len(removed)}))  # fmt: skip


def _check_chapter(work: Path, key: str) -> dict[str, Any]:
    """过一章写后钩子。沿用写作闸的三种结论：

    - 检查通过（passed）；
    - 按初稿放行（cleaned / released）：先删掉不宜进成品的句子再查一次，通过记 cleaned；
      仍不通过就照现稿落盘，未通过的原因写进回执，不让整轮失败（初稿要的是逻辑）；
    - 仍被阻断：章节不在已审清单或文件写不进去，这是装配本身坏了，抛 PublishError。
    """
    try:
        harness_hooks.commit_chapter(work, key)
        return {"outcome": "passed"}
    except harness_hooks.HookBlockedError as error:
        first = str(error)
    try:
        draft, candidate = harness_hooks.chapter_paths(work, key)
    except harness_hooks.HookBlockedError as error:
        raise PublishError(f"第{key}章写后 Hook 未放行：{error}") from error
    original = candidate.read_text()
    cleaned, removed = scrub(work, original)
    if removed:
        candidate.write_text(cleaned + "\n")
        try:
            harness_hooks.commit_chapter(work, key)
            return {"outcome": "cleaned", "reason": first, "removed": removed}
        except harness_hooks.HookBlockedError as error:
            first = str(error)
    harness_hooks.release_chapter(work, key, first)
    return {"outcome": "released", "reason": first, "removed": removed}


def _write_provenance(
    work: Path, approved: Mapping[str, Mapping[str, str]], figures: Mapping[str, Mapping[str, Any]]
) -> None:
    project = work / "project"
    sys.path.insert(0, str(work / "lib/scripts"))
    fingerprint = importlib.import_module("gen_image").草稿指纹
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    owners = read_json(project / "配置/项目配置.json").get("图位") or LEGACY_OWNERS
    provenance = {}
    for key, fig in figures.items():
        draft = approved["0" + owners.get(key, key)[0]]["draft"]
        provenance[fig["filename"]] = {
            "图名": fig["caption"],
            "描述": fig["caption"],
            "草稿": draft,
            "草稿指纹": fingerprint((project / "草稿" / draft).read_text()),
            "范式": fig.get("范式") or FIGURE_SLOTS[key][0],
            "回填时间": now,
            "产出方式": fig["model"],
            "sha256": hashlib.sha256((work / fig["source"]).read_bytes()).hexdigest(),
        }
    write_json(project / "素材库/AI生图/生成留痕.json", provenance)


def _check_word_figures(word: Path, floor: int, event: EventFn | None = None) -> int:
    """核 Word 正文实际嵌入的图数。

    给了 event（新流程，有档位）：图数不到规划下限只记一笔，照原档交付，缺口由档位实测记录；
    一张图都没有才当装配坏了拦下。没给（老运行）：不到下限就拦下。
    """
    try:
        with ZipFile(word) as archive:
            document = ElementTree.fromstring(archive.read("word/document.xml"))  # noqa: S314
    except (OSError, BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise PublishError("无法核验 Word 正文中的实际插图数量。") from error
    count = sum(bool(node.get(_EMBED)) for node in document.iter(f"{{{_DRAWING_NS}}}blip"))
    if count < floor and (event is None or count == 0):
        raise PublishError(f"需要插图：Word 正文实际嵌入 {count} 张，图下限为 {floor} 张。")
    if count < floor and event is not None:
        event("配图", f"Word 实际嵌入 {count} 张图，低于规划的 {floor} 张；照原档交付并记入实测")
    return count


def _step_name(args: tuple[str, ...]) -> str:
    return args[-1].lstrip("-")


def publish(  # noqa: PLR0913
    work: Path,
    project_config: Mapping[str, Any],
    approved: Mapping[str, Mapping[str, str]],
    figures: Mapping[str, Mapping[str, Any]],
    event: EventFn,
    tier: str | None = None,
) -> dict[str, Any]:
    """落盘四章（五个写后钩子）、登记配图留痕、收尾预检、Harness 出件，把 Word 放进 交付/。

    给了档位就在暂存 Word 上实测三项下限（正文字、页数、有效图），结果记进
    logs/minimums.json 和返回值。不达标不降档：照原档交付，缺口和原因留在运行记录里。

    Raises:
        PublishError: 钩子没放行或没有生成 Word。
    """
    _commit_chapters(work, approved, event)
    event("检查", "登记配图留痕、收尾预检",
          ag=run_events.custom("publish.check", {"phase": "started"}))  # fmt: skip
    _write_provenance(work, approved, figures)
    harness.run_gate(work, "check_figure_provenance.py")
    harness_hooks.closeout(work)
    event(
        "检查", "配图留痕与收尾预检通过", ag=run_events.custom("publish.check", {"phase": "done"})
    )
    steps = [_step_name(args) for _, args in _RELEASE_STEPS]
    event("发布", f"出件 {len(steps)} 步：{'、'.join(steps)}",
          ag=run_events.custom("publish.planned", {"steps": steps}))  # fmt: skip
    floor = read_json(work / "logs/figure-floor.json")["floor"]
    lenient = event if tier in minimums.MINIMUMS else None  # 有档位：图不够不拦，照原档交付
    measured: dict[str, Any] | None = None
    project = work / "project"
    manifest = project / _STAGING_MANIFEST
    for script, args in _RELEASE_STEPS:
        if args == ("--stage-only",):
            manifest.unlink(missing_ok=True)
        event(
            "发布",
            f"{_step_name(args)} 开始",
            ag=run_events.custom("publish.step", {"step": _step_name(args), "phase": "started"}),
        )
        ran = harness.run_gate(work, script, *args)
        if args == ("--stage-only",):
            if not manifest.is_file():
                raise PublishError("装配未生成 Word 暂存清单。")
            _check_word_figures(project / read_json(manifest)["docx"], floor, lenient)
            if tier in minimums.MINIMUMS:
                measured = _measure(work, project / read_json(manifest)["docx"], tier, event)
        event(
            "发布",
            f"{args[-1]} 已完成，退出码 {ran.returncode}",
            ag=run_events.custom(
                "publish.step",
                {"step": _step_name(args), "phase": "done", "exit": ran.returncode},
            ),  # fmt: skip
        )
    output = work / "project/输出" / project_config["单文件输出名"]
    if not output.is_file():
        raise PublishError("发布未生成 Word。")
    count = _check_word_figures(output, floor, lenient)
    # 交付物是 Word：放到运行目录顶层的 交付/，与中间件、评分、诊断分开。
    deliver = work.parent / "交付"
    deliver.mkdir(exist_ok=True)
    shutil.copy2(output, deliver / output.name)
    # “Word 可下载”由调用方在写好下载所需的文件名之后再宣布
    result: dict[str, Any] = {
        "filename": output.name,
        "material_path": "workspace",
        "figure_count": count,
    }
    if measured is not None:
        result["minimums"] = {
            k: measured[k] for k in ("档位", "实测", "缺口", "达标", "页数未核实")
        }
    if tier:
        result["tier_delivered"] = tier  # 不降档：交付档位就是规划档位
    return result


def _measure(work: Path, word: Path, tier: str, event: EventFn) -> dict[str, Any]:
    """暂存 Word 实测三项下限，和写作阶段的补写记录合在一起存档。"""
    measured = minimums.record(minimums.measure(word), tier)
    log = work / "logs/minimums.json"
    earlier = read_json(log) if log.is_file() else {}
    write_json(log, {**earlier, "暂存Word": measured})
    reasons = earlier.get("原因") or []
    detail = "\n".join(str(r) for r in reasons[:8])
    if measured["实测"]["render_error"]:
        detail = f"页数未核实：{measured['实测']['render_error']}\n" + detail
    event("下限", minimums.summary(measured), detail,
          ag=run_events.custom("minimums", {"tier": tier, "passed": measured["达标"],
                                            "gaps": measured["缺口"]}))  # fmt: skip
    return measured
