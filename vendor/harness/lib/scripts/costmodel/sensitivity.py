#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""参数扰动与情景批量求解（服务可选层 9）。

只扰动 L1 市场政策参数与 L2 工程系数——L3 客户规模量是客户的实际情况，
不属于不确定性来源，扰动它等于假设客户的资产规模会变，没有意义。
"""
from __future__ import annotations

import copy

from compute import compute

DELTA = 0.2
PERTURBABLE_LAYERS = ("L1", "L2")


def _with(model: dict, pid: str, factor: float) -> dict:
    m = copy.deepcopy(model)
    for p in m.get("参数", []):
        if p.get("参数ID") == pid and p.get("取值") is not None:
            p["取值"] = p["取值"] * factor
    return m


def _payback(model: dict, scope: str) -> float | None:
    try:
        return compute(model, scope)["结论"]["静态回收期"]
    except Exception:
        return None


def run_sensitivity(model: dict, scope: str, delta: float = DELTA) -> list[dict]:
    """逐参数正负扰动，按对回收期的影响幅度排序。"""
    forced = set(model.get("敏感性强制项", []))
    targets = [
        p["参数ID"] for p in model.get("参数", [])
        if p.get("取值") is not None
        and (p.get("来源层") in PERTURBABLE_LAYERS or p["参数ID"] in forced)
    ]
    rows: list[dict] = []
    for pid in targets:
        lo = _payback(_with(model, pid, 1 - delta), scope)
        hi = _payback(_with(model, pid, 1 + delta), scope)
        if lo is None and hi is None:
            continue
        span = abs((lo or 99) - (hi or 99))
        if span < 1e-6:
            continue        # 该参数不影响本口径结论，不占版面
        rows.append({"参数ID": pid, "lo": lo, "hi": hi, "幅度": span})
    return sorted(rows, key=lambda r: -r["幅度"])


def run_scenarios(model: dict, scope: str, pid: str, values: list[float]) -> list[dict]:
    """单参数多取值的情景对比（如日等效充放次数 1.0 / 1.5 / 2.0）。"""
    out = []
    for v in values:
        m = copy.deepcopy(model)
        for p in m.get("参数", []):
            if p.get("参数ID") == pid:
                p["取值"] = v
        c = compute(m, scope)["结论"]
        out.append({"取值": v, "年收益": c["年收益合计"], "回收期": c["静态回收期"], "NPV": c["NPV"]})
    return out
