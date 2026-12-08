"""按 AI 的测算项规划建测算模型：拼模型、试算、过三条底线、定披露档和测算图。

试算直接调工作区里的测算引擎（Harness 脚本只能运行时按路径导入）。三条底线：
1. 客户规模要有本客户原文（拼模型时已核，见 calc_catalog.assemble）；
2. 结果单位不是“元/年”的项不计入；
3. 必要成本缺失（选了的成本项没算出来，或没有建设投资）时不出净收益、净现值和回收期。
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

from presales.domain import calc_rules
from presales.scenario import calc_catalog

TIERS = ("简版", "中版", "详版")
CAPTIONS = {
    "31": "稳定年收益与成本构成",
    "32": "逐年累计净现金流",
    "41": "净现值对关键参数的敏感性",
}
SWING = 0.2
"""敏感性试算的变动幅度（±20%）。"""
TOP_PARAMS = 2


def engine(work: Path) -> Callable[[dict[str, Any], str], dict[str, Any]]:
    """工作区测算引擎的 compute(模型, 口径)。"""
    scripts = work / "lib/scripts"
    for folder in (scripts, scripts / "costmodel"):
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    return importlib.import_module("compute").compute


def _without(model: dict[str, Any], ids: set[str]) -> dict[str, Any]:
    trial = deepcopy(model)
    for key in ("收益品种", "成本项"):
        trial[key] = [row for row in trial[key] if row["id"] not in ids]
    return trial


def sensitivity(
    model: dict[str, Any], compute: Callable[..., dict[str, Any]]
) -> list[dict[str, Any]]:
    """净现值对参数的单变量敏感性：取摆幅最大的两个参数，各 ±20%。"""
    labels = {p["参数ID"]: p["标签"] for p in model["参数"]}
    swings = []  # 不影响净现值的参数摆幅为零，自然排在后面并被剔除
    for param in model["参数"]:
        pid, value = param["参数ID"], param.get("取值")
        if not value or param.get("取值依据") == "单位换算常量":
            continue
        npvs = []
        for delta in (-SWING, SWING):
            trial = deepcopy(model)
            row = next(p for p in trial["参数"] if p["参数ID"] == pid)
            row["取值"] *= 1 + delta
            npvs.append(round(compute(trial, "默认")["结论"]["NPV"] / 10000, 2))
        swings.append((abs(npvs[1] - npvs[0]), pid, npvs))
    swings.sort(key=lambda x: (-x[0], x[1]))
    return [
        {"变量": labels[pid], "变化率": delta, "净现值万元": npv}
        for _, pid, npvs in swings[:TOP_PARAMS]
        if npvs[0] != npvs[1]
        for delta, npv in zip((-SWING, SWING), npvs, strict=True)
    ]


def build(work: Path, tier: str, calc: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """拼模型、试算、过底线，返回 (测算模型, 测算记录)。

    Args:
        work: 工作区（已铺好 Harness 脚本）。
        tier: 大纲定的档位，决定披露多少和画几张图。
        calc: {"rows": 大纲的测算项规划, "answer": 取参回答, "source": 本客户资料原文}。

    Returns:
        测算记录写进项目配置的“测算”：披露档、完整与否、计入/未计入/待补、参数出处、图。
    """
    catalogs = calc_catalog.load()
    model, record = calc_catalog.assemble(catalogs, calc["rows"], calc["answer"], calc["source"])
    compute = engine(work)
    payload = compute(model, "默认")
    totals = {
        calc_catalog.total_id(a["id"]): a["id"] for a in record["新增项"] if a["类"] == "投资"
    }
    wrong = calc_rules.check_items(payload) + calc_rules.check_totals(payload, totals)
    if wrong:
        model = _without(model, {row["id"] for row in wrong})
        payload = compute(model, "默认")
    kinds = calc_catalog.entries(catalogs)
    wanted = [i for i in record["建议项"] if kinds[i]["类"] == "成本"]
    wanted += [a["id"] for a in record["新增项"] if a["类"] in ("成本", "投资")]
    complete = bool(payload["收益"]) and calc_rules.costs_complete(payload, wanted)
    blank = {m["参数ID"]: m["标签"] for m in record["待补"]}

    def lacking(row: Mapping[str, Any]) -> str:
        # 引擎报的是缺哪个派生量；换成背后真正缺的参数，读者才知道要补什么
        if row["id"] in kinds:
            needed = [p["参数ID"] for p in calc_catalog.requirements(catalogs, [row["id"]])[0]]
        else:
            needed = [n for a in record["新增项"] if a["id"] == row["id"] for n in a["参数"]]
        return "缺参数：" + "、".join([blank[n] for n in needed if n in blank] or row["缺"])

    missing = [
        {"id": row["id"], "名称": row["名称"], "原因": lacking(row)}
        for row in payload.get("未纳入", [])
    ]
    record["未计入"] = [*record["未计入"], *wrong, *missing]
    record["计入"] = [
        {"id": row["id"], "名称": row["名称"], "类": kind, "金额": row["金额"],
         "表达式": row["表达式"], "代入式": row["代入式"]}
        for kind, key in (("收益", "收益"), ("成本", "成本"))
        for row in payload.get(key, [])
    ]  # fmt: skip
    # 档位管文字颗粒度（披露几层表）；图跟着数据走：有计入项画构成图，成本齐全才画回收图，
    # 有对净现值敏感的参数才画敏感性图。图数不按档位定死。
    charts: list[str] = []
    if payload["收益"]:  # 没有收益项（如医院只核成本）不画收益构成图
        charts.append("31")
    rows = sensitivity(model, compute) if complete else []
    if complete:
        charts += ["32", "41"] if rows else ["32"]  # complete 已要求有收益项
    record.update(
        披露=tier if tier in TIERS else "中版",
        完整=complete,
        图=list(charts),
        图题={key: CAPTIONS[key] for key in charts},
        敏感性=rows,
    )
    return model, record


def summary(record: Mapping[str, Any]) -> str:
    """给测算章写作代理看的口径摘要：计入什么、没计入什么、参数从哪来。"""
    lines = ["计入测算的项："]
    lines += [f"- {r['名称']}（{r['类']}）= {r['表达式']}" for r in record["计入"]] or ["- 无"]
    if record["未计入"]:
        lines.append("没有计入的项（正文要说明原因，不能写成已计入）：")
        lines += [f"- {r['名称']}：{r['原因']}" for r in record["未计入"]]
    if record["待补"]:
        lines.append("待补参数（资料里没有，要列为尽调事项）：")
        lines += [f"- {r['标签']}：{r['原因']}" for r in record["待补"]]
    lines.append("参数出处：")
    lines += [f"- {p['标签']}：{p['出处']}" for p in record["参数"]]
    if not record["完整"]:
        lines.append("必要成本缺数据：正文不写净收益、净现值和回收期，只说明还缺什么。")
    return "\n".join(lines)
