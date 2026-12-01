#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 数值复算闸：正文里的数字，按正文里的公式算得出来吗。

**为什么有这道闸**：交付的第一份真实交底书里，同一张表 6 行有 3 行的备用裕度与公式对不上
（为了让某时段落进目标档位而倒推数字）；煤机度电成本公式少除 1000、气机热耗高了 40 倍。
写后闸只验"有没有公式、有没有参数范围"，从不验"这个数算不算得出来"——而代理师或技术
负责人拿计算器按一下就会发现，材料的可信度当场归零。这是外部审计（GPT）复算出来的，
不是自己发现的。

**做法**：声明式数值台账。台账登记关键量的定义式、常量与样本，脚本重算并与
正文/表格里出现的数字比对。**不做通用的"公式↔表格自动对齐"**——那是 AI-complete 的；
能可靠做到的是"你声明了什么，我就替你算什么"。

台账格式：
{
  "常量": {"C_avail": 9450, "T_in": 620, "R0": 0.12, "alpha": 12},
  "校验项": [
    {"名称": "备用裕度", "表达式": "(C_avail + T_in - NL) / NL", "容差": 0.005,
     "样本": [{"入": {"NL": 5480}, "值": 0.838, "出处": "6.2 接口层中间量表 03:00"}]},
    {"名称": "煤机度电成本", "表达式": "P_coal * b / 1000", "容差": 5, "单位": "元/兆瓦时",
     "样本": [{"入": {"P_coal": 865, "b": 298}, "值": 257.8, "区间": [210, 400]}]}
  ]
}

## 本次移植改了什么（README 第一节 ①②③；判据本身一条没动）

1. **路径全部参数注入**：去掉 `load_config`，台账路径与草稿路径都由调用方给
   （`--ledger` / `--files`）。共用模块不认任何一个 harness 的目录约定。
2. **数值串归一**：`值`/`区间` 允许写成 `"1,128"`（千分位）、`"12%"`（→0.12，
   比对时同样按百分比理解）、`"1.2e-3"`。旧实现直接 `float(claimed)`，遇到这三种
   写法**抛异常退出**——而台账是人手写的，千分位和百分号几乎必然出现。
   归一化失败也报成一条错误，不再让整道闸崩掉（崩掉时钩子只看到非零码，
   分不清是"数字错了"还是"台账写法没认出来"）。
3. **`_appears` 认千分位与百分号**：台账写 1128、正文写「1,128」时不再误报脱节。
4. **退出码**：由 protocol 决定（patent 0/1 或 three 0/1/2）。

