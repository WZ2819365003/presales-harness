"""篇幅档位与单元分配（旧接口）。计算已迁到 presales.domain.length（P1），这里只绑定配置与标尺文件。"""
from __future__ import annotations

import json
from pathlib import Path

from presales.config import default_config
from presales.domain import length as _length

_LEN = default_config().length
_FIG = default_config().figures
FIXED_CHARS = _LEN.fixed_chars
MIN_TARGET, MAX_TARGET, DEFAULT_TARGET = _LEN.min_target, _LEN.max_target, _LEN.default_target
MAX_UNITS = _LEN.max_units
UNIT_FLOOR, UNIT_CEIL, UNIT_DEFAULT = _LEN.unit_floor, _LEN.unit_ceil, _LEN.unit_default
TOLERANCE = _LEN.tolerance
LEAD = _LEN.lead_chars
FIXED_FIGURES = _FIG.fixed
FIGURE_FLOOR_FACTOR = _FIG.floor_factor
RULER = Path(__file__).resolve().parents[1] / "config/篇幅标尺.json"


def ruler() -> dict:
    return json.loads(RULER.read_text())


def figure_density() -> float:
    return _length.figure_density(ruler())


def figure_floor(target: int) -> int:
    return _length.figure_floor(target, ruler(), _FIG)


def figure_plan(target: int, alloc: dict[str, int], fixed: set[str]) -> dict[str, int]:
    return _length.figure_plan(figure_floor(target) - FIXED_FIGURES, alloc, fixed)


def tiers() -> list[dict]:
    return _length.tiers(ruler(), _LEN, _FIG)


def scale() -> dict:
    data = ruler()
    beyond = [f"{p['方案']} {p['正文汉字']:,} 字" for p in data["方案"] if p["正文汉字"] > MAX_TARGET]
    return {"min": MIN_TARGET, "max": MAX_TARGET, "default": DEFAULT_TARGET, "fixed": FIXED_CHARS,
            "unit": data["单元体量参照"]["叶子字数中位的中位"], "unit_samples": data["单元体量参照"]["样本"],
            "tiers": tiers(), "beyond": beyond, "source": data["来源"],
            "figure_density": round(figure_density(), 2), "fixed_figures": FIXED_FIGURES}


def validate_target(value) -> int:
    return _length.validate_target(value, _LEN)


def unit_size(work: Path, key: str) -> int:
    card = work / "project/中间件/retrieval_log" / f"{key}.md"
    return _length.unit_size_from_card(card.read_text() if card.is_file() else None, _LEN)


def section_target(units: int, size: int) -> int:
    return _length.section_target(units, size, LEAD)


def suggest(target: int, alloc: dict[str, int], sizes: dict[str, int]) -> dict[str, int]:
    return _length.suggest(target, alloc, sizes, _LEN)


def check_allocation(target: int, alloc: dict[str, int], sizes: dict[str, int]) -> list[str]:
    return _length.check_allocation(target, alloc, sizes, _LEN)
