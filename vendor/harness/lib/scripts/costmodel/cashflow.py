#!/usr/bin/env python3
"""期次展开、收益爬坡、残值、五条现金流序列、静态回收期、NPV、ROI。

**本模块存在的全部意义是一条红线：损益口径与现金流口径不混算。**

- 损益口径（第 5.3 节的年化成本表）：capex 按折旧年限摊销，得到"年化投资成本"。
- 现金流口径（本模块）：capex 按**实际支付年**一次性计入，绝不摊销、绝不折旧。

两者并存但永不相加。设计 v3 曾把二者混在一起，写出
`NPV = Σ净现金流/(1+r)^y − Σcapex/(1+r)^y`——而净现金流里已经扣过 capex，
等于把投资扣了两遍，NPV 被系统性压低。参考实现 vvp_policy_agent 用
"分母剔除年化 capex"打补丁绕开同一个坑；这里从根上分离两套口径。
"""
from __future__ import annotations

from dataclasses import dataclass, field


class CashflowError(ValueError):
    """现金流模型定义有误。"""


@dataclass
class Phase:
    id: str
    投资发生年: int
    capex占比: float = 0.0
    收益起始年: int = 1
    收益爬坡: list[float] = field(default_factory=lambda: [1.0])

    def ramp(self, year: int) -> float:
        """第 year 年的收益爬坡系数：起始年之前为 0，之后按数组逐年取，越界取末值。"""
        if year < self.收益起始年:
            return 0.0
        idx = year - self.收益起始年
        if not self.收益爬坡:
            return 1.0
        return self.收益爬坡[min(idx, len(self.收益爬坡) - 1)]


@dataclass
class RevenueItem:
    id: str
    名称: str
    分层: str
    金额: float          # 稳态年金额（元/年），未乘爬坡
    归属期次: str | None = None


@dataclass
class CostItem:
    id: str
    名称: str
    分层: str
    金额: float          # 损益口径的年额（元/年）——资本性项这里是"年化投资成本"
    资本性: bool = False
    capex总额: float = 0.0    # 仅资本性项有意义；现金流口径用它，不用「金额」
    折旧年限: float = 0.0
    归属期次: str | None = None
    随收益缩放: bool = False   # 平台费、循环成本这类随业务量变动的成本，按当年爬坡缩放


@dataclass
class CashflowResult:
    测算期: int
    年份: list[int]
    revenue_cashflow: list[float]
    opex_cashflow: list[float]
    capex_cashflow: list[float]
    net_cashflow: list[float]
    cumulative_cashflow: list[float]
    未回收余额: list[float]
    残值: float
    总投资: float
    静态回收期: float | None
    NPV: float
    ROI: float | None
    折现率: float


def build_cashflow(
    revenues: list[RevenueItem],
    costs: list[CostItem],
    phases: list[Phase],
    折现率: float,
    测算期上限: int = 15,
    测算期下限: int = 5,
) -> CashflowResult:
    if not phases:
        raise CashflowError("未定义任何期次——至少要有一期，否则 capex 与收益无法落到年份上")
    by_id = {p.id: p for p in phases}

    _validate_unassigned_capex_shares(costs, phases)

    horizon = _horizon(costs, phases, 测算期下限, 测算期上限)
    years = list(range(1, horizon + 1))

    default_phase = min(phases, key=lambda p: p.收益起始年)

    def phase_of(item) -> Phase:
        if item.归属期次:
            if item.归属期次 not in by_id:
                raise CashflowError(
                    f"`{item.id}` 声明的归属期次 `{item.归属期次}` 不在期次表中：{list(by_id)}"
                )
            return by_id[item.归属期次]
        return default_phase

    # ---- 收益：稳态金额 × 当年爬坡 ----
    revenue_flow = [
        sum(r.金额 * phase_of(r).ramp(y) for r in revenues) for y in years
    ]

    # ---- 运营成本：非资本性项。随收益缩放的按爬坡，其余从该期投产年起全额 ----
    def opex_at(c: CostItem, y: int) -> float:
        p = phase_of(c)
        if y < p.收益起始年:
            return 0.0
        return c.金额 * (p.ramp(y) if c.随收益缩放 else 1.0)

    opex_flow = [sum(opex_at(c, y) for c in costs if not c.资本性) for y in years]

    # ---- capex：按实际支付年一次性计入，不摊销 ----
    capex_flow = [0.0 for _ in years]
    for c in costs:
        if not c.资本性 or c.capex总额 <= 0:
            continue
        if c.归属期次:
            p = by_id[c.归属期次]
            _add(capex_flow, p.投资发生年, c.capex总额, horizon, c.id)
        else:
            for p in phases:
                if p.capex占比:
                    _add(capex_flow, p.投资发生年, c.capex总额 * p.capex占比, horizon, c.id)

    # ---- 残值：测算期末未折旧完的部分，计入最后一年 ----
    残值 = 0.0
    for c in costs:
        if not c.资本性 or c.capex总额 <= 0 or c.折旧年限 <= 0:
            continue
        pay_year = (by_id[c.归属期次].投资发生年 if c.归属期次
                    else min(p.投资发生年 for p in phases if p.capex占比) if any(p.capex占比 for p in phases)
                    else default_phase.投资发生年)
        已用年 = horizon - pay_year + 1
        剩余 = max(0.0, (c.折旧年限 - 已用年) / c.折旧年限)
        残值 += c.capex总额 * 剩余

    # ---- 五条序列 ----
    net_flow = [revenue_flow[i] - opex_flow[i] - capex_flow[i] for i in range(horizon)]
    net_flow[-1] += 残值

    cumulative: list[float] = []
    acc = 0.0
    for v in net_flow:
        acc += v
        cumulative.append(acc)

    未回收 = [max(0.0, -c) for c in cumulative]
    总投资 = sum(capex_flow)

    return CashflowResult(
        测算期=horizon,
        年份=years,
        revenue_cashflow=[round(v, 2) for v in revenue_flow],
        opex_cashflow=[round(v, 2) for v in opex_flow],
        capex_cashflow=[round(v, 2) for v in capex_flow],
        net_cashflow=[round(v, 2) for v in net_flow],
        cumulative_cashflow=[round(v, 2) for v in cumulative],
        未回收余额=[round(v, 2) for v in 未回收],
        残值=round(残值, 2),
        总投资=round(总投资, 2),
        静态回收期=_payback(cumulative, net_flow),
        NPV=round(_npv(net_flow, 折现率), 2),
        ROI=_roi(revenue_flow, opex_flow, 总投资),
        折现率=折现率,
    )


