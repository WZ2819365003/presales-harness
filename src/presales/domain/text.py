"""小节正文的文本处理：清洗模型输出、切分单元、定位要重写的单元、篇幅建议。

全部是纯函数：只根据参数计算结果，不读写文件、不调用接口。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

HAN = re.compile(r"[㐀-鿿]")
FIGURE_MARK = re.compile(r"(?m)^\[FIGURE: ([^|\]]+) \| ([^\]]+)\]$")
SELFREF_DETERMINER = re.compile(
    r"(?:(?<=[此故以而则，、；：。])|^)本(?:小节|节|章)的?(?=[一-鿿])", re.M
)
LEAD = "lead"

_FENCE = re.compile(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$", re.I)
_ENVELOPE = re.compile(r"(?m)^\s*(?:\*\*)?(?:状态|自检结论|已完成检查)(?:\*\*)?\s*[：:]")
_BOLD = re.compile(r"\*\*([^\n*]+)\*\*")
_ASSET_LINE = re.compile(r"(?m)^\[(?:IMAGE|IMAGE_ASSET)(?::[^\n]*)?\]\s*\n")
_FIGURE_ANY = re.compile(
    r"(?m)^\s*\[(?:FIGURE|图)\s*[:：]\s*([^|｜\]\n]+?)\s*[|｜]\s*([^\]\n]+?)\s*\]\s*$"
)
_FIGURE_BROKEN = re.compile(r"(?m)^\s*\[(?:FIGURE|图)\b(?![^\n]*\|)[^\n]*\n?")
_H3_NUMBER = re.compile(r"(?m)^(###)\s+(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+、)\s*")
_H3 = re.compile(r"(?m)^### (.+?)[ \t]*$")
_H3_LINE = re.compile(r"(?m)^### .+?[ \t]*$")
_LINE_REF = re.compile(r"第\s*(\d+)\s*行")
_GAP = re.compile(r"差约 (\d+) 字")
_PER_UNIT = re.compile(r"每单元约 (\d+) 字")
_FIGURE_NEED = re.compile(r"至少插入 (\d+) 张示意图，现有 (\d+) 张")

# 历史上两处固定句式的改写，保持与旧流程一致。
_LEGACY_REWRITES = (
    (
        re.compile(
            r"^资源现状盘点要回答的，是园区甲、乙两个站区各自有哪些可调资源、计量到了什么颗粒度、"
            r"控制权归谁，以及现状证据链断在何处",
            re.M,
        ),
        "资源现状盘点用于明确甲、乙站区的可调资源、计量颗粒度、控制权归属和证据缺口",
    ),
    (
        re.compile(
            r"^现金流与投资回收回答的是园区在点表核验、仿真对账、有人值守试点三步推进过程中，"
            r"投入何时被自用时段迁移带来的电费节约所覆盖。",
            re.M,
        ),
        "现金流与投资回收取决于园区自用时段迁移的电费节约能否覆盖前期投入和运营支出。",
    ),
)


def strip_model_envelope(text: str) -> str:
    """去掉模型回执里的“状态/自检结论”尾巴和加粗，做两处历史固定改写。"""
    text = _ENVELOPE.split(text, maxsplit=1)[0].strip()
    text = _BOLD.sub(r"\1", text)
    for pattern, replacement in _LEGACY_REWRITES:
        text = pattern.sub(replacement, text)
    return text.replace("先看爬坡期", "首先分析爬坡期")


def normalize_units(text: str) -> str:
    """电量和电价单位统一写成 kWh。"""
    text = text.replace("万千瓦时", "万 kWh")
    return re.sub(r"元(?:/|每)千瓦时", "元/kWh", text).replace("千瓦时", "kWh")


def normalize_figure_marks(text: str) -> str:
    """插图标记：格式完整的规整成 [FIGURE: 图题 | 画面描述]，残缺的删去。"""
    text = _FIGURE_ANY.sub(lambda m: f"[FIGURE: {m.group(1).strip()} | {m.group(2).strip()}]", text)
    return _FIGURE_BROKEN.sub("", text)


def _anchor_heading(text: str, heading: str, *, partial: bool) -> str:
    headline = "## " + heading
    if partial:
        first = re.search(r"(?m)^### ", text)
        return text[first.start() :] if first else text
    match = re.search(r"(?m)^" + re.escape(headline) + r"[ \t]*$", text)
    if match:
        return text[match.start() :]
    if not re.search(r"(?m)^## ", text):
        # 模型偶尔漏掉标题行，正文本身合格；补回标题，免得整稿重写。
        return headline + "\n\n" + text.strip()
    return text


def _apply_planned_titles(text: str, titles: Sequence[str]) -> str:
    found = _H3.findall(text)
    if not titles or not found or len(found) != len(titles):
        return text
    # 单元数与规划一致时，标题以规划为准（代码规整，不退改）。
    planned = iter(titles)
    return _H3_LINE.sub(lambda _: "### " + next(planned), text)


def clean(text: str, heading: str, titles: Sequence[str] = (), *, partial: bool = False) -> str:
    """把模型返回的小节清洗成可检查的 Markdown。

    Args:
        text: 模型原始回复。
        heading: 本节二级标题。
        titles: 规划给定的三级单元标题；单元数一致时以规划为准。
        partial: 续写批次只含若干 ### 单元，不处理二级标题。

    Returns:
        清洗后的正文。
    """
    text = _FENCE.sub("", text.strip())
    text = normalize_units(strip_model_envelope(text))
    text = _ASSET_LINE.sub("", text)
    text = normalize_figure_marks(text)
    # 三级标题去掉模型自加的编号（编号由 Word 生成器统一给）。
    text = _H3_NUMBER.sub(r"\1 ", text)
    text = _anchor_heading(text, heading, partial=partial)
    if not partial:
        text = _apply_planned_titles(text, titles)
    # 「因此本节的验收口径」一类限定词式自指，删去限定词后语义不变。
    return SELFREF_DETERMINER.sub("", text)


def blocks(body: str) -> list[tuple[str, str]]:
    """切分小节：[("lead", 二级标题与引子段), (单元标题, 单元全文), ...]。"""
    parts = re.split(r"(?m)^(?=### )", body.strip())
    out = [(LEAD, parts[0].strip())]
    for part in parts[1:]:
        title = part.split("\n", 1)[0][4:].strip()
        out.append((title, part.strip()))
    return out


def join(parts: Sequence[tuple[str, str]]) -> str:
    """把 blocks() 的结果拼回正文。"""
    return "\n\n".join(text for _, text in parts if text) + "\n"


def prose_han(body: str) -> int:
    """正文汉字数，不计表格行。"""
    return len(HAN.findall("".join(ln for ln in body.splitlines() if not ln.startswith("|"))))


def length_advice(
    body: str, target: int | None, unit_count: int, *, advice_ratio: float, lead_chars: int
) -> str | None:
    """低于目标一定比例时，给出一次按差额扩写的建议；够了或没有目标时返回 None。

    Args:
        body: 小节正文。
        target: 本节目标汉字数。
        unit_count: 三级单元个数，0 表示不分单元。
        advice_ratio: 低于目标的这个比例才给建议。
        lead_chars: 引子段的目标字数。
    """
    if not target:
        return None
    han = prose_han(body)
    if han >= target * advice_ratio:
        return None
    per = (target - lead_chars) // max(1, unit_count) if unit_count else target
    return (
        f"篇幅建议：约 {han} 字，目标约 {target} 字，差约 {target - han} 字；"
        f"每单元约 {per} 字。"
        "把下列单元扩写到这个体量，补对象、判据、责任方、产物或异常处置，不灌水。"
    )


def _line_owners(body: str) -> list[str]:
    owners: list[str] = []
    name = LEAD
    for line in body.splitlines():
        if line.startswith("### "):
            name = line[4:].strip()
        owners.append(name)
    return owners


def _units_for_gap(problem: str, units: Sequence[tuple[str, str]]) -> list[str]:
    """篇幅不足：从最短的单元开始挑，累计可补字数直到覆盖差额。"""
    gap_match, per_match = _GAP.search(problem), _PER_UNIT.search(problem)
    by_size = sorted((len(HAN.findall(text)), name) for name, text in units)
    if not gap_match or not per_match:
        return [name for _, name in by_size[: max(1, len(by_size) // 3)]]
    gap, per = int(gap_match.group(1)), int(per_match.group(1))
    chosen = []
    for have, name in by_size:
        if gap <= 0:
            break
        chosen.append(name)
        gap -= max(per - have, per // 3)
    return chosen


def _units_for_figures(problem: str, units: Sequence[tuple[str, str]]) -> list[str]:
    """缺图：挑最长的、还没有插图的单元。"""
    match = _FIGURE_NEED.search(problem)
    missing = int(match.group(1)) - int(match.group(2)) if match else 1
    bare = sorted((u for u in units if not FIGURE_MARK.search(u[1])), key=lambda u: -len(u[1]))
    return [name for name, _ in bare[:missing]]


def _units_for_problem(
    problem: str, units: Sequence[tuple[str, str]], owners: Sequence[str]
) -> list[str]:
    wanted = []
    for number in _LINE_REF.findall(problem):
        index = int(number) - 1
        if 0 <= index < len(owners):
            wanted.append(owners[index])
    if problem.startswith(("正文太短", "篇幅建议")):
        wanted.extend(_units_for_gap(problem, units))
    if problem.startswith("需要插图"):
        wanted.extend(_units_for_figures(problem, units))
    if "缺少必需的决策表" in problem:
        wanted.append(max(units, key=lambda u: len(u[1]))[0])
    return wanted


def locate(problems: Sequence[str], body: str, titles: Sequence[str]) -> list[str]:
    """把检查意见定位到要重写的块（引子段或三级单元）。

    Args:
        problems: 逐节检查给出的问题或篇幅建议。
        body: 当前正文。
        titles: 规划给定的单元标题；为空表示不分单元。

    Returns:
        要重写的块名，按首次命中排序；空列表表示整节重写。
    """
    parts = blocks(body)
    if not titles:
        return []
    names = [name for name, _ in parts]
    if names[1:] != list(titles):
        # 多类问题并存时，补缺失标题不能覆盖其余意见，交给整节修订。
        if len(problems) == 1 and problems[0].startswith("开篇必须"):
            return [t for t in titles if t not in names]
        return []
    owners = _line_owners(body)
    wanted: list[str] = []
    for problem in problems:
        targets = _units_for_problem(problem, parts[1:], owners)
        if not targets:
            return []  # 任何一条意见无法定位，都不能只改其余命中的单元
        for name in targets:
            if name not in wanted:
                wanted.append(name)
    return wanted


def insert_blocks(body: str, fragment: str, visual: str) -> str:
    """在正文里插入一段材料（倒数第二段之前）和一张图（第一处两段正文之间）。

    正文少于三段时原样返回。图不插在表、标题、标记或公式旁边，免得打断表前引出句。
    """
    chunks = re.split(r"\n\s*\n", body.strip())
    if len(chunks) < 3:  # noqa: PLR2004
        return body

    def is_plain(chunk: str) -> bool:
        return not chunk.startswith(("#", "|", "[", "```"))

    if visual:
        places = [
            i for i in range(2, len(chunks)) if is_plain(chunks[i - 1]) and is_plain(chunks[i])
        ]
        where = places[0] if places else len(chunks) - 1
        chunks[where:where] = [visual]
    if fragment:
        chunks[-1:-1] = [fragment]
    return "\n\n".join(chunks)
