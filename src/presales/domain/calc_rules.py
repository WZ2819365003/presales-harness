"""测算三条底线（重构计划第 5 版 3.5）：只防虚报的最小集合，其余以后用积累的数据再加。

1. 客户规模（L3）有本客户证据：取值要能在本客户资料里找到原文，或由原文里的数经汇总、
   单位换算、计算推导得出（推导式里的每个数都要出自摘录的原文或是换算常量，算出来要等于
   取值）；都不满足就留空，依赖它的项整条不计。AI 新增项的公式里不能把规模写成裸数字。
2. 只计入单位与性质相符的项：年度收益、年度成本的结果是“元/年”，一次性投资的总额是“元”。
3. 公开的数字只来自同一份锁定结果；必要的成本缺失时不出净收益、净现值、回收期。
"""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

CONSTANTS = frozenset({0, 1, 2, 10, 12, 24, 100, 365, 1000, 3600, 8760, 10000})
"""公式里允许直接写的数：单位换算和历法常量。其余数字都要写成参数。"""
_SCALES = (1, 10, 100, 1000, 10_000, 100_000_000, 0.1, 0.01, 0.001, 0.0001)
"""原文数字到取值的折算倍数：万、亿、千、百分数等。"""
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
FLOW_UNIT = "元/年"
TOTAL_UNIT = "元"


_OPERATORS = str.maketrans({"×": "*", "·": "*", "÷": "/", "−": "-", "–": "-", "＊": "*"})


def normal_expr(expr: str) -> str:
    """公式里的乘除号、全角括号统一成能解析的写法（模型常写“×”“÷”“（）”）。"""
    return unicodedata.normalize("NFKC", str(expr)).translate(_OPERATORS).strip()


def bare_numbers(expr: str) -> list[float]:
    """公式里不在常量表里的数字字面量（规模写成裸数字就是虚报的口子）。"""
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return []
    return [
        float(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, int | float)
        and not isinstance(node.value, bool)
        and node.value not in CONSTANTS
    ]