# ------------------------------------------------------------------ 内部
def _add(flow: list[float], year: int, amount: float, horizon: int, item_id: str) -> None:
    if year < 1 or year > horizon:
        raise CashflowError(
            f"`{item_id}` 的投资发生年 {year} 落在测算期 1–{horizon} 之外，"
            "这笔投资会被静默丢弃——请检查期次定义"
        )
    flow[year - 1] += amount


def _validate_unassigned_capex_shares(costs: list[CostItem], phases: list[Phase]) -> None:
    """未声明归属期次的资本性成本，按 capex占比 摊到各期；此时占比之和必须为 1。"""
    unassigned = [c for c in costs if c.资本性 and c.capex总额 > 0 and not c.归属期次]
    if not unassigned:
        return
    total = sum(p.capex占比 for p in phases)
    if abs(total - 1.0) > 1e-6:
        raise CashflowError(
            f"存在未声明归属期次的资本性成本 {[c.id for c in unassigned]}，"
            f"需按 capex占比 分摊，但各期占比之和为 {total:.4f}（应为 1）。"
            "要么给这些成本项声明「归属期次」，要么把各期 capex占比 配平"
        )


def _horizon(costs: list[CostItem], phases: list[Phase], lo: int, hi: int) -> int:
    """测算期 = max(各期收益起始年) + **capex 加权平均折旧年限**，钳在 [lo, hi]。

    曾用「最短折旧年限」，实测踩坑：一个储能占投资 75%、寿命 10 年的项目，
    因为附带一套折旧 5 年的软件平台，测算期被截成 6 年——主力资产还没到寿命，
    现金流就被砍断，NPV 与回收期双双失真。

    按 capex 加权平均，测算期由**投资的主体**决定，附属的短寿命资产不再喧宾夺主；
    它们在测算期内的重置需求，由使用方在运营成本中体现（软件通常有年度订阅/升级费）。
    """
    weighted = [(c.capex总额, c.折旧年限) for c in costs
                if c.资本性 and c.折旧年限 > 0 and c.capex总额 > 0]
    if weighted:
        total_capex = sum(w for w, _ in weighted)
        avg_life = sum(w * life for w, life in weighted) / total_capex
    else:
        avg_life = float(lo)
    latest_start = max(p.收益起始年 for p in phases)
    raw = int(round(latest_start + avg_life))
    return max(lo, min(hi, raw))


def _payback(cumulative: list[float], net_flow: list[float]) -> float | None:
    """累计净现金流首次转正的年份，线性插值到小数。始终为负则返回 None。"""
    for i, c in enumerate(cumulative):
        if c >= 0:
            if i == 0:
                return 1.0
            prev = cumulative[i - 1]
            flow = net_flow[i]
            if flow <= 0:
                return float(i + 1)
            return round(i + (-prev) / flow, 2)
    return None


def _npv(net_flow: list[float], rate: float) -> float:
    """NPV = Σ net_cashflow[y] / (1+r)^y，折现时点取年末。

    net_cashflow 已经扣过 capex，**这里绝不能再减一次 capex**。
    """
    return sum(v / ((1.0 + rate) ** (i + 1)) for i, v in enumerate(net_flow))


def _roi(revenue: list[float], opex: list[float], 总投资: float) -> float | None:
    if 总投资 <= 0:
        return None
    净收益 = sum(revenue) - sum(opex)
    return round(净收益 / 总投资, 4)
