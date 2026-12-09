"""方案大纲：AI 按档位在骨架上搭的章节结构，以及校验、存取、回落到四章模板。

- 测算章由 AI 决定放在第几章、要不要；章内两节（测算边界、现金流）和章名由程序固定——
  引擎按章名找测算章，测算正文由引擎的锁定结果拼出。
- 三张技术图（现状接入、总体架构、推进流程）按块型落到最合适的节；测算图跟着测算章走。
- 最多 9 章、每章最多 9 节：节号仍是“章号 + 节序”两位数，看板、续跑、上下文都按它走。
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
"""四章模板里测算章的位置（从 0 数）。"""
FINANCE_MARK = "测算章"
"""AI 在“章”列表里放 {"测算章": true} 表示测算章的位置；不放就是不要测算章。"""
MAX_CHAPTERS = 9
MAX_SECTIONS = 9
MIN_OTHER_CHAPTERS = 2
"""除测算章外至少 2 章。"""
TECHNICAL_KINDS = {
    "11": (2, 1, 3),
    "21": (6, 5, 4),
    "22": (10, 9, 8),
}
"""技术图位 → 优先落到哪些块型的节（按先后）：现状接入图、总体架构图、推进流程图。"""
FINANCE_FIGURES = ("31", "32", "41")
"""测算图：收益汇总、累计现金流、敏感性。31 嵌在测算章正文里，32 放测算章第二节；
41（敏感性图和结论句）放测算章之后第一个“建议”块的节，没有就放下一章第一节，再没有放测算章第二节。"""
ADVICE_KIND = 12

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
    "需求": "建设需求、目标与验收要求",
    "技术": "技术路线与选型理由",
    "能力": "一项具体业务能力怎么实现（聚合、调度、交易等）",
    "架构": "总体架构、分层与业务流程",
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

JUDGEMENTS = ("启用", "不启用", "缺参数")
GRADES = ("简版", "中版", "详版")
DEFAULT_GRADE = "中版"
SAVED = "logs/outline.json"
PREVIOUS = "logs/outline.previous.json"


@dataclass(frozen=True)
class Outline:
    """一份大纲：档位（AI 实际规划的）、选档理由、章节、来源（ai / 模板）、测算项规划。

    测算项规划每行：{"项": 建议项 id 或 AI 新增项名称, "判断": 启用/不启用/缺参数, "理由",
    "新增": 是否 AI 新增, "类": 收益/成本/投资（新增项才有）}。没有测算章时为空。
    """

    tier: str
    reason: str
    chapters: tuple[Chapter, ...]
    source: str
    calc: tuple[dict[str, Any], ...] = ()

    def enabled(self) -> list[str]:
        """启用的建议项 id（不含 AI 新增项）。"""
        return [r["项"] for r in self.calc if r["判断"] == "启用" and not r.get("新增")]

    def added(self) -> list[dict[str, Any]]:
        """启用的 AI 新增项想法（公式和参数在取参时补）。"""
        return [r for r in self.calc if r["判断"] == "启用" and r.get("新增")]

    def sections(self) -> dict[str, Unit]:
        """节号（章号 + 节序）→ 节。"""
        return {
            f"{i}{j}": unit
            for i, (_, units) in enumerate(self.chapters, 1)
            for j, unit in enumerate(units, 1)
        }


def clean_title(text: str) -> str:
    """标题会进文件名：去掉路径和文件名里不能用的字符（改稿调结构也用它）。"""
    return _clean(text)


def _clean(text: str) -> str:
    """标题会进文件名：去掉路径和文件名里不能用的字符。"""
    return re.sub(r'[\\/:*?"<>|\n\r\t]+', "", text).strip()[:40]


def template_outline(tier: str = DEFAULT_GRADE, reason: str = "沿用四章模板") -> Outline:
    """回落用：原来的四章模板（录制回放、AI 大纲连续不合格时用）。"""
    return Outline(tier if tier in GRADES else DEFAULT_GRADE, reason, CHAPTERS, "模板")


def finance_chapter() -> Chapter:
    """测算章：章名和两节固定（引擎按章名找它，正文由锁定结果拼出）。"""
    return CHAPTERS[FINANCE_INDEX]


def finance_number(chapters: Sequence[Chapter]) -> str | None:
    """测算章的章号（"1"–"9"）；没有测算章是 None。"""
    title = finance_chapter()[0]
    return next((str(i) for i, (t, _) in enumerate(chapters, 1) if t == title), None)


def figure_owners(chapters: Sequence[Chapter]) -> dict[str, str]:
    """图位 → 放在哪一节。

    技术图按块型找节，找不到就用还没放图的非测算节（先放前面的章）；测算图跟着测算章。
    四章模板得到的正好是原来的 11/21/22/31/32/41。
    """
    kinds = {
        f"{i}{j}": unit[2]
        for i, (_, units) in enumerate(chapters, 1)
        for j, unit in enumerate(units, 1)
    }
    finance = finance_number(chapters)
    free = [k for k in kinds if k[0] != finance]
    owners: dict[str, str] = {}
    for slot, wanted in TECHNICAL_KINDS.items():
        taken = set(owners.values())
        match = [k for kind in wanted for k in free if kinds[k] == kind and k not in taken]
        rest = [k for k in free if k not in taken] or free
        owners[slot] = (match or rest)[0]
    if finance:
        later = [k for k in kinds if k[0] > finance]
        advice = [k for k in later if kinds[k] == ADVICE_KIND]
        sensitivity = (advice or later or [f"{finance}2"])[0]
        owners.update({"31": f"{finance}1", "32": f"{finance}2", "41": sensitivity})
    return owners


def from_reply(
    data: Any, requested: str, known: Mapping[str, Sequence[str]] | None = None
) -> tuple[Outline | None, list[str]]:
    """把大纲代理的 JSON 变成大纲，测算章占位换成固定的测算章。不合格时返回 (None, 问题清单)。

    Args:
        data: 解析后的 JSON：{"档位", "理由", "章": [{"标题", "节": [{"标题", "块型", "范围"}]}
            或 {"测算章": true}]}。
        requested: 用户选的档位（auto 时由 AI 定）。
        known: 建议项 id → 互斥项 id；给了就核对测算项规划（id 存在、互斥项不同时启用）。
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
    marks = [i for i, c in enumerate(chapters_in) if isinstance(c, Mapping) and c.get(FINANCE_MARK)]
    if len(marks) > 1:
        errors.append("测算章最多放一个。")
    others = len(chapters_in) - len(marks)
    top = MAX_CHAPTERS - len(marks[:1])
    if not MIN_OTHER_CHAPTERS <= others <= top:
        errors.append(f"除测算章外须有 {MIN_OTHER_CHAPTERS}–{top} 章，现在 {others} 章。")
    chapters: list[Chapter] = []
    seen: set[str] = set()
    for i, chapter in enumerate(chapters_in):
        if i in marks:
            chapters.append(finance_chapter())
            continue
        title = _clean(str(chapter.get("标题") or "")) if isinstance(chapter, Mapping) else ""
        units_in = chapter.get("节") if isinstance(chapter, Mapping) else None
        if not title or not isinstance(units_in, list):
            errors.append(f"第 {i + 1} 章缺标题或“节”列表。")
            continue
        if title in seen or title == finance_chapter()[0]:
            errors.append(f"章标题“{title}”重复或与测算章同名。")
        seen.add(title)
        if not 1 <= len(units_in) <= MAX_SECTIONS:
            errors.append(f"“{title}”须有 1–{MAX_SECTIONS} 节，现在 {len(units_in)} 节。")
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
    calc, calc_errors = _calc_plan(data.get("测算项"), finance=bool(marks), known=known)
    errors += calc_errors
    if errors:
        return None, errors
    reason = str(data.get("理由") or "").strip() or "按用户所选档位"
    return Outline(tier, reason, tuple(chapters), "ai", calc), []