def plain(text: str) -> str:
    """去空白、统一全半角：比对引文用。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


_plain = plain


_QUOTED = re.compile(r"[“\"「『]([^”\"」』]{4,})[”\"」』]")
_LEAD = re.compile(r"^\s*[^：:“\"「『]{0,16}?(原文|出处|摘录|资料)[^：:“\"「『]{0,6}[:：]\s*")
_CLAUSE = re.compile(r"[。；;！？!?\n]+")
_EDGE = "。；;，,、：: "


def quote_texts(text: str) -> list[str]:
    """从“出处”里取出原文摘录：AI 常写成 原文：“……”，引号里的才是要核对的原句。

    没加引号时（如“客户资料S001原文：……”或直接抄原句），去掉开头的标签，按句号、分号拆成
    分句逐句核对：原文里句末标点可能不同，整段比对会因一个标点对不上。
    """
    inner = [q.strip(_EDGE) for q in _QUOTED.findall(text)]
    if inner:
        return inner
    body = _LEAD.sub("", text).strip()
    clauses = [c.strip(_EDGE) for c in _CLAUSE.split(body)]
    return [c for c in clauses if c] or [body]


def written(value: float, quotes: list[str]) -> bool:
    """引文里原样写着这个数（不按倍数折算）。"""
    return any(
        abs(float(raw.replace(",", "")) - value) <= 1e-9
        for q in quotes
        for raw in _NUMBER.findall(plain(q))
    )


_UNDECIDED = ("待定", "暂定", "未定", "待确认", "另行", "后续确定", "待核实", "再定")
"""引文里有这些词，说明数还没定：不能拿来当 0（填 0 会让成本消失、净收益虚高）。"""


def quote_supports(value: float, quote: str, source: str) -> bool:
    """原文引用确实出自本客户资料，且引用里有一个数按常见倍数折算后等于取值。

    取值为 0 时引文里可以没有数字，但引文仍要出自本客户资料：成本参数填 0 会让净收益虚高。
    """
    snippet = _plain(quote)
    if len(snippet) < 4 or snippet not in _plain(source):  # noqa: PLR2004
        return False
    if value == 0:  # 0（如“没有储能”）不要求引文里有数，但引文要真出自资料，且不是“待定”
        return not any(word in snippet for word in _UNDECIDED)
    for number in _numbers(snippet):
        if any(abs(number * scale - value) <= 1e-6 * max(1.0, abs(value)) for scale in _SCALES):
            return True
    return False


_OPS = {ast.Add: float.__add__, ast.Sub: float.__sub__, ast.Mult: float.__mul__,
        ast.Div: float.__truediv__}  # fmt: skip
_TOLERANCE = 0.005
"""推导结果与取值的相对误差上限（原文常四舍五入到两位）。"""


def _arith(node: ast.AST) -> float:
    """只算加减乘除和括号；别的写法一律不认。"""
    if isinstance(node, ast.Expression):
        return _arith(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        if isinstance(node.value, bool):
            raise ValueError("布尔值")
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_arith(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_arith(node.left), _arith(node.right))
    raise ValueError("推导式只能用数字和加减乘除")


_TENTHS = re.compile(r"([一二两三四五六七八九])成")
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"两": 2}


def _numbers(text: str) -> list[float]:
    """文字里的数：阿拉伯数字，加上“七成”这类成数（折成 0.7）。"""
    plain = _plain(text)
    found = [float(raw.replace(",", "")) for raw in _NUMBER.findall(plain)]
    return found + [_DIGITS[c] / 10 for c in _TENTHS.findall(plain)]


def derivation_supports(value: float, quotes: Sequence[str], formula: str, source: str) -> bool:
    """推导出的客户规模量是否有原文依据。

    原文摘录都要出自本客户资料；推导式里每个数要么出自摘录（可按万、亿、百分数折算），
    要么是换算常量；推导结果等于取值。用于汇总（甲站 300 kW + 乙站 500 kW）、单位换算
    （62 万 kWh → 620000）和计算推导（800 kW × 1100 h）。
    """
    formula = formula.split("=")[0]  # “62 × 10000 = 620000”：只算等号左边
    plain = _plain(source)
    if not quotes or any(len(_plain(q)) < 4 or _plain(q) not in plain for q in quotes):  # noqa: PLR2004
        return False
    try:
        tree = ast.parse(normal_expr(formula), mode="eval")
        result = _arith(tree)
    except (SyntaxError, ValueError, ZeroDivisionError):
        return False
    quoted = [n for q in quotes for n in _numbers(q)]
    sourced = False  # 至少用到一个原文里的数：只用换算常数（365 × 10000）造不出规模
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
            number = float(node.value)
            from_quote = any(
                abs(q * scale - number) <= 1e-9 * max(1.0, abs(number))
                for q in quoted
                for scale in _SCALES
            )
            if not from_quote and number not in CONSTANTS:
                return False
            sourced = sourced or from_quote
    return sourced and abs(result - value) <= _TOLERANCE * max(1.0, abs(value))


def _uses(quotes: Sequence[str], formula: str) -> bool:
    """推导式里至少有一个数出自这些原文（客户规模不能全由公开参考和常量拼出来）。"""
    quoted = [n for q in quotes for n in _numbers(q)]
    return any(
        abs(q * scale - f) <= 1e-9 * max(1.0, abs(f))
        for f in _numbers(formula.split("=")[0])
        for q in quoted
        for scale in _SCALES
    )


def check_scale(
    params: Sequence[Mapping[str, Any]],
    answers: Mapping[str, Mapping[str, Any]],
    source: str,
    reference: str = "",
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """底线 1：逐个参数收下取值。L3 要有本客户原文；L1、L2 写明出处或假设即可。

    公开参考（联网检索到的行业数据）不是本客户数据：L3 不能直接取它，只能在推导里当单价用，
    且推导至少用到一句本客户原文（如 60 台 × 公开单价）。用到公开参考的取值，出处前标“公开参考”。

    Args:
        params: 要取的参数（参数ID、标签、单位、来源层）。
        answers: 取参代理的回答：参数ID → {"取值", "出处"}。
        source: 本客户资料原文（交底或客户原文）。
        reference: 公开参考清单（可无）。

    Returns:
        (收下的取值：参数ID → {"取值", "出处"}, 待补：[{参数ID, 标签, 原因}])
    """
    taken: dict[str, dict[str, Any]] = {}
    missing: list[dict[str, str]] = []
    for param in params:
        pid = str(param["参数ID"])
        if param.get("取值") is not None:  # 单位换算常量
            taken[pid] = {"取值": param["取值"], "出处": "单位换算常量"}
            continue
        answer = answers.get(pid) or {}
        value, origin = answer.get("取值"), str(answer.get("出处") or "").strip()
        quotes = [str(q) for q in answer.get("原文") or [] if str(q).strip()]
        formula = str(answer.get("推导") or "").strip()
        if quotes and not origin:
            origin = "；".join(quotes)
        cited = [*quotes, *quote_texts(origin)] if origin else quotes
        cited = [q for q in cited if len(_plain(q)) >= 4]  # noqa: PLR2004
        own = [q for q in cited if _plain(q) in _plain(source)]
        public = [q for q in cited if q not in own and reference and _plain(q) in _plain(reference)]
        if formula:
            origin = f"{origin}（推导：{formula}）"
        reason = ""
        if not isinstance(value, int | float) or isinstance(value, bool):
            reason = "资料里没有"
        elif not origin:
            reason = "没有写出处或假设"
        elif param.get("来源层") == "L3" and not (
            any(quote_supports(float(value), q, source) for q in own)
            or (formula and _uses(own, formula) and derivation_supports(
                float(value), own + public, formula, source + "\n" + reference))
        ):  # fmt: skip
            reason = "客户规模量在本客户资料里找不到对应原文，也推导不出"
        if reason:
            missing.append({"参数ID": pid, "标签": str(param.get("标签") or pid), "原因": reason})
        else:
            if public and not origin.startswith("公开参考"):
                origin = f"公开参考：{origin}"
            taken[pid] = {"取值": value, "出处": origin}
    return taken, missing


def check_items(payload: Mapping[str, Any]) -> list[dict[str, str]]:
    """底线 2：结果单位不是“元/年”的收益或成本项（引擎照样会计入，这里拦下）。"""
    return [
        {"id": row["id"], "名称": row["名称"], "原因": f"结果单位是 {row['单位']}，应为{FLOW_UNIT}"}
        for kind in ("收益", "成本")
        for row in payload.get(kind, [])
        if row.get("单位") != FLOW_UNIT
    ]


def check_totals(payload: Mapping[str, Any], totals: Mapping[str, str]) -> list[dict[str, str]]:
    """底线 2 的另一半：一次性投资总额（派生量 id → 项 id）的单位必须是“元”。"""
    derived = {row["id"]: row for row in payload.get("派生量", [])}
    out = []
    for total, item_id in totals.items():
        unit = (derived.get(total) or {}).get("单位")
        if unit is not None and unit != TOTAL_UNIT:
            name = derived[total].get("标签") or item_id
            out.append({"id": item_id, "名称": name, "原因": f"投资总额单位是 {unit}，应为元"})
    return out


def costs_complete(payload: Mapping[str, Any], wanted: Iterable[str]) -> bool:
    """底线 3：选中的成本项都算出来了，且有建设投资。否则不出净收益、净现值和回收期。"""
    computed = {row["id"] for row in payload.get("成本", [])}
    return set(wanted) <= computed and payload.get("结论", {}).get("总投资", 0) > 0
