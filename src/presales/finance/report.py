"""测算章装配：参数表、派生量、时序、投资、公式、现金流与结论。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from presales.storage.files import write_json


def wan(amount: float) -> str:
    """元换算成万元，保留两位小数。"""
    return f"{amount / 10000:.2f}"


def paragraph_and_table(
    title: str, lead: str, columns: Sequence[str], rows: Sequence[Sequence[Any]], close: str
) -> str:  # noqa: PLR0913
    """一段引出句 + 带标记的 Markdown 表 + 一段收束句。"""
    head = "| " + " | ".join(columns) + " |"
    div = "|" + "---|" * len(columns)
    lines = ["| " + " | ".join(map(str, row)) + " |" for row in rows]
    return "\n".join([lead, f"[TABLE: {title}]", "", head, div, *lines, "", close])


def compose(
    body: str,
    cash: str,
    param: str,
    locked: Mapping[str, Any],
    resources: Sequence[Sequence[str]] | None = None,
) -> str:  # noqa: PLR0913
    """把写作代理的测算口径正文与引擎数值拼成完整的测算章节。"""
    c = locked["结论"]
    p = locked["参数"]
    e = p["年迁移电量"]["取值"]
    spread = p["综合价差"]["取值"]
    opex = p["固定年运营费"]["取值"]
    rev = c["年收益合计"]
    capex = c["总投资"]
    net = rev - opex
    block = body.replace(param + "\n\n", "").strip()
    title, prose = block.split("\n", 1)
    resources = resources or [
        ("甲站冷站、充电区", "只读采集后核定", "电表点号、设备台账和班次记录"),
        ("乙站可错峰生产负荷", "仿真核验后确认", "工序可暂停范围和生产窗口"),
    ]
    energy = f"{e / 10000:.2f} 万 kWh/年"
    yield_investment = paragraph_and_table(
        "纳入试算的负荷与边界",
        "折算以可错峰时段电量为单位。两站仅登记可核验资源，缺少计量和审批证据的量在实测签认前作开口项。资源盘点口径如下表所示。",
        ("资源", "规模口径", "确认依据"),
        (*resources, ("合计", energy + "，示意值", "按同一时间边界核对可迁移电量")),
        "合计口径用于本轮试算，尚不能分摊到单个设备。实测应剔除运行安排改变和临时不可用资源造成的读数变化。",
    )
    derivation = paragraph_and_table(
        "自用迁移收益派生量",
        "推导顺序沿用同一口径的迁移电量、有效价差和现金支出。示意基准量与各步输出如下表所示。",
        ("步骤", "基准量", "折算方式", "输出"),
        (
            ("确认可迁移规模", energy, "按相同量测边界汇总", "稳定年可迁移电量"),
            ("确认有效价差", f"{spread:.2f} 元/kWh", "按迁移前后可适用电费差归集", "综合价差"),
            ("计算稳定年节约", "电量、综合价差", "以可迁移电量乘综合价差", f"{wan(rev)} 万元"),
            ("分离固定支出", "运营支出", "扣除固定运营现金支出", f"{wan(opex)} 万元"),
            ("核定净额", "节约与现金支出", "总节约扣固定支出", f"{wan(net)} 万元"),
        ),
        "同一笔移峰电量仅在电费节约口径内计算。固定支出从运营起计提，建设投资单独计入采购支出。",
    )
    timing = paragraph_and_table(
        "资金与投产时间参数",
        "爬坡对应点表核验和策略逐步可用后的兑现比例，折旧用于区分年化成本与现金支出。时序参数如下表所示。",
        ("参数", "取值", "取值依据"),
        (
            ("收益达成率", "首年 50%，次年 85%，第三年起 100%", "按试点投产爬坡的示意设定"),
            ("投资发生", "首年一次支付", "按单期建设的示意口径"),
            ("系统折旧年限", f"{p['系统折旧年限']['取值']:g} 年", "用于计算建设投资年化成本"),
        ),
        "两站试点的实际进入时间由验收条件决定。试算时序用来观察投资先付与收益后续释放叠加后形成的资金压力。",
    )
    investment = paragraph_and_table(
        "首期建设投资构成",
        "系统投资以首期覆盖的数据采集、平台和现场验证为边界，尚未取得分项报价。试算金额及采用方式如下表所示。",
        ("预算项目", "试算金额（万元）", "测算方式"),
        (
            ("首期合计", wan(capex), "采用项目交底预算上限的示意总额"),
            ("设备、软件及服务分项", "待尽调", "按点表、接口和现场工作量定边界后询价"),
        ),
        "试算使用总额，使现金流能够在没有报价拆分时先比较。定标前需核对设备与服务边界、采购归属和支付节点。",
    )
    financial_tables = []
    for title7, value, meaning in [
        ("稳定年电费节约", rev, "反映稳定运营条件下自用时段迁移可节约的电费。"),
        ("稳定年运营现金支出", opex, "仅包括固定运营费用，建设支出在投资发生年度另外入账。"),
        ("稳定年净运营现金流", net, "用于年度净流入观察，实际收益变动不意味着固定运营费同步下降。"),
    ]:
        financial_tables.append(
            paragraph_and_table(
                title7,
                f"{title7}按项目自用口径单独列示，具体金额如下表所示。",
                ("指标", "数值（万元/年）"),
                ((title7, wan(value)),),
                meaning,
            )
        )
    formula = (
        "只计算由园区自用负荷跨时段迁移产生的电费节约。认可的迁移电量与同一口径的有效价差相乘，"
        "得出稳定年节约。实际运行需要先剔除因生产计划变化引起的负荷差异。年节约金额按下式计算。\n\n"
        "```formula 3-1 | 年电费节约\n"
        "S=E\\times d\nS|年电费节约（元/年）\n"
        "E|稳定年迁移电量（kWh/年）\nd|有效价差（元/kWh）\n```\n\n"
        "按示意参数代入，可得：\n\n"
        f"```formula\n{e:.0f}\\times {spread:.2f}={rev:.0f}\n```\n\n"
        "代入参数取自已锁定的试算参数表。计入收益前需以相同计量边界、相同价差口径核对。价差为零或没有可调电量时，这项收益归零，固定支出继续发生，试算期内不能回收。"
    )
    conclusion = (
        "经济效益取决于量测链路完整和用能时段能够按生产安排迁移。试点可形成调节记录和事后复核依据，"
        "便于判断现场用能与策略偏差。在尚未完成稳定运行核验时，方案不承诺财务收益，也不量化社会和环境效益。"
        "投资决策以财务签认的实测量、有效价差和分项预算为条件。"
    )
    prefix = "\n\n".join(
        [
            title,
            "测算边界与参数口径以园区自用时段迁移为评估范围。资源资格、派生量、参数与资金流向采用同一取值口径，"
            "原始量测尚未核定时仅用于示意分析。依据链把现场量测、可执行时段和财务假设依次串联，"
            "用于区分技术上可实施的调节与能够确认的财务节约，避免把未批准的交易或容量补偿计入项目收入。",
            "### 测算口径与依据",
            prose.strip(),
            "### 资源盘点",
            yield_investment,
            "### 派生量计算",
            derivation,
            "### 参数与来源",
            param,
            timing,
            "### 建设投资明细",
            investment,
            "### 收益测算",
            formula,
            "### 运营成本与年净收益",
            *financial_tables,
        ]
    )
    return prefix + "\n\n" + cash.strip() + "\n\n### 经济效益结论\n\n" + conclusion


def register_locked(work: Path) -> None:
    """把锁定载荷里的关键数值登记到数据来源，供事实安全闸核对。"""
    project = work / "project"
    conf = project / "配置"
    file = conf / "数据来源.json"
    d = json.loads(file.read_text())
    locked = json.loads((conf / "锁定载荷.json").read_text())["默认"]
    c = locked["结论"]
    cf = locked["现金流"]
    chapters = json.loads((conf / "项目配置.json").read_text())["章节"].values()
    scope = [c["draft"] for c in chapters if c.get("测算章")]
    entries = [
        ("折现率", f"{c['折现率'] * 100:g}%", "结论.折现率"),
        ("净现值", f"{c['NPV'] / 10000:.2f} 万元", "结论.NPV"),
        ("现金支出", f"{cf['运营成本'][-1] / 10000:.2f} 万元", "现金流.运营成本"),
        ("年度净额", f"{cf['净现金流'][-1] / 10000:.2f} 万元", "现金流.净现金流"),
    ]
    d["登记"] = [e for e in d["登记"] if not str(e["id"]).startswith("LOCK-")]
    for i, (_name, literal, key) in enumerate(entries, 1):
        d["登记"].append(
            {
                "id": f"LOCK-{i}",
                "规范文本": literal,
                "类别": "计算结果",
                "证据": {"载荷键": "默认." + key},
                "作用域": scope,
                "失效时间": None,
                "豁免理由": None,
            }
        )
    write_json(file, d)


def numeric_material(payload: Mapping[str, Any], fragments: Mapping[str, str]) -> tuple[str, str]:
    """参数表与现金流说明（含结论句），全部取自锁定载荷与引擎片段。"""
    c = payload["结论"]
    cf = payload["现金流"]
    stable = c["年收益合计"] - cf["运营成本"][-1]
    p = payload["参数"]
    rows = "\n".join(
        f"| {item} | {value} | {basis} |"
        for item, value, basis in (
            ("稳定年迁移电量", f"{p['年迁移电量']['取值'] / 10000:.2f} 万 kWh",
             "稳定运营年产生收益的电量"),
            ("综合价差", f"{p['综合价差']['取值']:.2f} 元/kWh", "单位收益电量对应的电费差"),
            ("建设投资", f"{wan(c['总投资'])} 万元", "设备、软件、施工及调试的一次性投入"),
            ("固定年运营费用", f"{wan(p['固定年运营费']['取值'])} 万元",
             "平台维护、运维及人工等年度固定支出"),
            ("折现率", f"{c['折现率'] * 100:g}%", "净现值计算采用的年折现率"),
            ("测算期", f"{cf['测算期']} 年", "现金流测算年限"),
        )
    )  # fmt: skip
    parameter_table = (
        "以下数值为示意值，实际以尽调与初步设计核定为准。测算参数及其口径如下表所示。\n"
        "[TABLE: 自用时段迁移试算参数]\n\n| 参数 | 采用值 | 取值口径 |\n|---|---|---|\n"
        + rows
        + "\n\n年迁移电量指具备错峰条件的用电量，综合价差以迁移前后的有效电费差为准。"
    )
    output = fragments["8"].replace("默认口径逐年现金流测算", "自用时段迁移逐年现金流测算")
    pay = c["静态回收期"]
    payback = f"静态投资回收期为 {pay:.2f} 年" if pay is not None else "测算期内未收回投资"
    conclusion = (
        f"稳定运营年收益为 {wan(c['年收益合计'])} 万元，固定运营现金支出为 "
        f"{wan(cf['运营成本'][-1])} 万元，年度净现金流为 {wan(stable)} 万元。"
        "年化折旧口径与现金流支出口径分列，初始投资已在发生年一次扣除。"
        f"{payback}，净现值为 {wan(c['NPV'])} 万元。"
    )
    cash_table = (
        "投资、收益爬坡、运营支出和累计净现金流的关系如下表所示。\n" + output + "\n\n" + conclusion
    )
    return parameter_table, cash_table
