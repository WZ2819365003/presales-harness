#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图表数据契约：每张图同时输出 <图ID>.data.json。

校验针对这份 JSON，不针对 PNG 像素——从图像里抽数值不可靠。
图数据与锁定载荷同源，参数一改，图跟着变，不会出现「图上的数与正文对不上」。
"""
from __future__ import annotations

import json
from pathlib import Path

W = 10_000.0


def cashflow_chart(payload: dict, scope: str) -> dict:
    cf = payload[scope]["现金流"]
    c = payload[scope]["结论"]
    return {
        "图ID": "cashflow",
        "标题": f"{scope}口径逐年现金流与投资回收曲线",
        "单位": "万元",
        "系列": [
            {"名称": "年度净现金流", "类型": "bar",
             "数据": [round(v / W, 2) for v in cf["净现金流"]]},
            {"名称": "累计净现金流", "类型": "line",
             "数据": [round(v / W, 2) for v in cf["累计净现金流"]]},
        ],
        "横轴": [f"第{y}年" for y in cf["年份"]],
        "标注": {"静态投资回收期": round(c["静态回收期"], 2) if c["静态回收期"] else None},
    }


def composition_chart(payload: dict) -> dict:
    scopes = list(payload)
    return {
        "图ID": "composition",
        "标题": "两个口径的投资与收益构成对比",
        "单位": "万元",
        "分组": [
            {"名称": "建设投资构成", "口径": {
                s: [{"项": c["名称"], "值": round(c["金额"] / W, 2)}
                    for c in payload[s]["成本"] if c["金额"] > 0] for s in scopes}},
            {"名称": "稳态年收益构成", "口径": {
                s: [{"项": r["名称"], "值": round(r["金额"] / W, 2)}
                    for r in payload[s]["收益"]] for s in scopes}},
        ],
    }


def sensitivity_chart(rows: list[dict], base: float) -> dict:
    return {
        "图ID": "sensitivity",
        "标题": "关键参数正负两成扰动对回收期的影响",
        "单位": "年",
        "基准": round(base, 2),
        "系列": [{"参数": r["参数ID"], "下调20%": r["lo"], "上调20%": r["hi"],
                  "幅度": round(r["幅度"], 2)} for r in rows],
    }


def dump(chart: dict, outdir: Path) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    p = outdir / f"{chart['图ID']}.data.json"
    p.write_text(json.dumps(chart, ensure_ascii=False, indent=1), encoding="utf-8")
    return p
