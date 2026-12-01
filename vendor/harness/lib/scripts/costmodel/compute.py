#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""锁定载荷计算：测算模型 → 全部数字。

「锁定载荷」的意思是——所有数字在这里一次算定，正文只引用不重算。
某综合能源项目的教训：第六章的数字曾由 scratchpad 里的临时脚本算出，
随会话消失，改一个参数要手工重算全章。本模块就是为消灭那种做法而写。

计算顺序（后者依赖前者，不可颠倒）：
    参数 → 派生量 → 收益品种 → 成本项 → 期次 → 现金流
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from cashflow import CostItem, Phase, RevenueItem, build_cashflow
from dsl_eval import EvalContext, Value, collect_names, eval_expr
from unit_check import parse_unit


class ComputeError(ValueError):
    """计算期错误。一律抛出，绝不静默返回 0——静默的错会一路传到正文里。"""


@dataclass
class LineItem:
    """一个测算行。对标 VPP 引擎的 LineItem：带出处、带算式、带单位。"""
    id: str
    名称: str
    分层: str
    金额: float
    单位: str
    表达式: str
    代入式: str
    折减因子: list[str] = field(default_factory=list)
    适用口径: list[str] = field(default_factory=list)


def _fmt(x: float) -> str:
    """算式里的数字格式：整数不带小数点，小数最多四位且去尾零。"""
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}"
    return f"{x:,.4f}".rstrip("0").rstrip(".")


def _substituted(expr: str, ctx: EvalContext) -> str:
    """把表达式里的名字换成取值，生成可核对的代入式。"""
    out = expr
    for name in sorted(collect_names(expr), key=len, reverse=True):
        v = ctx.names.get(name)
        if v is not None:
            out = out.replace(name, _fmt(v.num))
    return out


def _param_values(model: dict) -> tuple[dict[str, Value], list[dict]]:
    """返回 (可用参数, 待补参数)。

    取值为 null 表示该量待客户提供。按取值纪律，缺 L3 的收益品种**整条不计**、
    列入待补清单，而不是拿默认值硬算——硬算出来的收益写进报告就是虚报。
    """
    names: dict[str, Value] = {}
    pending: list[dict] = []
    for p in model.get("参数", []):
        pid = p.get("参数ID")
        if not pid:
            raise ComputeError(f"参数缺 参数ID: {p}")
        if p.get("取值") is None:
            pending.append({"参数ID": pid, "单位": p.get("单位", ""),
                            "取值依据": p.get("取值依据", ""), "来源层": p.get("来源层", "")})
            continue
        try:
            names[pid] = Value(float(p["取值"]), parse_unit(p.get("单位")))
        except (TypeError, ValueError) as e:
            raise ComputeError(f"参数 {pid} 取值无法解析: {e}") from e
    return names, pending


def _merge_lists(model: dict, base_key: str, add_key: str) -> list[dict]:
    """预设条目 + 项目新增条目。新增的同 id 覆盖预设的。"""
    out = {i["id"]: i for i in model.get(base_key, []) if isinstance(i, dict) and "id" in i}
    for i in model.get(add_key, []):
        if isinstance(i, dict) and "id" in i:
            out[i["id"]] = i
    return list(out.values())


def _resolve_derived(model: dict, ctx: EvalContext) -> tuple[list[dict], list[dict]]:
    """派生量按依赖顺序反复求解，直到不再有进展。"""
    todo = _merge_lists(model, "派生量", "新增派生量")
    resolved: list[dict] = []
    blocked: list[dict] = []
    while todo:
        progressed = False
        still: list[dict] = []
        for d in todo:
            if collect_names(d["expr"]) - set(ctx.names):
                still.append(d)
                continue
            ctx.names[d["id"]] = eval_expr(d["expr"], ctx)
            resolved.append(d)
            progressed = True
        if not progressed:
            for d in still:
                blocked.append({"id": d["id"], "标签": d.get("标签", d["id"]),
                                "缺": sorted(collect_names(d["expr"]) - set(ctx.names))})
            break
        todo = still
    return resolved, blocked


def _applies(item: dict, 口径: str) -> bool:
    scope = item.get("适用口径")
    return True if not scope else 口径 in scope


