#!/usr/bin/env python3
"""受限表达式 DSL：求值 + 量纲推演 + 依赖反推 + 分步代入算式。

为什么不用 eval：预设是数据文件，可能来自他人；`eval` 等于把任意代码执行权交出去。
这里用 `ast.parse` 后**白名单遍历**，只放行算术、比较、字面量、名称与内置函数调用，
遇到任何其他节点（属性访问、下标、lambda、推导式、赋值……）直接拒绝。

三件事必须由同一个 AST 走通，所以 DSL 必须可静态分析：
  1. 求值           → eval_expr
  2. 量纲推演       → 与求值同遍完成，避免两套遍历跑偏
  3. 依赖参数反推   → collect_names（供参数完整性校验与敏感性扰动）
另有 substitute_text 生成「代入数值后的算式」，是报告里给读者核对用的。
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Any, Callable

from unit_check import Unit, UnitError, parse_unit


class DslError(ValueError):
    """表达式不合法或求值失败。"""


# 允许出现的 AST 节点。任何不在此表的节点一律拒绝。
_ALLOWED_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
    ast.Call, ast.List, ast.Tuple, ast.Compare,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
)

FUNCTIONS = ("min", "max", "round", "clamp", "if_", "piecewise", "sum_over", "layer_sum")


@dataclass
class Value:
    """带单位的数值。"""

    num: float
    unit: Unit

    def __repr__(self) -> str:
        return f"{self.num}[{self.unit}]"


@dataclass
class EvalContext:
    """求值上下文。

    names       ：参数ID/派生量ID → Value
    sets        ：集合ID → {元素名: {元素参数名: Value}}
    layer_sums  ：分层名 → Value（只有算成本项时才填；算收益时为空，防循环引用）
    """

    names: dict[str, Value]
    sets: dict[str, dict[str, dict[str, Value]]] = None
    layer_sums: dict[str, Value] = None

    def __post_init__(self):
        if self.sets is None:
            self.sets = {}
        if self.layer_sums is None:
            self.layer_sums = {}


# ---------------------------------------------------------------- 解析与校验
def parse_expr(expr: str) -> ast.Expression:
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise DslError(f"表达式语法错误：`{expr}` —— {e.msg}") from e

    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise DslError(
                f"表达式含不允许的语法 `{type(node).__name__}`：`{expr}`。"
                f"DSL 只支持四则运算、比较、字面量、名称与内置函数 {FUNCTIONS}"
            )
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise DslError(f"只能调用内置函数，不支持 `{ast.dump(node.func)}`：`{expr}`")
            if node.func.id not in FUNCTIONS:
                raise DslError(f"未知函数 `{node.func.id}`：`{expr}`。可用：{FUNCTIONS}")
            if node.keywords:
                raise DslError(f"内置函数不接受关键字参数：`{expr}`")
    return tree


def collect_names(expr: str) -> set[str]:
    """反推表达式引用了哪些名称（参数或派生量），不含函数名。"""
    tree = parse_expr(expr)
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id not in FUNCTIONS:
            out.add(node.id)
    return out


def collect_calls(expr: str) -> set[str]:
    """反推表达式用到哪些内置函数——供"是否引用 layer_sum/sum_over"这类判断。"""
    tree = parse_expr(expr)
    return {
        n.func.id for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }


def collect_set_refs(expr: str) -> set[str]:
    """反推 sum_over 引用了哪些集合ID。"""
    tree = parse_expr(expr)
    out: set[str] = set()
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id == "sum_over" and n.args
                and isinstance(n.args[0], ast.Constant)):
            out.add(str(n.args[0].value))
    return out


# ---------------------------------------------------------------- 求值
def eval_expr(expr: str, ctx: EvalContext) -> Value:
    """求值并同步推演量纲。任一环节出错都抛异常，不静默返回 0。"""
    tree = parse_expr(expr)
    return _eval(tree.body, ctx, expr)


def _eval(node: ast.AST, ctx: EvalContext, src: str) -> Value:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return Value(1.0 if node.value else 0.0, Unit.wild())
        if isinstance(node.value, (int, float)):
            # 数字字面量是通配单位——否则 (1 - 比例)、if_(c, x, 0) 全会误报
            return Value(float(node.value), Unit.wild())
        if isinstance(node.value, str):
            return Value(node.value, Unit.wild())  # 仅作 sum_over/layer_sum 的集合名用
        raise DslError(f"不支持的字面量 `{node.value!r}`：`{src}`")

    if isinstance(node, ast.Name):
        if node.id not in ctx.names:
            raise DslError(
                f"表达式引用了未定义的名称 `{node.id}`：`{src}`。"
                "它既不在参数表也不在派生量里——检查拼写，或补进 config"
            )
        return ctx.names[node.id]

    if isinstance(node, ast.UnaryOp):
        v = _eval(node.operand, ctx, src)
        if isinstance(node.op, ast.USub):
            return Value(-v.num, v.unit)
        return v

    if isinstance(node, ast.BinOp):
        left = _eval(node.left, ctx, src)
        right = _eval(node.right, ctx, src)
        return _binop(node.op, left, right, src)

    if isinstance(node, ast.Compare):
        left = _eval(node.left, ctx, src)
        result = True
        for op, comp in zip(node.ops, node.comparators):
            right = _eval(comp, ctx, src)
            left.unit.unify(right.unit, f"比较运算 `{src}`")
            result = result and _compare(op, left.num, right.num)
            left = right
        return Value(1.0 if result else 0.0, Unit.dimensionless())

    if isinstance(node, ast.List) or isinstance(node, ast.Tuple):
        # 只作 piecewise 的分段表用，求值时逐项展开
        return Value([_eval(e, ctx, src) for e in node.elts], Unit.wild())

    if isinstance(node, ast.Call):
        return _call(node, ctx, src)

    raise DslError(f"不支持的表达式节点 `{type(node).__name__}`：`{src}`")


def _binop(op: ast.AST, a: Value, b: Value, src: str) -> Value:
    if isinstance(op, ast.Add):
        return Value(a.num + b.num, a.unit.unify(b.unit, f"加法 `{src}`"))
    if isinstance(op, ast.Sub):
        return Value(a.num - b.num, a.unit.unify(b.unit, f"减法 `{src}`"))
    if isinstance(op, ast.Mult):
        return Value(a.num * b.num, a.unit * b.unit)
    if isinstance(op, ast.Div):
        if b.num == 0:
            raise DslError(f"除以零：`{src}`")
        return Value(a.num / b.num, a.unit / b.unit)
    if isinstance(op, ast.Pow):
        if not float(b.num).is_integer():
            raise DslError(f"幂次必须是整数（量纲需可推演）：`{src}`")
        return Value(a.num ** b.num, a.unit.pow(int(b.num)))
    raise DslError(f"不支持的运算符 `{type(op).__name__}`：`{src}`")


def _compare(op: ast.AST, a: float, b: float) -> bool:
    return {
        ast.Eq: lambda: a == b, ast.NotEq: lambda: a != b,
        ast.Lt: lambda: a < b, ast.LtE: lambda: a <= b,
        ast.Gt: lambda: a > b, ast.GtE: lambda: a >= b,
    }[type(op)]()


def _call(node: ast.Call, ctx: EvalContext, src: str) -> Value:
    name = node.func.id

    if name == "sum_over":
        return _sum_over(node, ctx, src)

    if name == "layer_sum":
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant):
            raise DslError(f"layer_sum 需要一个字面量分层名：`{src}`")
        layer = str(node.args[0].value)
        if layer not in ctx.layer_sums:
            raise DslError(
                f"layer_sum('{layer}') 不可用：`{src}`。"
                "只有成本项可以引用收益分层的合计，且分层名须在「分层定义」中存在"
            )
        return ctx.layer_sums[layer]

    args = [_eval(a, ctx, src) for a in node.args]

    if name in ("min", "max"):
        if not args:
            raise DslError(f"{name} 至少需要一个参数：`{src}`")
        unit = args[0].unit
        for a in args[1:]:
            unit = unit.unify(a.unit, f"{name} 各参数 `{src}`")
        fn = min if name == "min" else max
        return Value(fn(a.num for a in args), unit)

    if name == "round":
        if len(args) not in (1, 2):
            raise DslError(f"round 接受 1~2 个参数：`{src}`")
        ndigits = int(args[1].num) if len(args) == 2 else 0
        return Value(round(args[0].num, ndigits), args[0].unit)

    if name == "clamp":
        if len(args) != 3:
            raise DslError(f"clamp(x, lo, hi) 需要 3 个参数：`{src}`")
        x, lo, hi = args
        unit = x.unit.unify(lo.unit, f"clamp `{src}`").unify(hi.unit, f"clamp `{src}`")
        return Value(min(max(x.num, lo.num), hi.num), unit)

    if name == "if_":
        if len(args) != 3:
            raise DslError(f"if_(cond, a, b) 需要 3 个参数：`{src}`")
        cond, a, b = args
        unit = a.unit.unify(b.unit, f"if_ 两分支 `{src}`")
        return Value(a.num if cond.num else b.num, unit)

    if name == "piecewise":
        return _piecewise(args, src)

    raise DslError(f"未实现的函数 `{name}`：`{src}`")


def _piecewise(args: list[Value], src: str) -> Value:
    """piecewise(x, [[阈值, 系数], ...])：取首个满足 x <= 阈值 的系数；阈值 0 作兜底。

    结果单位由外层「派生量.单位」声明，这里返回通配——系数是字面量，无从推断。
    """
    if len(args) != 2 or not isinstance(args[1].num, list):
        raise DslError(f"piecewise(x, [[阈值,系数],…]) 参数形式不对：`{src}`")
    x = args[0]
    for pair in args[1].num:
        if not isinstance(pair.num, list) or len(pair.num) != 2:
            raise DslError(f"piecewise 分段项必须是 [阈值, 系数]：`{src}`")
        threshold, coef = pair.num
        if threshold.num == 0 or x.num <= threshold.num:
            return Value(coef.num, Unit.wild())
    raise DslError(
        f"piecewise 未命中任何分段且无兜底项：`{src}`。"
        "末项阈值写 0 表示兜底"
    )


def _sum_over(node: ast.Call, ctx: EvalContext, src: str) -> Value:
    """sum_over('集合ID', 子表达式)：遍历集合元素，把元素参数绑进作用域后逐项求和。"""
    if len(node.args) != 2 or not isinstance(node.args[0], ast.Constant):
        raise DslError(f"sum_over('集合ID', 子表达式) 参数形式不对：`{src}`")
    set_id = str(node.args[0].value)
    if set_id not in ctx.sets:
        raise DslError(
            f"sum_over 引用了未定义的集合 `{set_id}`：`{src}`。"
            "集合须在 config 的「集合」段显式定义"
        )
    elements = ctx.sets[set_id]
    if not elements:
        raise DslError(
            f"集合 `{set_id}` 没有元素：`{src}`。"
            "空集合求和会静默得 0，属于典型的漏算——请补元素或删掉引用它的品种"
        )

    total = 0.0
    unit: Unit | None = None
    for elem_name, elem_params in elements.items():
        scoped = EvalContext(
            names={**ctx.names, **elem_params},
            sets=ctx.sets,
            layer_sums=ctx.layer_sums,
        )
        v = _eval(node.args[1], scoped, src)
        total += v.num
        unit = v.unit if unit is None else unit.unify(v.unit, f"sum_over 各元素 `{src}`（元素 {elem_name}）")
    return Value(total, unit or Unit.wild())


# ---------------------------------------------------------------- 代入算式
def substitute_text(expr: str, ctx: EvalContext, fmt: Callable[[float], str] | None = None) -> str:
    """把表达式里的名称换成数值，生成给读者核对的「代入算式」。

    只替换名称、保留运算符与括号原样——这样 `2000 × 0.95` 的形状与公式一一对应，
    读者能逐项核。运算符换成中文乘除号，读起来更像算式而不是代码。
    """
    fmt = fmt or _default_fmt
    tree = parse_expr(expr)
    return _render(tree.body, ctx, fmt)


def _default_fmt(x: float) -> str:
    if abs(x - round(x)) < 1e-9 and abs(x) < 1e15:
        return f"{int(round(x)):,}"
    return f"{x:,.4g}"


def _render(node: ast.AST, ctx: EvalContext, fmt) -> str:
    if isinstance(node, ast.Constant):
        return fmt(float(node.value)) if isinstance(node.value, (int, float)) else str(node.value)
    if isinstance(node, ast.Name):
        v = ctx.names.get(node.id)
        return fmt(v.num) if v is not None and not isinstance(v.num, list) else node.id
    if isinstance(node, ast.UnaryOp):
        sign = "-" if isinstance(node.op, ast.USub) else ""
        return f"{sign}{_render(node.operand, ctx, fmt)}"
    if isinstance(node, ast.BinOp):
        op = {ast.Add: " + ", ast.Sub: " − ", ast.Mult: " × ",
              ast.Div: " ÷ ", ast.Pow: " ^ "}[type(node.op)]
        left = _render(node.left, ctx, fmt)
        right = _render(node.right, ctx, fmt)
        if isinstance(node.left, ast.BinOp) and _prec(node.left.op) < _prec(node.op):
            left = f"({left})"
        if isinstance(node.right, ast.BinOp) and _prec(node.right.op) <= _prec(node.op):
            right = f"({right})"
        return f"{left}{op}{right}"
    if isinstance(node, ast.Call):
        inner = "，".join(_render(a, ctx, fmt) for a in node.args)
        return f"{node.func.id}({inner})"
    if isinstance(node, (ast.List, ast.Tuple)):
        return "[" + "，".join(_render(e, ctx, fmt) for e in node.elts) + "]"
    if isinstance(node, ast.Compare):
        parts = [_render(node.left, ctx, fmt)]
        for op, comp in zip(node.ops, node.comparators):
            parts.append({ast.Eq: "=", ast.NotEq: "≠", ast.Lt: "<",
                          ast.LtE: "≤", ast.Gt: ">", ast.GtE: "≥"}[type(op)])
            parts.append(_render(comp, ctx, fmt))
        return " ".join(parts)
    return "…"


def _prec(op: ast.AST) -> int:
    if isinstance(op, (ast.Add, ast.Sub)):
        return 1
    if isinstance(op, (ast.Mult, ast.Div)):
        return 2
    return 3


def formula_text(expr: str, labels: dict[str, str]) -> str:
    """把表达式里的参数ID换成中文标签，生成「公式文本」（口径描述）。"""
    tree = parse_expr(expr)
    ctx = EvalContext(names={})
    return _render_labels(tree.body, labels)


def _render_labels(node: ast.AST, labels: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return labels.get(node.id, node.id)
    if isinstance(node, ast.Constant):
        return _default_fmt(float(node.value)) if isinstance(node.value, (int, float)) else str(node.value)
    if isinstance(node, ast.UnaryOp):
        sign = "-" if isinstance(node.op, ast.USub) else ""
        return f"{sign}{_render_labels(node.operand, labels)}"
    if isinstance(node, ast.BinOp):
        op = {ast.Add: " + ", ast.Sub: " − ", ast.Mult: " × ",
              ast.Div: " ÷ ", ast.Pow: " ^ "}[type(node.op)]
        left = _render_labels(node.left, labels)
        right = _render_labels(node.right, labels)
        if isinstance(node.left, ast.BinOp) and _prec(node.left.op) < _prec(node.op):
            left = f"({left})"
        if isinstance(node.right, ast.BinOp) and _prec(node.right.op) <= _prec(node.op):
            right = f"({right})"
        return f"{left}{op}{right}"
    if isinstance(node, ast.Call):
        inner = "，".join(_render_labels(a, labels) for a in node.args)
        return f"{node.func.id}({inner})"
    if isinstance(node, (ast.List, ast.Tuple)):
        return "[" + "，".join(_render_labels(e, labels) for e in node.elts) + "]"
    if isinstance(node, ast.Compare):
        parts = [_render_labels(node.left, labels)]
        for op, comp in zip(node.ops, node.comparators):
            parts.append({ast.Eq: "=", ast.NotEq: "≠", ast.Lt: "<",
                          ast.LtE: "≤", ast.Gt: ">", ast.GtE: "≥"}[type(op)])
            parts.append(_render_labels(comp, labels))
        return " ".join(parts)
    return "…"