def _calc_plan(
    rows: Any, *, finance: bool, known: Mapping[str, Sequence[str]] | None
) -> tuple[tuple[dict[str, Any], ...], list[str]]:
    """测算项规划：放了测算章才要；至少启用一项，id 要认得，互斥项不同时启用。"""
    if not finance:
        return (), []
    if not isinstance(rows, list):
        return (), ["放了测算章就要给“测算项”列表。"]
    plan, errors = [], []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        new = str(row.get("新增") or "").strip()
        item = _clean(new) if new else str(row.get("项") or "").strip()
        judged = str(row.get("判断") or "")
        if not item or judged not in JUDGEMENTS:
            errors.append(f"测算项“{item}”缺名称，或判断不是 {'、'.join(JUDGEMENTS)} 之一。")
            continue
        if not new and known is not None and item not in known:
            errors.append(f'测算项“{item}”不在建议项里；要新增请写成 {{"新增": "名称"}}。')
            continue
        entry: dict[str, Any] = {
            "项": item,
            "判断": judged,
            "理由": str(row.get("理由") or "").strip(),
        }
        if new:
            kind = row.get("类") if row.get("类") in ("成本", "投资") else "收益"
            entry.update(新增=True, 类=kind)
        plan.append(entry)
    on = {r["项"] for r in plan if r["判断"] == "启用"}
    if not on and not errors:
        errors.append("放了测算章就至少启用一个测算项；项目没有可量化收益就不要放测算章。")
    for item in sorted(on):
        clash = sorted(on & set((known or {}).get(item, ())))
        if clash:
            errors.append(f"测算项 {item} 与 {'、'.join(clash)} 互斥，只能启用一个。")
    return tuple(plan), errors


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
        "测算项": list(outline.calc),
    }


def from_json(data: Mapping[str, Any]) -> Outline:
    """读回存盘格式。"""
    chapters = tuple(
        (str(c["标题"]), tuple((str(u[0]), str(u[1]), int(u[2]), str(u[3])) for u in c["节"]))
        for c in data["章"]
    )
    calc = tuple(dict(r) for r in data.get("测算项") or ())
    return Outline(str(data["档位"]), str(data["理由"]), chapters, str(data["来源"]), calc)