def compute(model: dict, 口径: str) -> dict[str, Any]:
    """算出指定口径的完整载荷。口径取自模型的『双口径说明』，如「新增项目」「投资计划」。"""
    names, pending_params = _param_values(model)
    ctx = EvalContext(names=names)
    derived, blocked_derived = _resolve_derived(model, ctx)
    skipped: list[dict] = []

    revenues: list[LineItem] = []
    for r in _merge_lists(model, "收益品种", "新增收益品种"):
        if r.get("启用") is False or not _applies(r, 口径):
            continue
        miss = collect_names(r["expr"]) - set(ctx.names)
        if miss:
            skipped.append({"类": "收益", "id": r["id"], "名称": r.get("名称", r["id"]),
                            "缺": sorted(miss)})
            continue
        val = eval_expr(r["expr"], ctx)
        revenues.append(LineItem(
            id=r["id"], 名称=r.get("名称", r["id"]), 分层=r.get("分层", ""),
            金额=val.num, 单位=str(val.unit), 表达式=r["expr"],
            代入式=_substituted(r["expr"], ctx),
            折减因子=r.get("折减因子", []), 适用口径=r.get("适用口径", []),
        ))

    layer_totals: dict[str, Value] = {}
    for revenue in revenues:
        if not revenue.分层:
            continue
        current = layer_totals.get(revenue.分层)
        layer_totals[revenue.分层] = Value(
            (current.num if current else 0.0) + revenue.金额, parse_unit("元/年"))
    ctx.layer_sums = layer_totals

    costs: list[LineItem] = []
    cost_meta: dict[str, dict] = {}
    for c in _merge_lists(model, "成本项", "新增成本项"):
        if c.get("启用") is False or not _applies(c, 口径):
            continue
        miss = collect_names(c["expr"]) - set(ctx.names)
        if miss:
            skipped.append({"类": "成本", "id": c["id"], "名称": c.get("名称", c["id"]),
                            "缺": sorted(miss)})
            continue
        if "layer_sum" in c["expr"] and not layer_totals:
            skipped.append({"类": "成本", "id": c["id"], "名称": c.get("名称", c["id"]),
                            "缺": ["该口径下无收益分层可供合计"]})
            continue
        val = eval_expr(c["expr"], ctx)
        costs.append(LineItem(
            id=c["id"], 名称=c.get("名称", c["id"]), 分层=c.get("分层", ""),
            金额=val.num, 单位=str(val.unit), 表达式=c["expr"],
            代入式=_substituted(c["expr"], ctx), 适用口径=c.get("适用口径", []),
        ))
        cost_meta[c["id"]] = c

    # ── 现金流 ────────────────────────────────────────────
    phases = [Phase(
        id=p["id"], 投资发生年=p.get("投资发生年", 1), capex占比=p.get("capex占比", 0.0),
        收益起始年=p.get("收益起始年", 1), 收益爬坡=p.get("收益爬坡", [1.0]),
    ) for p in model.get("期次", [])]
    if not phases:
        raise ComputeError("模型未定义『期次』——capex 与收益无法落到年份上")

    cf_rev = [RevenueItem(id=r.id, 名称=r.名称, 分层=r.分层, 金额=r.金额) for r in revenues]
    cf_cost: list[CostItem] = []
    for c in costs:
        meta = cost_meta[c.id]
        capex = 0.0
        life = 0.0
        if meta.get("资本性"):
            cap_ref, life_ref = meta.get("capex总额"), meta.get("折旧年限参数")
            if cap_ref not in ctx.names or life_ref not in ctx.names:
                raise ComputeError(
                    f"成本项 {c.id} 标为资本性，但 capex总额『{cap_ref}』或折旧年限『{life_ref}』"
                    f"在参数与派生量中都找不到"
                )
            capex, life = ctx.names[cap_ref].num, ctx.names[life_ref].num
        cf_cost.append(CostItem(
            id=c.id, 名称=c.名称, 分层=c.分层, 金额=c.金额,
            资本性=bool(meta.get("资本性")), capex总额=capex, 折旧年限=life,
            归属期次=meta.get("归属期次"), 随收益缩放=bool(meta.get("随收益缩放")),
        ))

    rate = float(model.get("折现率", 0.08))
    horizon = model.get("测算期")
    kw = {"测算期上限": horizon, "测算期下限": horizon} if horizon else {}
    cf = build_cashflow(cf_rev, cf_cost, phases, rate, **kw)

    return {
        "口径": 口径,
        "待补参数": pending_params,
        "未纳入": skipped,
        "未求解派生量": blocked_derived,
        "参数": {k: {"取值": v.num, "单位": str(v.unit)} for k, v in ctx.names.items()},
        "派生量": [{"id": d["id"], "标签": d.get("标签", d["id"]),
                    "取值": ctx.names[d["id"]].num, "单位": str(ctx.names[d["id"]].unit),
                    "表达式": d["expr"], "代入式": _substituted(d["expr"], ctx)} for d in derived],
        "收益": [asdict(r) for r in revenues],
        "成本": [asdict(c) for c in costs],
        "现金流": {
            "测算期": cf.测算期, "年份": cf.年份,
            "收益": cf.revenue_cashflow, "运营成本": cf.opex_cashflow,
            "投资支出": cf.capex_cashflow, "净现金流": cf.net_cashflow,
            "累计净现金流": cf.cumulative_cashflow, "残值": cf.残值,
        },
        "结论": {
            "总投资": cf.总投资, "静态回收期": cf.静态回收期, "NPV": cf.NPV,
            "ROI": cf.ROI, "折现率": cf.折现率,
            "年收益合计": sum(r.金额 for r in revenues),
        },
    }
