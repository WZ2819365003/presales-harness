"""数字溯源（纯逻辑）：把文字里的数字连同“万、亿、千、%”折成数值，判断一个数是否出自原文。

例子：原文“48 万 kWh”折成 480000；“7.5 万元”折成 75000；“8%”同时记 8 和 0.08；
“1,200”折成 1200。比较时允许极小的浮点误差。
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable

_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(万|亿|千|%|％)?")
_SCALE = {"万": 10_000, "亿": 100_000_000, "千": 1_000}
_REL_TOL = 1e-9
_QUANTITY = re.compile(
    r"(?<![\d.])(?P<value>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"\s*(?:\|\s*)?(?P<scale>万|亿|千(?!瓦))?\s*"
    r"(?P<unit>元\s*/\s*(?:kwh|千瓦时|度)|kwh|千瓦时|kw|千瓦|度|元|年|%|台|小时|分钟)",
    re.IGNORECASE,
)
_UNIT_NAMES = {"千瓦时": "kWh", "kwh": "kWh", "度": "kWh", "千瓦": "kW", "kw": "kW",
               "元/千瓦时": "元/kWh", "元/kwh": "元/kWh", "元/度": "元/kWh"}  # fmt: skip


def numbers_in(text: str) -> list[float]:
    """文字里出现的全部数值（含按单位折算后的值）。

    Args:
        text: 任意文字。

    Returns:
        数值列表；“48 万”给出 48 和 480000 两个，百分数给出 8 和 0.08 两个。
    """
    values: list[float] = []
    for whole, fraction, unit in _NUMBER.findall(text):
        value = float(whole.replace(",", "") + ("." + fraction if fraction else ""))
        values.append(value)
        if unit in _SCALE:
            values.append(value * _SCALE[unit])
        elif unit in ("%", "％"):
            values.append(value / 100)
    return values


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=1e-12)


def quantities_in(text: str) -> list[tuple[float, str]]:
    """读取带明确单位的数字，包括表格里的数值、单位两列。"""
    normalized = unicodedata.normalize("NFKC", text)
    result = []
    for match in _QUANTITY.finditer(normalized):
        value = float(match["value"].replace(",", ""))
        unit = "".join(match["unit"].split()).lower()
        result.append((value * _SCALE.get(match["scale"], 1), _UNIT_NAMES.get(unit, unit)))
    return result


def quantity_traceable(value: float, unit: str, sources: Iterable[str]) -> bool:
    """同时校验数值与单位，避免把相同数字跨单位引用。"""
    return any(
        unit == found_unit and _same(value, found_value)
        for line in sources
        for found_value, found_unit in quantities_in(line)
    )


def traceable(value: float, sources: Iterable[str]) -> bool:
    """判断一个数是否在某段原文里出现过（按数值比，单位已折算）。"""
    return any(_same(value, found) for text in sources for found in numbers_in(text))


def untraceable_numbers(text: str, sources: Iterable[str]) -> list[str]:
    """找出一段文字里在原文中找不到的数字（返回原样写法，便于提示用户）。"""
    pool = [found for source in sources for found in numbers_in(source)]
    missing = []
    for match in _NUMBER.finditer(text):
        written = match.group(0).strip()
        candidates = numbers_in(written)
        if not any(_same(c, p) for c in candidates for p in pool):
            missing.append(written)
    return missing
