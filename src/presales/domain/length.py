"""篇幅档位、单元分配与图下限的计算。

刻度数据（成果归档库里各方案的字数、图数）由调用方读入后作为 ruler 传进来，参数来自
config/default.yaml 的 length 与 figures；这里只做计算。
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Mapping
from typing import Any

from presales.config import FigureConfig, LengthConfig

Ruler = Mapping[str, Any]
"""篇幅标尺：config/篇幅标尺.json 的内容。"""

_SAMPLE_SIZE = re.compile(r"\*\*体量\*\*：(\d+)字")
_FULL_REPORT_CHARS = 7000
_MAX_FIGURES_PER_KCHAR = 2
_MAX_ADJUST_STEPS = 64


class InvalidTargetError(ValueError):
    """篇幅目标不是整数或超出范围。"""


GRADES = ("auto", "简版", "中版", "详版")
"""三档颗粒度加 Auto；没给就是中版。"""
DEFAULT_GRADE = "中版"


def validate_tier(value: Any) -> str:
    """校验档位；空值取中版。"""
    if value in (None, ""):
        return DEFAULT_GRADE
    if value not in GRADES:
        raise InvalidTargetError("档位须为 auto、简版、中版或详版。")
    return str(value)


def tier_target(tier: str, length: LengthConfig) -> int:
    """档位暂用的篇幅目标；Auto 在 AI 大纲接入前按中版。"""
    return length.grade_targets.get(tier, length.grade_targets[DEFAULT_GRADE])


def figure_density(ruler: Ruler) -> float:
    """归档完整方案（≥7000 字、有图、非汇报稿）每千字图数的中位数。"""
    rows = [
        p
        for p in ruler["方案"]
        if p["正文汉字"] >= _FULL_REPORT_CHARS
        and p["图"] > 0
        and p["图"] / p["正文汉字"] < _MAX_FIGURES_PER_KCHAR / 1000
    ]
    return statistics.median(p["图"] / p["正文汉字"] * 1000 for p in rows)


def figure_floor(target: int, ruler: Ruler, figures: FigureConfig) -> int:
    """全文图下限：图密度中位数 × 系数 × 千字数，且不少于固定图数。"""
    return max(figures.fixed, round(figures.floor_factor * figure_density(ruler) * target / 1000))


def figure_plan(extra: int, alloc: Mapping[str, int], fixed_slots: set[str]) -> dict[str, int]:
    """把需要额外插入的图分给各叙述小节。

    没有固定图位、单元多的小节优先。优先每两个单元一张，必要时放宽到每单元一张。

    Args:
        extra: 除固定图外还需插入的张数。
        alloc: 各叙述小节的单元数。
        fixed_slots: 已有固定技术图位的小节。

    Returns:
        各小节需自行插入的图数。
    """
    if extra > sum(alloc.values()):
        raise ValueError(f"当前单元只容纳 {sum(alloc.values())} 张插图，至少需要 {extra} 张。")
    need = dict.fromkeys(alloc, 0)
    cap = {k: max(1, n // 2) for k, n in alloc.items()}
    if extra > sum(cap.values()):
        cap = dict(alloc)
    while extra > 0:
        open_keys = [k for k in alloc if need[k] < cap[k]]
        key = max(
            open_keys, key=lambda k: (alloc[k] - need[k] * 2 - (k in fixed_slots) * 2, -int(k))
        )
        need[key] += 1
        extra -= 1
    return need


def tiers(ruler: Ruler, length: LengthConfig, figures: FigureConfig) -> list[dict[str, Any]]:
    """五个篇幅档位：名称、目标字数、图下限、参照的归档方案。"""
    plans = {p["编号"]: p for p in ruler["方案"]}
    out = []
    for tier in length.tiers:
        if tier.target is not None:
            target, refs = tier.target, []
        else:
            rows = [plans[i] for i in tier.refs]
            target = int(round(sum(r["正文汉字"] for r in rows) / len(rows), -2))
            refs = [f"{r['方案']} {r['正文汉字']:,} 字" for r in rows]
        out.append(
            {
                "档": tier.name,
                "目标": target,
                "图下限": figure_floor(target, ruler, figures),
                "参照": refs,
            }
        )
    return out


def validate_target(value: object, length: LengthConfig) -> int:
    """校验篇幅目标；空值取默认。

    Raises:
        InvalidTargetError: 不是整数或超出范围。
    """
    if value in (None, ""):
        return length.default_target
    try:
        target = int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError) as error:
        raise InvalidTargetError("篇幅须为整数汉字数。") from error
    if not length.min_target <= target <= length.max_target:
        raise InvalidTargetError(f"篇幅须在 {length.min_target} 至 {length.max_target} 字之间。")
    return target


def unit_size_from_card(card_text: str | None, length: LengthConfig) -> int:
    """从写法提炼卡里召回样板的“体量”取中位数，夹在配置的上下限之间。"""
    sizes = [int(n) for n in _SAMPLE_SIZE.findall(card_text or "")]
    if not sizes:
        return length.unit_default
    return max(length.unit_floor, min(length.unit_ceil, int(statistics.median(sizes))))


def section_target(units: int, unit_chars: int, lead_chars: int) -> int:
    """一个小节的目标字数：单个单元不加引子段，多个单元加一段引子。"""
    return unit_chars if units <= 1 else lead_chars + units * unit_chars


def _total(alloc: Mapping[str, int], sizes: Mapping[str, int], lead_chars: int) -> int:
    return sum(section_target(n, sizes[k], lead_chars) for k, n in alloc.items())


def suggest(
    target: int, alloc: Mapping[str, int], sizes: Mapping[str, int], length: LengthConfig
) -> dict[str, int]:
    """按规划给出的轻重比例增减单元，使总量落到叙述预算附近。"""
    budget = target - length.fixed_chars
    want = dict(alloc)
    for _ in range(_MAX_ADJUST_STEPS):
        gap = budget - _total(want, sizes, length.lead_chars)
        if abs(gap) <= length.tolerance * budget / 2:
            break
        # 每次给最「欠」或最「超」的小节加减一个单元，保持规划给出的轻重顺序。
        if gap > 0:
            growable = [k for k in want if want[k] < length.max_units]
            if not growable:
                break
            key = min(growable, key=lambda k: want[k] / max(alloc[k], 1))
            want[key] += 1
        else:
            shrinkable = [k for k in want if want[k] > 1]
            if not shrinkable:
                break
            key = max(shrinkable, key=lambda k: want[k] / max(alloc[k], 1))
            want[key] -= 1
    return want


def check_allocation(
    target: int, alloc: Mapping[str, int], sizes: Mapping[str, int], length: LengthConfig
) -> list[str]:
    """单元总量偏离叙述预算超过容差时，返回逐节的单元数修正意见。"""
    budget = target - length.fixed_chars
    total = _total(alloc, sizes, length.lead_chars)
    if (1 - length.tolerance) * budget <= total <= (1 + length.tolerance) * budget:
        return []
    want = suggest(target, alloc, sizes, length)
    change = "；".join(
        f"{k} 由 {alloc[k]} 个改为 {want[k]} 个" for k in alloc if want[k] != alloc[k]
    )
    return [
        f"各叙述节单元合计约 {total} 字，叙述预算 {budget} 字。按单元数调整：{change}。"
        "新增单元给出新的标题和覆盖范围，其余保持不变。"
    ]


def scale_view(ruler: Ruler, length: LengthConfig, figures: FigureConfig) -> dict[str, Any]:
    """篇幅滑杆要显示的全部数据：范围、五档（含参照方案）、超出上限的方案、出处。"""
    beyond = [
        f"{p['方案']} {p['正文汉字']:,} 字"
        for p in ruler["方案"]
        if p["正文汉字"] > length.max_target
    ]
    reference = ruler["单元体量参照"]
    return {
        "min": length.min_target,
        "max": length.max_target,
        "default": length.default_target,
        "fixed": length.fixed_chars,
        "unit": reference["叶子字数中位的中位"],
        "unit_samples": reference["样本"],
        "tiers": tiers(ruler, length, figures),
        "beyond": beyond,
        "source": ruler["来源"],
        "figure_density": round(figure_density(ruler), 2),
        "fixed_figures": figures.fixed,
    }
