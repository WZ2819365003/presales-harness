"""方案大纲：AI 按档位在骨架上搭的章节结构，以及校验、存取、回落到四章模板。

过渡期约束（重构计划第 5 版第五节第二步解耦后放开）：
- 测算章固定为第 3 章，原样沿用模板的两节（测算边界、现金流），标题不改——引擎按章名找测算章；
- 第 1 章至少 1 节、第 2 章至少 2 节、第 4 章存在——技术图位 11/21/22 和敏感性结论 41 还是固定的；
- 最多 9 章、每章最多 9 节——节号仍是“章号 + 节序”两位数，看板、续跑、上下文都按它走。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from presales.scenario.template import CHAPTERS

Unit = tuple[str, str, int, str]
"""一节：(标题, 认可稿锚点切片, 块型, 写作范围)。"""
Chapter = tuple[str, tuple[Unit, ...]]

FINANCE_INDEX = 2
"""测算章在第几章（从 0 数）：过渡期固定第 3 章。"""
MAX_CHAPTERS = 9
MAX_SECTIONS = 9
MIN_SECTIONS = {0: 1, 1: 2}
"""非测算章的最少节数（按出现顺序从 0 数）：第 1 章 ≥1 节、第 2 章 ≥2 节（技术图位 11、21、22）。"""
MIN_OTHER_CHAPTERS = 3
"""除测算章外至少 3 章：测算章后面要有第 4 章（敏感性结论写在 41）。"""

KINDS: dict[str, tuple[int, str]] = {
    "背景": (1, "0003"),
    "现状": (2, "0015"),
    "需求": (3, "0017"),
    "技术": (4, "0007"),
    "能力": (5, "0021"),
    "架构": (6, "0020"),
    "部署": (8, "0009"),
    "验证": (9, "0025"),
    "实施": (10, "0027"),
    "建议": (12, "0039"),
}
"""块型名 → (块型编号, 认可稿里同块型的锚点切片)。写法样板按块型召回。"""
KIND_HINTS = {
    "背景": "行业态势、政策环境、项目由来",
    "现状": "资源、用能、设施现状与问题",
    "需求": "建设需求、目标与验收口径",
    "技术": "技术路线与选型理由",
    "能力": "一项具体业务能力怎么实现（聚合、调度、交易等）",
    "架构": "总体架构、分层与闭环",
    "部署": "部署、协同、接口",
    "验证": "试点、验证、效果评估",
    "实施": "实施阶段、计划、风险与处置",
    "建议": "结论、投资建议、推进条件",
}

SKELETONS: dict[str, str] = {
    "简版": "给领导决策用，2 级标题，每节给结论加 2–3 条支撑。典型 4–5 章：项目背景与必要性、"
    "现状与需求、方案概要、（测算章）、建议与下一步。每章 1–2 节。",
    "中版": "推进沟通用，3 级标题，每节写到现状→做法→关键指标。典型 5–7 章：项目背景、"
    "资源与用能现状、建设需求、总体方案、（测算章）、实施计划、风险与建议。每章 2–3 节。",
    "详版": "深入技术交流用，3–4 级标题，每节写到依据（标准、案例、出处）和实施要点。典型 7–9 章："
    "项目背景与政策、现状与问题、需求与目标、技术路线、总体架构与能力建设、（测算章）、"
    "部署与实施计划、运营模式、风险与对策。每章 2–4 节。",
}
"""三份档位骨架：只写典型章和用途，不分业务。AI 以此为起点增删、改名、调顺序。"""

GRADES = ("简版", "中版", "详版")
DEFAULT_GRADE = "中版"
SAVED = "logs/outline.json"
PREVIOUS = "logs/outline.previous.json"


@dataclass(frozen=True)
class Outline:
    """一份大纲：档位（AI 实际规划的）、选档理由、章节、来源（ai / 模板）。"""

    tier: str
    reason: str
    chapters: tuple[Chapter, ...]
    source: str

    def sections(self) -> dict[str, Unit]:
        """节号（章号 + 节序）→ 节。"""
        return {
            f"{i}{j}": unit
            for i, (_, units) in enumerate(self.chapters, 1)
            for j, unit in enumerate(units, 1)
        }


def _clean(text: str) -> str:
    """标题会进文件名：去掉路径和文件名里不能用的字符。"""
    return re.sub(r'[\\/:*?"<>|\n\r\t]+', "", text).strip()[:40]


def template_outline(tier: str = DEFAULT_GRADE, reason: str = "沿用四章模板") -> Outline:
    """回落用：原来的四章模板（录制回放、AI 大纲连续不合格时用）。"""
    return Outline(tier if tier in GRADES else DEFAULT_GRADE, reason, CHAPTERS, "模板")


def finance_chapter() -> Chapter:
    """过渡期固定不变的测算章。"""
    return CHAPTERS[FINANCE_INDEX]


def from_reply(data: Any, requested: str) -> tuple[Outline | None, list[str]]:
    """把大纲代理的 JSON 变成大纲，并插入固定的测算章。不合格时返回 (None, 问题清单)。

    Args:
        data: 解析后的 JSON：{"档位", "理由", "章": [{"标题", "节": [{"标题", "块型", "范围"}]}]}。
        requested: 用户选的档位（auto 时由 AI 定）。
    """
    errors: list[str] = []
    if not isinstance(data, Mapping):
        return None, ["要输出一个 JSON 对象。"]
    tier = str(data.get("档位") or "")
    if requested != "auto":
        tier = requested
    elif tier not in GRADES:
        errors.append(f"档位须为 {'、'.join(GRADES)} 之一。")
    chapters_in = data.get("章")
    if not isinstance(chapters_in, list):
        return None, [*errors, "“章”须为列表。"]
    if not MIN_OTHER_CHAPTERS <= len(chapters_in) <= MAX_CHAPTERS - 1:
        errors.append(
            f"除测算章外须有 {MIN_OTHER_CHAPTERS}–{MAX_CHAPTERS - 1} 章，"
            f"现在 {len(chapters_in)} 章。"
        )
    chapters: list[Chapter] = []
    seen: set[str] = set()
    for i, chapter in enumerate(chapters_in):
        title = _clean(str(chapter.get("标题") or "")) if isinstance(chapter, Mapping) else ""
        units_in = chapter.get("节") if isinstance(chapter, Mapping) else None
        if not title or not isinstance(units_in, list):
            errors.append(f"第 {i + 1} 章缺标题或“节”列表。")
            continue
        if title in seen or title == finance_chapter()[0]:
            errors.append(f"章标题“{title}”重复或与测算章同名。")
        seen.add(title)
        low = MIN_SECTIONS.get(i, 1)
        if not low <= len(units_in) <= MAX_SECTIONS:
            errors.append(f"“{title}”须有 {low}–{MAX_SECTIONS} 节，现在 {len(units_in)} 节。")
        units = []
        for unit in units_in:
            unit_title = _clean(str(unit.get("标题") or "")) if isinstance(unit, Mapping) else ""
            kind = str(unit.get("块型") or "") if isinstance(unit, Mapping) else ""
            scope = str(unit.get("范围") or "").strip() if isinstance(unit, Mapping) else ""
            if not unit_title or kind not in KINDS or not scope:
                errors.append(f"“{title}”下有一节缺标题、范围，或块型不在 {'、'.join(KINDS)} 中。")
                continue
            number, ref = KINDS[kind]
            units.append((unit_title, ref, number, scope))
        chapters.append((title, tuple(units)))
    if errors:
        return None, errors
    chapters.insert(FINANCE_INDEX, finance_chapter())
    reason = str(data.get("理由") or "").strip() or "按用户所选档位"
    return Outline(tier, reason, tuple(chapters), "ai"), []


def to_json(outline: Outline) -> dict[str, Any]:
    """存盘格式。"""
    return {
        "档位": outline.tier,
        "理由": outline.reason,
        "来源": outline.source,
        "章": [
            {"标题": title, "节": [list(unit) for unit in units]}
            for title, units in outline.chapters
        ],
    }


def from_json(data: Mapping[str, Any]) -> Outline:
    """读回存盘格式。"""
    chapters = tuple(
        (str(c["标题"]), tuple((str(u[0]), str(u[1]), int(u[2]), str(u[3])) for u in c["节"]))
        for c in data["章"]
    )
    return Outline(str(data["档位"]), str(data["理由"]), chapters, str(data["来源"]))


def save(work: Path, outline: Outline) -> None:
    """存到 logs/outline.json，续跑复用。"""
    path = work / SAVED
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(to_json(outline), ensure_ascii=False, indent=1))


def load(work: Path, name: str = SAVED) -> Outline | None:
    """读存好的大纲；没有就是 None。"""
    path = work / name
    return from_json(json.loads(path.read_text())) if path.is_file() else None


def prompt(brief: str, requested: str, requirements: Sequence[str]) -> str:
    """给大纲代理的任务：按档位骨架搭大纲（测算章由程序固定插入，不用写）。"""
    if requested == "auto":
        grade = (
            "档位由你按客户资料、目标受众、项目阶段和方案用途选一个（简版 / 中版 / 详版），"
            f"判断不了就选{DEFAULT_GRADE}；资料明显撑不起详版时选中版。三档骨架：\n"
            + "\n".join(f"- {name}：{text}" for name, text in SKELETONS.items())
        )
    else:
        grade = f"档位已定为{requested}。骨架：{SKELETONS[requested]}"
    kinds = "\n".join(f"- {name}：{hint}" for name, hint in KIND_HINTS.items())
    asks = "\n".join(f"- {a}" for a in requirements[:40]) or "（无单列要求）"
    return f"""为这份售前方案搭大纲。只输出 JSON，不要解释。

