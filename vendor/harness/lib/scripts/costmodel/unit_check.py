#!/usr/bin/env python3
"""量纲推演与校验。

测算里最隐蔽也最致命的一类错是单位不齐——`元/kWh` 当成 `元` 用，结果差几百倍，
而数字看上去完全正常。这道校验成本极低（单位就是个符号计数器），收益极高。

设计要点：
- 单位是**基本符号的整数次幂之积**，用 Counter 表示。`元/kWh` = {元:1, kWh:-1}。
- 不做符号间的换算（不认识 kW·h == kWh）——预设里写什么符号就是什么符号，
  要求作者自己写一致。引擎不猜。
- **数字字面量是通配单位**，与任何单位相容。否则 `(1 - 比例)`、`if_(cond, x, 0)`
  这类写法全会误报。非字面量之间的加减才严格要求同单位。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field


class UnitError(ValueError):
    """量纲不相容。"""


@dataclass(frozen=True)
class Unit:
    """基本符号 → 次幂。空 Counter 表示无量纲（记作 `1`）。"""

    dims: Counter = field(default_factory=Counter)
    wildcard: bool = False

    # ---------- 构造 ----------
    @staticmethod
    def wild() -> "Unit":
        return Unit(Counter(), wildcard=True)

    @staticmethod
    def dimensionless() -> "Unit":
        return Unit(Counter())

    # ---------- 运算 ----------
    def __mul__(self, other: "Unit") -> "Unit":
        if self.wildcard:
            return other
        if other.wildcard:
            return self
        return Unit(_combine(self.dims, other.dims, +1))

    def __truediv__(self, other: "Unit") -> "Unit":
        if other.wildcard:
            return self
        if self.wildcard:
            return Unit(_combine(Counter(), other.dims, -1))
        return Unit(_combine(self.dims, other.dims, -1))

    def pow(self, n: int) -> "Unit":
        if self.wildcard:
            return self
        return Unit(_clean(Counter({k: v * n for k, v in self.dims.items()})))

    def unify(self, other: "Unit", context: str) -> "Unit":
        """加减法/同类项：要求同单位（通配除外），返回具体的那个。"""
        if self.wildcard:
            return other
        if other.wildcard:
            return self
        if _clean(self.dims) != _clean(other.dims):
            raise UnitError(f"{context}：单位不相容 `{self}` 与 `{other}`")
        return self

    # ---------- 显示 ----------
    def __str__(self) -> str:
        if self.wildcard:
            return "?"
        if not self.dims:
            return "1"
        num = [s if e == 1 else f"{s}^{e}" for s, e in sorted(self.dims.items()) if e > 0]
        den = [s if e == -1 else f"{s}^{-e}" for s, e in sorted(self.dims.items()) if e < 0]
        head = "·".join(num) if num else "1"
        return head if not den else f"{head}/{'·'.join(den)}"

    def __eq__(self, other) -> bool:
        if not isinstance(other, Unit):
            return NotImplemented
        if self.wildcard or other.wildcard:
            return True
        return _clean(self.dims) == _clean(other.dims)

    def __hash__(self) -> int:
        return hash(tuple(sorted(_clean(self.dims).items())))


def _clean(c: Counter) -> Counter:
    return Counter({k: v for k, v in c.items() if v != 0})


def _combine(a: Counter, b: Counter, sign: int) -> Counter:
    """逐符号相加/相减次幂。

    **不能用 Counter 的 `+` / `-`**——它们会丢弃非正计数，分母（负指数）会被静默吃掉，
    于是 `元/kWh` 退化成 `元`，量纲校验形同虚设。这个坑实测踩过一次。
    """
    out: dict[str, int] = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + sign * v
    return Counter({k: v for k, v in out.items() if v != 0})


# ---------- 解析 ----------
# 单位串语法：  factor ( ('·'|'*') factor | '/' factor )*
#   factor := 符号 | '(' 表达式 ')'
# 符号是任意非运算符字符序列（含中文）。`1` 表示无量纲。
_TOKEN = re.compile(r"\s*(\(|\)|/|·|\*|[^()/·*\s]+)")

# 合成单位展开表：`kWh` 与 `kW·h` 是同一个量，但作为符号不相等。
# 不展开的话，`kW × h/年` 推出 {kW,h,年⁻¹}，而预设声明的 `kWh/年` 是 {kWh,年⁻¹}，会误报。
#
# 这里只放**跨行业通用**的物理合成单位。行业特有的合成单位由预设自己声明
# `"单位别名": {"吨公里": "吨·km"}`，引擎不预置任何行业词汇。
DEFAULT_ALIASES: dict[str, str] = {
    "kWh": "kW·h",
    "MWh": "MW·h",
    "GWh": "GW·h",
    "人月": "人·月",
    "人天": "人·天",
    "人年": "人·年",
}


def parse_unit(text: str | None, aliases: dict[str, str] | None = None) -> Unit:
    """把 `元/(kW·月)` 这样的单位串解析成 Unit。空串/None 视为通配。

    aliases：合成单位展开表，默认用 DEFAULT_ALIASES；预设可通过 `单位别名` 段追加。
    """
    if text is None:
        return Unit.wild()
    s = text.strip()
    if not s:
        return Unit.wild()
    if s == "?":
        return Unit.wild()
    alias_map = {**DEFAULT_ALIASES, **(aliases or {})}

    tokens: list[str] = []
    pos = 0
    while pos < len(s):
        m = _TOKEN.match(s, pos)
        if not m:
            raise UnitError(f"单位串无法解析：`{text}`（第 {pos} 字符起）")
        tokens.append(m.group(1))
        pos = m.end()

    idx = 0

    def parse_expr() -> Unit:
        nonlocal idx
        result = parse_factor()
        while idx < len(tokens) and tokens[idx] in ("·", "*", "/"):
            op = tokens[idx]
            idx += 1
            rhs = parse_factor()
            result = result * rhs if op in ("·", "*") else result / rhs
        return result

    def parse_factor() -> Unit:
        nonlocal idx
        if idx >= len(tokens):
            raise UnitError(f"单位串不完整：`{text}`")
        tok = tokens[idx]
        if tok == "(":
            idx += 1
            inner = parse_expr()
            if idx >= len(tokens) or tokens[idx] != ")":
                raise UnitError(f"单位串括号不匹配：`{text}`")
            idx += 1
            return inner
        if tok in (")", "/", "·", "*"):
            raise UnitError(f"单位串语法错误：`{text}` 处出现意外的 `{tok}`")
        idx += 1
        if tok == "1":
            return Unit.dimensionless()
        if tok in alias_map:
            # 递归展开合成单位；alias 本身不再参与展开，避免循环定义
            sub = {k: v for k, v in alias_map.items() if k != tok}
            return parse_unit(alias_map[tok], sub)
        return Unit(Counter({tok: 1}))

    unit = parse_expr()
    if idx != len(tokens):
        raise UnitError(f"单位串有多余内容：`{text}`")
    return unit


# ---------- 货币判定 ----------
CURRENCY_SYMBOLS = {"元", "万元", "亿元", "CNY", "RMB"}


def is_currency_flow(unit: Unit) -> bool:
    """判断是否为「货币/年」——所有收益与成本项的最终单位必须是这个。"""
    if unit.wildcard:
        return True
    d = _clean(unit.dims)
    money = [s for s in d if s in CURRENCY_SYMBOLS]
    if len(money) != 1 or d[money[0]] != 1:
        return False
    rest = {k: v for k, v in d.items() if k != money[0]}
    return rest in ({}, {"年": -1})


def is_currency(unit: Unit) -> bool:
    """判断是否为纯货币量（如 capex 总额，不带 /年）。"""
    if unit.wildcard:
        return True
    d = _clean(unit.dims)
    return len(d) == 1 and next(iter(d)) in CURRENCY_SYMBOLS and next(iter(d.values())) == 1
