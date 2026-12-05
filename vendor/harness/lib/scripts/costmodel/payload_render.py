#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""锁定载荷 → markdown 片段。

写作方不手写测算数字，从这里取渲染好的表格与公式块。这是「数字如何进正文」
三通道里的第一条：表格与图表全部由脚本生成，写作方不改字。

层号对应 assets/contracts/测算章骨架.json。
"""
from __future__ import annotations

W = 10_000.0


def _wan(x: float) -> str:
    return f"{x / W:,.2f}"


def _scope_cols(payload: dict) -> list[str]:
    return list(payload.keys())


def render_layer(payload: dict, layer: str) -> str | None:
    fn = {
        "2": _resources, "3": _derived, "5": _investment,
        "6": _formulas, "7": _revenue_cost_net, "8": _cashflow,
    }.get(str(layer))
    return fn(payload) if fn else None


def _resources(payload: dict) -> str:
    """层 2 资源盘点——从参数里挑规模量。"""
    scope = next(iter(payload.values()))
    rows = [(k, v) for k, v in scope["参数"].items()
            if v["单位"] in ("kW", "kWh", "kWh/年") and v["取值"] >= 1000]
    out = ["[TABLE: 园区资源盘点]", "", "| 参数ID | 规模 | 单位 |", "|----|----|----|"]
    out += [f"| {k} | {v['取值']:,.0f} | {v['单位']} |" for k, v in sorted(rows)]
    return "\n".join(out)


def _derived(payload: dict) -> str:
    """层 3 派生量计算过程——每步一行，中间值全部落表。"""
    scope = next(iter(payload.values()))
    out = ["[TABLE: 派生量计算过程]", "", "| 派生量 | 取值 | 单位 | 算式 |", "|----|----|----|----|"]
    for d in scope["派生量"]:
        out.append(f"| {d['标签']} | {d['取值']:,.2f} | {d['单位']} | {d['代入式']} |")
    return "\n".join(out)


def _investment(payload: dict) -> str:
    """层 5 投资明细——必须带「测算方式」列。"""
    cols = _scope_cols(payload)
    out = ["[TABLE: 建设投资明细]", "",
           "| 预算项目 | " + " | ".join(f"{c}/万元" for c in cols) + " | 测算方式 |",
           "|----" * (len(cols) + 2) + "|"]
    ids: dict[str, dict] = {}
    for sc in payload.values():
        for c in sc["成本"]:
            ids.setdefault(c["id"], c)
    for cid, meta in ids.items():
        cells = []
        for c in cols:
            hit = next((x for x in payload[c]["成本"] if x["id"] == cid), None)
            cells.append(_wan(hit["金额"]) if hit else "—")
        out.append(f"| {meta['名称']} | " + " | ".join(cells) + f" | {meta['代入式'][:48]} |")
    return "\n".join(out)


def _formulas(payload: dict) -> str:
    """层 6 分项收益公式——符号式与代入式配对。"""
    scope = next(iter(payload.values()))
    out = []
    for i, r in enumerate(scope["收益"], 1):
        out += [f"```formula {i}", r["表达式"], "```", "", "代入计算，可得：", "",
                "```formula", f"{r['代入式']}≈{_wan(r['金额'])}", "```", "",
                f"即{r['名称']}约 **{_wan(r['金额'])} 万元**。", ""]
    return "\n".join(out)


def _revenue_cost_net(payload: dict) -> str:
    """层 7 收益／支出／净收益——三张表分列，不得合并。"""
    cols = _scope_cols(payload)
    hdr = "| 项目 | " + " | ".join(f"{c}/万元" for c in cols) + " |"
    sep = "|----" * (len(cols) + 1) + "|"
    blocks = []

    for title, key in (("稳定运营期年收益测算", "收益"), ("年运营支出测算", "成本")):
        ids: dict[str, str] = {}
        for sc in payload.values():
            for it in sc[key]:
                ids.setdefault(it["id"], it["名称"])
        rows = [f"[TABLE: {title}]", "", hdr, sep]
        for iid, name in ids.items():
            cells = [next((_wan(x["金额"]) for x in payload[c][key] if x["id"] == iid), "—")
                     for c in cols]
            rows.append(f"| {name} | " + " | ".join(cells) + " |")
        tot = [_wan(sum(x["金额"] for x in payload[c][key])) for c in cols]
        rows.append("| **合计** | " + " | ".join(f"**{t}**" for t in tot) + " |")
        blocks.append("\n".join(rows))

    net = [f"[TABLE: 稳定运营期年净收益汇总]", "", hdr, sep]
    for label, fn in (("年收益合计", lambda p: sum(x["金额"] for x in p["收益"])),
                      ("减：年运营支出合计", lambda p: sum(x["金额"] for x in p["成本"])),
                      ("**年净收益**", lambda p: sum(x["金额"] for x in p["收益"])
                       - sum(x["金额"] for x in p["成本"]))):
        net.append(f"| {label} | " + " | ".join(_wan(fn(payload[c])) for c in cols) + " |")
    net.append("| 对应建设投资 | "
               + " | ".join(_wan(payload[c]["结论"]["总投资"]) for c in cols) + " |")
    blocks.append("\n".join(net))
    return "\n\n".join(blocks)


def _cashflow(payload: dict) -> str:
    """层 8 逐年现金流——带数值着色标记。"""
    scope_name = _scope_cols(payload)[0]
    cf = payload[scope_name]["现金流"]
    out = [f"[TABLE: {scope_name}口径逐年现金流测算（单位：万元） | 数值着色]", "",
           "| 年份 | 年收益 | 运营成本 | 投资支出 | 年度净现金流 | 累计净现金流 |",
           "|----|----|----|----|----|----|"]
    for i, y in enumerate(cf["年份"]):
        inv = _wan(cf["投资支出"][i]) if cf["投资支出"][i] else "—"
        neg = lambda v: ("−" + _wan(-v)) if v < 0 else _wan(v)  # noqa: E731
        out.append(f"| 第 {y} 年 | {_wan(cf['收益'][i])} | {_wan(cf['运营成本'][i])} | {inv} "
                   f"| {neg(cf['净现金流'][i])} | {neg(cf['累计净现金流'][i])} |")
    c = payload[scope_name]["结论"]
    pay = c["静态回收期"]
    payback = f"静态投资回收期 {pay:.2f} 年" if pay is not None else "测算期内未收回投资"
    out += ["", f"注：第 {cf['测算期']} 年净现金流含测算期末残值 {_wan(cf['残值'])} 万元。"
                f"{payback}，净现值 {_wan(c['NPV'])} 万元。"]
    return "\n".join(out)
