"""Length target (slider) and its granularity, expressed with Harness assets.

* The slider scale is anchored on approved reports in ``assets/图表密度基准.json``
  (简报型 / 决策型 / 实施型: 正文汉字 and 二级节数).
* A "unit" is one ``###`` sub-section. Its size per section comes from the
  approved writing samples recalled for that section (体量 in the retrieval card),
  clipped to the 颗粒度 contract's L3 floor and a sane ceiling.
* The planner decides how many units each narrative section gets; code checks
  that the plan adds up to the target within a tolerance.
"""
from __future__ import annotations

import json
import re
import statistics
from pathlib import Path

from presales.config import default_config

_LEN = default_config().length
_FIG = default_config().figures
# 数值都来自 config/default.yaml 的 length / figures。
FIXED_CHARS = _LEN.fixed_chars
MIN_TARGET, MAX_TARGET, DEFAULT_TARGET = _LEN.min_target, _LEN.max_target, _LEN.default_target
MAX_UNITS = _LEN.max_units
UNIT_FLOOR, UNIT_CEIL, UNIT_DEFAULT = _LEN.unit_floor, _LEN.unit_ceil, _LEN.unit_default
TOLERANCE = _LEN.tolerance
LEAD = _LEN.lead_chars  # 有三级单元时的引子段


RULER = Path(__file__).resolve().parent / "assets/篇幅标尺.json"
# 五档：前后各对应成果库里已归档的同类售前方案，中间一档插值；满额为四章模板的上限。
TIERS = [(t.name, t.target if t.target is not None else t.refs) for t in _LEN.tiers]


def ruler() -> dict:
    return json.loads(RULER.read_text())


# 固定图：3 个技术图位（交底给出提示词）+ 3 张测算图（引擎绘制）。
FIXED_FIGURES = _FIG.fixed
# 图下限 = 归档完整方案图密度中位数的一半（下限不是目标）。
FIGURE_FLOOR_FACTOR = _FIG.floor_factor


def figure_density() -> float:
    rows = [p for p in ruler()["方案"] if p["正文汉字"] >= 7000 and p["图"] > 0 and p["图"] / p["正文汉字"] < 2 / 1000]
    return statistics.median(p["图"] / p["正文汉字"] * 1000 for p in rows)


def figure_floor(target: int) -> int:
    return max(FIXED_FIGURES, round(FIGURE_FLOOR_FACTOR * figure_density() * target / 1000))


def figure_plan(target: int, alloc: dict[str, int], fixed: set[str]) -> dict[str, int]:
    """Extra figures each narrative section must insert itself, so the report reaches the floor.
    Sections without a fixed figure and with more units get them first; at most one per two units."""
    extra = figure_floor(target) - FIXED_FIGURES
    need = {k: 0 for k in alloc}
    cap = {k: max(1, alloc[k] // 2) for k in alloc}
    while extra > 0:
        open_ = [k for k in alloc if need[k] < cap[k]]
        if not open_:
            break
        k = max(open_, key=lambda k: (alloc[k] - need[k] * 2 - (k in fixed) * 2, -int(k)))
        need[k] += 1
        extra -= 1
    return need


def tiers() -> list[dict]:
    plans = {p["编号"]: p for p in ruler()["方案"]}
    out = []
    for name, ref in TIERS:
        if isinstance(ref, int):
            out.append({"档": name, "目标": ref, "参照": [], "图下限": figure_floor(ref)})
            continue
        rows = [plans[i] for i in ref]
        target = round(sum(r["正文汉字"] for r in rows) / len(rows), -2)
        out.append({"档": name, "目标": int(target), "图下限": figure_floor(int(target)),
                    "参照": [f"{r['方案']} {r['正文汉字']:,} 字" for r in rows]})
    return out


def scale() -> dict:
    data = ruler()
    beyond = [f"{p['方案']} {p['正文汉字']:,} 字" for p in data["方案"] if p["正文汉字"] > MAX_TARGET]
    return {"min": MIN_TARGET, "max": MAX_TARGET, "default": DEFAULT_TARGET, "fixed": FIXED_CHARS,
            "unit": data["单元体量参照"]["叶子字数中位的中位"], "unit_samples": data["单元体量参照"]["样本"],
            "tiers": tiers(), "beyond": beyond, "source": data["来源"],
            "figure_density": round(figure_density(), 2), "fixed_figures": FIXED_FIGURES}


def validate_target(value) -> int:
    if value in (None, ""):
        return DEFAULT_TARGET
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError("篇幅须为整数汉字数。")
    if not MIN_TARGET <= value <= MAX_TARGET:
        raise ValueError(f"篇幅须在 {MIN_TARGET} 至 {MAX_TARGET} 字之间。")
    return value


def unit_size(work: Path, key: str) -> int:
    """Median 字数 of the approved samples recalled for this section."""
    card = work / "project/中间件/retrieval_log" / f"{key}.md"
    if not card.is_file():
        return UNIT_DEFAULT
    sizes = [int(n) for n in re.findall(r"\*\*体量\*\*：(\d+)字", card.read_text())]
    if not sizes:
        return UNIT_DEFAULT
    return max(UNIT_FLOOR, min(UNIT_CEIL, int(statistics.median(sizes))))


def section_target(units: int, size: int) -> int:
    return size if units <= 1 else LEAD + units * size


def suggest(target: int, alloc: dict[str, int], sizes: dict[str, int]) -> dict[str, int]:
    """Scale the planner's relative weights so the units add up to the narrative budget."""
    budget = target - FIXED_CHARS
    want = dict(alloc)
    for _ in range(64):
        total = sum(section_target(n, sizes[k]) for k, n in want.items())
        gap = budget - total
        if abs(gap) <= TOLERANCE * budget / 2:
            break
        # 每次给最「欠」或最「超」的小节加减一个单元，保持规划给出的轻重顺序。
        if gap > 0:
            k = min((k for k in want if want[k] < MAX_UNITS), key=lambda k: want[k] / max(alloc[k], 1), default=None)
            if k is None:
                break
            want[k] += 1
        else:
            k = max((k for k in want if want[k] > 1), key=lambda k: want[k] / max(alloc[k], 1), default=None)
            if k is None:
                break
            want[k] -= 1
    return want


def check_allocation(target: int, alloc: dict[str, int], sizes: dict[str, int]) -> list[str]:
    budget = target - FIXED_CHARS
    total = sum(section_target(n, sizes[k]) for k, n in alloc.items())
    if (1 - TOLERANCE) * budget <= total <= (1 + TOLERANCE) * budget:
        return []
    want = suggest(target, alloc, sizes)
    change = "；".join(f"{k} 由 {alloc[k]} 个改为 {want[k]} 个" for k in alloc if want[k] != alloc[k])
    return [f"各叙述节单元合计约 {total} 字，叙述预算 {budget} 字。按单元数调整：{change}。"
            "新增单元给出新的标题和覆盖范围，其余保持不变。"]
