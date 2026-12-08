"""独立复算 Word 里的逐年现金流与净现值：不信任引擎输出，按交底参数从头算一遍再比对。"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

RAMP = (0.5, 0.85, 1.0)
"""收益兑现率：首年 50%、次年 85%、第三年起 100%。"""
COLUMNS = 5
YUAN_TOLERANCE = 50.1
NPV_TOLERANCE_WAN = 0.005
_YEAR = re.compile(r"第\s*\d+\s*年")
_EMPTY = ("", "—", "-")


class CashflowMismatchError(ValueError):
    """Word 里的现金流与独立复算不一致。"""


def _number(cell: str) -> float:
    return 0.0 if cell.strip() in _EMPTY else float(cell.replace("−", "-").replace(",", ""))


def verify(
    table_rows: Sequence[Sequence[str]],
    locked: Mapping[str, Any],
    financial: Mapping[str, float] | None = None,
) -> tuple[int, float]:
    """逐年核对现金流表（万元），并复算净现值。

    Args:
        table_rows: Word 现金流表去掉表头后的各行（首列为“第 n 年”）。
        locked: 锁定载荷的默认口径（参数、现金流、结论）。
        financial: 运行输入中的客户参数，用来独立核对测算期与折现率。

    Returns:
        (核对过的单元格数, 净现值万元)

    Raises:
        CashflowMismatchError: 年数不符、某年数字不符或净现值不符。
    """
    params = locked["参数"]

    def value(key: str) -> float:
        return params[key]["取值"]

    revenue = value("年迁移电量") * value("综合价差")
    opex = value("固定年运营费")
    investment = value("系统建设投资")
    discount = locked["结论"]["折现率"]
    horizon = locked["现金流"]["测算期"]
    if financial is not None:
        if "折现率" in financial and not math.isclose(financial["折现率"] / 100, discount):
            raise CashflowMismatchError("锁定折现率与项目输入不一致。")
        if "测算期" in financial and financial["测算期"] != horizon:
            raise CashflowMismatchError("锁定测算期与项目输入不一致。")
    rows = [r for r in table_rows if _YEAR.search(r[0])]
    if len(rows) != horizon:
        raise CashflowMismatchError("Word 现金流日期行数与测算期不符。")
    net: list[float] = []
    for year, row in enumerate(rows):
        realized = revenue * RAMP[min(year, len(RAMP) - 1)]
        capex = investment if year == 0 else 0
        salvage = 0.0
        if year + 1 == horizon:
            life = value("系统折旧年限")
            salvage = investment * max(0.0, 1 - horizon / life)
        net.append(realized - opex - capex + salvage)
        expected = [realized, opex, capex, net[-1], sum(net)]
        observed = [_number(cell) for cell in row[1:]]
        matches = len(observed) == COLUMNS and all(
            math.isclose(x * 10000, y, rel_tol=0, abs_tol=YUAN_TOLERANCE)
            for x, y in zip(observed, expected, strict=True)
        )
        if not matches:
            raise CashflowMismatchError(f"Word 第 {year + 1} 年现金流与独立复算不一致。")
    npv = sum(v / (1 + discount) ** (i + 1) for i, v in enumerate(net)) / 10000
    if not math.isclose(npv, locked["结论"]["NPV"] / 10000, rel_tol=0, abs_tol=NPV_TOLERANCE_WAN):
        raise CashflowMismatchError("净现值与独立复算不一致。")
    return len(rows) * COLUMNS, npv


def verify_locked(
    table_rows: Sequence[Sequence[str]], locked: Mapping[str, Any]
) -> tuple[int, float]:
    """按测算项规划建模的运行：逐年核对 Word 现金流表与锁定现金流，并独立复算净现值。

    收益项由 AI 按项目挑选，没有固定公式可以从参数重算；这里核的是 Word 没有抄错、
    净现值与逐年净现金流自洽。

    Raises:
        CashflowMismatchError: 年数不符、某年数字不符或净现值不符。
    """
    cf = locked["现金流"]
    rows = [r for r in table_rows if _YEAR.search(r[0])]
    if len(rows) != cf["测算期"]:
        raise CashflowMismatchError("Word 现金流日期行数与测算期不符。")
    keys = ("收益", "运营成本", "投资支出", "净现金流", "累计净现金流")
    for year, row in enumerate(rows):
        expected = [cf[key][year] for key in keys]
        observed = [_number(cell) for cell in row[1:]]
        matches = len(observed) == COLUMNS and all(
            math.isclose(x * 10000, y, rel_tol=0, abs_tol=YUAN_TOLERANCE)
            for x, y in zip(observed, expected, strict=True)
        )
        if not matches:
            raise CashflowMismatchError(f"Word 第 {year + 1} 年现金流与锁定结果不一致。")
    discount = locked["结论"]["折现率"]
    npv = sum(v / (1 + discount) ** (i + 1) for i, v in enumerate(cf["净现金流"])) / 10000
    if not math.isclose(npv, locked["结论"]["NPV"] / 10000, abs_tol=NPV_TOLERANCE_WAN):
        raise CashflowMismatchError("净现值与逐年净现金流复算不一致。")
    return len(rows) * COLUMNS, npv