{grade}

以骨架为起点，按本项目的实际情况增删章节、改名、调顺序，标题要贴合本项目，不要套话。
规则：
- “成本与收益测算”一章由程序固定插在第 3 章，你**不要**写它；你写的是其余各章，按最终顺序排列。
- 除测算章外 {MIN_OTHER_CHAPTERS}–{MAX_CHAPTERS - 1} 章；第 1 章至少 1 节，第 2 章至少 2 节，
  每章最多 {MAX_SECTIONS} 节。
- 第 1 章第 1 节会拿到资源与现状类事实，适合写现状或背景。
- 每节给“块型”（只能从下表选）和“范围”（一句话：这节写什么、写到什么程度）。
块型：
{kinds}

客户要求（每条都要有地方写）：
{asks}

交底：
{brief[:12000]}

输出格式：
{{"档位": "中版", "理由": "一句话：为什么是这个档位",
 "章": [{{"标题": "…", "节": [{{"标题": "…", "块型": "现状", "范围": "…"}}]}}]}}"""


def revision(work: Path, feedback: str | None) -> str | None:
    """有大纲意见、且上一版大纲还在时，给大纲代理的修改要求。"""
    previous = load(work, PREVIOUS)
    if not feedback or previous is None:
        return None
    return (
        "下面是上一版大纲（JSON，含程序插入的测算章，输出时去掉测算章）和用户的意见。"
        "按意见修改，意见没提到的部分保持不变；意见里改了档位就按新档位。\n\n上一版大纲：\n"
        + json.dumps(to_json(previous), ensure_ascii=False)
        + "\n\n用户意见：\n"
        + feedback
    )