用法（CLI）:
    python3 -m formula_kit.numeric --ledger config/数值台账.json --files 草稿/*.md
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
from pathlib import Path

# 直接跑（`python3 .../numeric.py`）时没有包上下文，相对 import 会炸。见 sanity.py 同处注释。
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "formula_kit"

from . import protocol                                       # noqa: E402

from .protocol import BLOCK                                  # noqa: E402


class LedgerError(Exception):
    """台账损坏（文件缺失/JSON 坏了/结构不对）。执行错误级。"""


class Err(str):
    """一条复算错误。

    **仍然是字符串**——这道闸的产物一直是人读的一行话，转成对象会让所有调用方
    跟着改。同时挂上 `code`/`level`，protocol 才能按级别算退出码。
    """
    def __new__(cls, msg, code="numeric_mismatch", level=BLOCK):
        o = super().__new__(cls, msg)
        o.code = code
        o.level = level
        return o


# 安全求值：只允许算术与白名单函数，不碰属性、下标、调用任意对象
_ALLOWED_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv,
    ast.USub, ast.UAdd, ast.Call, ast.Compare, ast.Lt, ast.Gt, ast.LtE, ast.GtE,
)


def _round_half_up(x: float, nd: int = 0) -> float:
    """就近取整，恰为半档时一律进位。

    不用 Python 内建的 round——它是银行家舍入（round(0.5) == 0），
    而正文里写 round 指的是工程口径的四舍五入。量化、离散档位、分辨率取整
    这类实施例几乎必然踩到半档值，两种口径会给出不同数字。"""
    m = 10 ** nd
    return math.copysign(math.floor(abs(x) * m + 0.5) / m, x)


_FUNCS = {
    "exp": math.exp, "log": math.log, "sqrt": math.sqrt, "abs": abs,
    "min": min, "max": max, "sin": math.sin, "cos": math.cos, "pow": pow,
    # 取整族：离散档位、下发分辨率、量化残差类实施例的必需品
    "round": _round_half_up, "floor": math.floor, "ceil": math.ceil,
    # 误差函数族：凡是把「置信水平 ↔ 误告警率 / 达成概率」写成数的实施例都要用到
    # 标准正态分布函数。没有它就只能在台账里塞一串 Abramowitz-Stegun 多项式近似，
    # 那串东西本身没人复核得动，等于把该复算的数变成不可复算的数。
    "erf": math.erf, "erfc": math.erfc,
    # Φ(x) 与其补，直接按名字给出——比让每份台账各写一遍 0.5*(1+erf(x/sqrt(2))) 可靠
    "Phi": lambda x: 0.5 * (1.0 + math.erf(x / math.sqrt(2.0))),
    "Phic": lambda x: 0.5 * math.erfc(x / math.sqrt(2.0)),
}

# 数学常量：装置与结构类的台账几乎每条都要算圆周长、圆面积、圆管容积，
# 没有 pi 就只能在表达式里写死 3.1416，复算闸校的就成了「我抄得准不准」而不是
# 「公式对不对」，且精度损失会把本来一致的数顶出容差。
_CONSTS = {"pi": math.pi, "e": math.e}


def safe_eval(expr: str, env: dict) -> float:
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise ValueError("表达式含不允许的语法: %s" % type(node).__name__)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
                raise ValueError("只允许调用白名单函数 %s" % sorted(_FUNCS))
    return float(eval(compile(tree, "<ledger>", "eval"), {"__builtins__": {}},
                      {**_FUNCS, **_CONSTS, **env}))


class ValueFormatError(ValueError):
    """台账里的数值串归一化不了。报成一条错误，不让整道闸崩掉。"""


_NUM_RE = re.compile(r"^[+-]?(?:\d[\d,]*)?(?:\.\d+)?(?:[eE][+-]?\d+)?$")


def to_number(v):
    """台账数值归一 → (数值, 是否百分比写法)。

    人手写的台账里这三种写法几乎必然出现，旧实现一个都不认、直接 `float()` 抛异常：
      "1,128"   千分位   → 1128.0
      "12%"     百分号   → 0.12（**比对时同样按百分比理解**：正文写 12%，
                          公式算出来的是 0.12，两边要在同一口径上比）
      "1.2e-3"  科学计数 → 0.0012
    """
    if isinstance(v, bool):
        raise ValueFormatError("布尔值不是数字：%r" % v)
    if isinstance(v, (int, float)):
        return float(v), False
    if not isinstance(v, str):
        raise ValueFormatError("认不出的数值类型：%r" % (v,))
    s = v.strip().replace("，", ",").replace("％", "%")
    pct = s.endswith("%")
    if pct:
        s = s[:-1].strip()
    s = s.replace(",", "") if _NUM_RE.match(s) else s
    try:
        x = float(s)
    except Exception:                                        # noqa: BLE001
        raise ValueFormatError("认不出的数值写法：%r（认千分位 1,128、百分号 12%%、科学计数 1.2e-3）" % (v,))
    return (x / 100.0 if pct else x), pct


def check(ledger: dict, draft_text: str = "") -> list:
    errs = []
    consts = ledger.get("常量") or {}

    for item in ledger.get("校验项") or []:
        name = item.get("名称", "?")
        expr = item.get("表达式")
        unit = item.get("单位", "")
        try:
            tol = to_number(item.get("容差", 0.005))[0]
        except ValueFormatError as e:
            errs.append(Err("%s: 容差%s" % (name, e), "value_error"))
            continue
        if not expr:
            errs.append(Err("%s: 台账缺「表达式」" % name, "expr_error"))
            continue

        for i, s in enumerate(item.get("样本") or [], 1):
            env = {**consts, **(s.get("入") or {})}
            where = s.get("出处") or "第%d个样本" % i
            try:
                got = safe_eval(expr, env)
            except Exception as e:        # 表达式写错也要报出来，不能静默跳过
                errs.append(Err("%s[%s]: 表达式无法求值——%s" % (name, where, e), "expr_error"))
                continue

            claimed = s.get("值")
            if claimed is not None:
                try:
                    val, pct = to_number(claimed)
                except ValueFormatError as e:
                    errs.append(Err("%s[%s]: 「值」%s" % (name, where, e), "value_error"))
                    continue
                if abs(got - val) > tol:
                    errs.append(Err(
                        "%s[%s]: 正文写 %s%s，按公式复算为 %.4g%s（容差 %s）——数字与公式对不上"
                        % (name, where, claimed, unit, got, unit, tol)))
                elif draft_text and not _appears(draft_text, val, claimed):
                    errs.append(Err(
                        "%s[%s]: 台账登记的 %s 在草稿里找不到——台账与正文已脱节"
                        % (name, where, claimed), "ledger_drift"))

            rng = s.get("区间")
            if rng:
                try:
                    lo = to_number(rng[0])[0]
                    hi = to_number(rng[1])[0]
                except (ValueFormatError, IndexError, TypeError) as e:
                    errs.append(Err("%s[%s]: 「区间」认不出来——%s" % (name, where, e),
                                    "value_error"))
                    continue
                if not (lo <= got <= hi):
                    errs.append(Err(
                        "%s[%s]: 复算值 %.4g%s 落在正文声称区间 %s~%s%s 之外——量纲或系数有误"
                        % (name, where, got, unit, rng[0], rng[1], unit),
                        "numeric_out_of_range"))
    return errs


def _appears(text: str, value, raw=None) -> bool:
    """台账登记的数值是否真的出现在草稿里（防台账与正文各说各话）。

    候选写法要覆盖人在正文里可能的写法，否则闸会把"写法不同"误报成"脱节"：
    原样串（"1,128"）、千分位、百分号（0.12 → 12%）都算数。
    """
    v = float(value)
    cands = {"%g" % v, "%.1f" % v, "%.2f" % v, "%.3f" % v}
    if isinstance(raw, str):
        cands.add(raw.strip())
    iv = abs(v)
    if iv >= 1000 and float(int(v)) == v:                    # 1128 → 1,128
        cands.add("{:,}".format(int(v)))
    p = v * 100.0
    for c in ("%g" % p, "%.1f" % p, "%.2f" % p):             # 0.12 → 12%
        cands.add(c + "%")
    for cand in cands:
        if not cand:
            continue
        if re.search(r"(?<![\d.])" + re.escape(cand) + r"(?![\d])", text):
            return True
    return False


def load_ledger(path) -> dict:
    p = Path(path)
    if not p.exists():
        raise LedgerError("数值台账不存在：%s" % p)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:                                   # noqa: BLE001
        raise LedgerError("数值台账解析失败（%s）：%s: %s" % (p, type(e).__name__, e)) from e
    if not isinstance(data, dict):
        raise LedgerError("数值台账须是对象：%s" % p)
    return data


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="数值复算闸")
    protocol.add_protocol_args(ap)
    ap.add_argument("--ledger", default=None, help="数值台账 json（必填；共用模块不猜路径）")
    ap.add_argument("--allow-missing-ledger", action="store_true",
                    help="台账不存在时按「跳过」返 0（无台账的项目用）")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)

    try:
        if not a.ledger:
            ap.error("必须用 --ledger 指定数值台账（共用模块不猜路径）")
        p = Path(a.ledger)
        if not p.exists() and a.allow_missing_ledger:
            print("⚠️  没有数值台账（%s）——跳过复算。" % p)
            print("   建议登记：正文里每一个由公式算出来的关键数字。")
            return 0
        ledger = load_ledger(p)
        paths = protocol.require_files(a, ap)
        text = "\n".join(x.read_text(encoding="utf-8") for x in paths if x.exists())
        errs = check(ledger, text)
    except Exception as e:                                   # noqa: BLE001
        print("❌ check_numeric_consistency 执行错误：%s: %s" % (type(e).__name__, e))
        return protocol.error_code(a.protocol)

    if errs:
        print("❌ 数值复算闸未通过（%d 项）：" % len(errs))
        for e in errs:
            print("  - %s" % e)
        print("\n数字与公式对不上，代理师按一下计算器就会发现——改数字或改公式，别放着。")
    else:
        n = sum(len(i.get("样本") or []) for i in ledger.get("校验项") or [])
        print("✅ 数值复算闸通过：%d 个样本按正文公式复算一致" % n)
    return protocol.exit_code(errs, a.protocol)


if __name__ == "__main__":
    raise SystemExit(main())