def save(work: Path, outline: Outline) -> None:
    """存到 logs/outline.json，续跑复用。"""
    path = work / SAVED
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".new")  # 先写临时文件再替换：中途崩溃不留半个文件
    temp.write_text(json.dumps(to_json(outline), ensure_ascii=False, indent=1))
    temp.replace(path)


def load(work: Path, name: str = SAVED) -> Outline | None:
    """读存好的大纲；没有就是 None。"""
    path = work / name
    return from_json(json.loads(path.read_text())) if path.is_file() else None


def prompt(brief: str, requested: str, requirements: Sequence[str], catalog: str = "") -> str:
    """给大纲代理的任务：按档位骨架搭大纲，决定测算章放哪、测算哪些项。

    catalog：测算建议项目录（名称、一句话、适用场景）。
    """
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

以骨架为起点，按本项目的实际情况增删章节、改名、调顺序。
标题是客户读到的目录：用客户和行业的说法点明这一章节讲什么，简洁、专业，同级标题风格一致；
约束、要求和写到什么程度放进“范围”，不写进标题；“边界”“口径”“放行”“闭环”这类描述管控过程的词通常属于范围。例如写“储能充放电策略”，不写“储能策略边界与放行口径”。
规则：
- 测算章：项目有可量化的收益或投资时，在“章”列表里合适的位置放一个 {{"{FINANCE_MARK}": true}}，
  通常放在方案和实施之后、结论建议之前；章名和内容由程序生成，你不用写。
  项目没有可量化的收益（例如纯信息化、纯咨询），就不放。
- 放了测算章，就在“测算项”里规划测算哪些项。下面的建议项只是参考：适用的直接引用（启用），
  看着相关但不适用的写“不启用”，适用但资料里明显缺规模数据的写“缺参数”，每项一句理由。
  项目还有建议项没覆盖的收益、成本或投资，按项目实际自己新增：
  {{"新增": "名称", "类": "收益、成本或投资", "判断": "启用", "理由": "…"}}
  （收益、成本按年计；投资是一次性的，按折旧年限摊成年成本）。新增项数量不限，不必迁就建议项。
  互斥的建议项只能启用一个；有收益项就要有对应的投资和运维成本（建议项或新增都行）。
  新增项是新的收益来源或新的花费，不要把已启用项换个名字再列一遍；收益爬坡、净现值、
  回收期等财务指标由测算引擎算，不是测算项。
- 除测算章外 {MIN_OTHER_CHAPTERS}–{MAX_CHAPTERS - 1} 章，每章 1–{MAX_SECTIONS} 节。
- 第 1 章第 1 节会拿到资源与现状类事实，适合写现状或背景。
- 每节给“块型”（只能从下表选）和“范围”（一句话：这节写什么、写到什么程度）。
块型：
{kinds}

测算建议项：
{catalog or "（无）"}

客户要求（每条都要有地方写）：
{asks}

交底：
{brief[:12000]}

输出格式：
{{"档位": "中版", "理由": "一句话：为什么是这个档位",
 "章": [{{"标题": "…", "节": [{{"标题": "…", "块型": "现状", "范围": "…"}}]}},
        {{"{FINANCE_MARK}": true}}, {{"标题": "…", "节": [...]}}],
 "测算项": [{{"项": "load_shift", "判断": "启用", "理由": "…"}},
           {{"新增": "名称", "类": "收益", "判断": "启用", "理由": "…"}}]}}"""


def _as_reply(outline: Outline) -> dict[str, Any]:
    """把大纲写回大纲代理的输出格式（测算章写成占位），给它改。"""
    title = finance_chapter()[0]
    calc = [
        {"新增": r["项"], "类": r["类"], "判断": r["判断"], "理由": r["理由"]}
        if r.get("新增")
        else {"项": r["项"], "判断": r["判断"], "理由": r["理由"]}
        for r in outline.calc
    ]
    return {
        "档位": outline.tier,
        "理由": outline.reason,
        "测算项": calc,
        "章": [
            {FINANCE_MARK: True}
            if name == title
            else {
                "标题": name,
                "节": [{"标题": u[0], "块型": _kind_name(u[2]), "范围": u[3]} for u in units],
            }
            for name, units in outline.chapters
        ],
    }


def _kind_name(number: int) -> str:
    return next((name for name, (n, _) in KINDS.items() if n == number), "背景")


def revision(work: Path, feedback: str | None) -> str | None:
    """有大纲意见、且上一版大纲还在时，给大纲代理的修改要求。"""
    previous = load(work, PREVIOUS)
    if not feedback or previous is None:
        return None
    return (
        "下面是上一版大纲（JSON）和用户的意见。输出时测算章写成 "
        + json.dumps({FINANCE_MARK: True}, ensure_ascii=False)
        + " 占位；"
        "按意见修改，意见没提到的部分保持不变；意见里改了档位就按新档位。\n\n上一版大纲：\n"
        + json.dumps(_as_reply(previous), ensure_ascii=False)
        + "\n\n用户意见：\n"
        + feedback
    )
