"""测算章装配：参数表、派生量、时序、投资、公式、现金流与结论。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from presales.domain.text import insert_blocks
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
    config = json.loads((conf / "项目配置.json").read_text())
    chapters = config["章节"].values()
    scope = [c["draft"] for c in chapters if c.get("测算章")]
    entries = [
        ("折现率", f"{c['折现率'] * 100:g}%", "结论.折现率"),
        ("净现值", f"{c['NPV'] / 10000:.2f} 万元", "结论.NPV"),
        ("现金支出", f"{cf['运营成本'][-1] / 10000:.2f} 万元", "现金流.运营成本"),
        ("年度净额", f"{cf['净现金流'][-1] / 10000:.2f} 万元", "现金流.净现金流"),
    ]
    if not (config.get("测算") or {}).get("完整", True):
        # 成本不齐：净现值、年度净额不能进正文，不登记成可引用的锁定数
        entries = [e for e in entries if e[0] not in ("净现值", "年度净额")]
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


# ── 按 AI 测算项规划拼测算章（项目配置里有“测算”记录的运行） ─────────────────────


def _num(value: float) -> str:
    """参数取值的写法：整数加千分位，小数最多保留四位有效位。"""
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}" if abs(value) >= 1000 else f"{value:.4g}"  # noqa: PLR2004


def _labelled(expr: str, labels: Mapping[str, str]) -> str:
    """公式里的参数 ID 换成中文标签，运算符换成 ×、÷。"""
    text = re.sub(r"[A-Za-z_][A-Za-z0-9_]*", lambda m: labels.get(m[0], m[0]), expr)
    return text.replace("*", "×").replace("/", "÷")


_REF_ID = re.compile(r"P\d+\s*")


def _basis(text: Any) -> str:
    """出处写进成品：去掉公开参考的内部编号（P3）和重复的“公开参考”字样。"""
    text = str(text)
    if text.startswith("公开参考："):
        rest = _REF_ID.sub("", text.removeprefix("公开参考："), count=1)
        text = "公开参考：" + rest.replace("（公开参考，", "（")
    return text


_ANY_REF = re.compile(r"(?<![A-Za-z0-9])P\d+\s*(?:公开参考)?")


def _plain_basis(text: Any) -> str:
    """情景依据写进成品：去掉参考编号和括号里重复的“公开参考”。"""
    return _ANY_REF.sub("", str(text)).replace("（公开参考，", "（").replace("“”", "")


def _shown(param: Mapping[str, Any]) -> tuple[str, str]:
    """取值和单位写进成品：比例（单位“1”）写成百分数。"""
    value, unit = param["取值"], str(param.get("单位") or "")
    if unit == "1" and isinstance(value, int | float) and 0 < value <= 1:
        return f"{value * 100:g}%", "—"
    return _num(value), unit


def _table(title: str, lead: str, columns: Sequence[str], rows: Sequence[Sequence[Any]],
           close: str) -> str:  # fmt: skip
    return paragraph_and_table(title, lead, columns, rows, close)


def _decisions(record: Mapping[str, Any], labels: Mapping[str, str]) -> str:
    rows = [
        (r["名称"], r["类"], "计入", _labelled(r["表达式"], labels)) for r in record["计入"]
    ] + [(r["名称"], "—", "未计入", r["原因"]) for r in record["未计入"]]
    return _table(
        "测算项取舍",
        "各收益和成本项是否可以量化，按项目资料逐项判断。各测算项的取舍及理由如下表所示。",
        ("测算项", "类别", "结论", "计算方式或未计入原因"),
        rows or [("—", "—", "—", "—")],
        "未计入的项不进入任何合计，资料补齐并经核定后再按同一模型复算。",
    )


def _summary_table(locked: Mapping[str, Any], *, complete: bool) -> str:
    rows = [(r["名称"], "收益", wan(r["金额"])) for r in locked["收益"]]
    rows += [(r["名称"], "成本", wan(r["金额"])) for r in locked["成本"]]
    if complete:
        net = sum(r["金额"] for r in locked["收益"]) - sum(r["金额"] for r in locked["成本"])
        rows.append(("年净收益", "合计", wan(net)))
    return _table(
        "稳定年收益与成本汇总",
        "稳定运营年各计入项的金额如下表所示。",
        ("项目", "类别", "金额（万元/年）"),
        rows,
        "成本中的建设投资按折旧年限年化列示，现金流里投资在发生年一次计入。",
    )


def _parameters(record: Mapping[str, Any], locked: Mapping[str, Any]) -> str:
    params = _table(
        "测算参数与取值依据",
        "测算用到的参数、取值和依据如下表所示，客户规模量均摘自本项目资料原文。",
        ("参数", "取值", "单位", "取值依据"),
        [(p["标签"], *_shown(p), _basis(p["出处"])) for p in record["参数"]]
        or [("—", "—", "—", "—")],
        "标注为假设的取值按行业常见口径取保守值，"
        + (
            "标注为公开参考的取值来自行业公开资料或同类项目，不是本项目实际数据，"
            if any(str(p["出处"]).startswith("公开参考") for p in record["参数"])
            else ""
        )
        + "尽调时逐项替换为项目实测或合同口径。",
    )
    ramp = "、".join(f"{x:.0%}" for x in record["收益爬坡"])
    timing = _table(
        "测算期与时序参数",
        "现金流测算采用的期限、折现率和收益爬坡如下表所示。",
        ("参数", "取值", "取值依据"),
        (
            ("测算期", f"{locked['现金流']['测算期']} 年", "按系统设计使用年限的常用测算期"),
            ("折现率", f"{locked['结论']['折现率'] * 100:g}%", "按项目常用基准收益率"),
            ("收益爬坡", ramp, record["爬坡依据"]),
        ),
        "爬坡比例只作用于收益，运营支出从投运当年起全额发生。",
    )
    return params + "\n\n" + timing


def _detail_layers(record: Mapping[str, Any], locked: Mapping[str, Any], labels: Mapping[str, str]
                   ) -> list[str]:  # fmt: skip
    """详版才有的四层：资源盘点、派生量计算、参数与来源、建设投资明细。"""
    scale = [p for p in record["参数"] if p["来源层"] == "L3"]
    resources = _table(
        "项目资源盘点",
        "纳入测算的客户规模量取自项目资料原文，资源及规模如下表所示。",
        ("资源", "规模", "确认依据"),
        [(p["标签"], " ".join(_shown(p)).strip(), _basis(p["出处"])) for p in scale]
        or [("—", "—", "资料未给出规模量")],
        "规模量不做折算推断，资料没有写明的量列为待补参数，不进入测算。",
    )
    income = sum(r["金额"] for r in locked["收益"])
    spend = sum(r["金额"] for r in locked["成本"])
    steps = [
        (f"计算{r['名称']}", r["代入式"].replace("*", "×").replace("/", "÷"),
         _labelled(r["表达式"], labels), f"{wan(r['金额'])} 万元/年")
        for r in record["计入"]
    ]  # fmt: skip
    steps += [
        ("汇总年收益", "各收益项", "逐项相加", f"{wan(income)} 万元/年"),
        ("汇总年成本", "各成本项", "逐项相加", f"{wan(spend)} 万元/年"),
    ]
    if record["完整"]:  # 成本不齐：不出净收益（与结论一致）
        steps.append(
            ("核定年净收益", "年收益、年成本", "年收益减年成本", f"{wan(income - spend)} 万元/年")
        )
    steps += [
        ("确认建设投资", "投资参数", "第 1 年一次支付", f"{wan(locked['结论']['总投资'])} 万元"),
        ("确认测算期", "测算期参数", "逐年展开现金流", f"{locked['现金流']['测算期']} 年"),
    ]
    derived = _table(
        "测算推导过程",
        "推导按参数代入、逐项求值、汇总三步进行，每一步的基准量和输出如下表所示。",
        ("步骤", "基准量", "折算方式", "输出"),
        steps,
        "每步只用上一步或参数表的结果，同一笔收益不在两个测算项里重复计算。",
    )
    investment = _table(
        "建设投资明细",
        "建设投资取自参数表，测算方式如下表所示。",
        ("投资项", "金额（万元）", "测算方式"),
        (("建设投资合计", wan(locked["结论"]["总投资"]), "按参数表投资额，第 1 年一次支付"),),
        "分项报价尚未取得，定标前按设备、软件和服务边界核对分项金额。",
    )
    return [
        "### 资源盘点", resources, "### 派生量计算", derived,
        "### 参数与来源", _parameters(record, locked), "### 建设投资明细", investment,
    ]  # fmt: skip


def _revenue_layers(record: Mapping[str, Any], locked: Mapping[str, Any],
                    labels: Mapping[str, str], chart: str) -> list[str]:  # fmt: skip
    """中版、详版的收益测算与收益/支出/净收益三表。"""
    formulas = _table(
        "收益项计算",
        "各收益项按下表的计算式和代入值求得稳定年金额。",
        ("收益项", "计算式", "代入", "金额（万元/年）"),
        [
            (
                r["名称"],
                _labelled(r["表达式"], labels),
                r["代入式"].replace("*", "×").replace("/", "÷"),
                wan(r["金额"]),
            )
            for r in locked["收益"]
        ],  # fmt: skip
        "代入值全部取自参数表，计算结果见表后的收益汇总。",
    )
    income = [(r["名称"], wan(r["金额"])) for r in locked["收益"]]
    costs = [(r["名称"], wan(r["金额"])) for r in locked["成本"]]
    tables = [
        _table("稳定年收益", "计入的收益项按稳定运营年列示，金额如下表所示。",
               ("收益项", "金额（万元/年）"), income, "收益不含未计入项和任何补贴。"),
        _table("稳定年成本", "计入的成本项按稳定运营年列示，金额如下表所示。",
               ("成本项", "金额（万元/年）"), costs or [("—", "—")],
               "建设投资按折旧年限年化，运营费用按年发生。"),
    ]  # fmt: skip
    if record["完整"]:
        net = sum(r["金额"] for r in locked["收益"]) - sum(r["金额"] for r in locked["成本"])
        tables.append(
            _table("稳定年净收益", "年收益扣除年成本后的净额如下表所示。",
                   ("项目", "金额（万元/年）"), (("年净收益", wan(net)),),
                   "净额取自计算结果，现金流测算另按投资发生年计入建设支出。")
        )  # fmt: skip
    heading = "### 运营成本与年净收益" if record["完整"] else "### 运营成本"
    return ["### 收益测算", formulas, heading, chart, *tables]


def _payback(years: Any) -> str:
    return f"{years:.1f} 年" if years is not None else "测算期内未回收"


_MODES = {
    "完整": "收益和必要成本均可按情景值测算",
    "投资上限": "收益可以测算，部分成本尚无依据，按回本条件反推这部分成本的上限",
    "最低收益": "成本可以测算，收益尚无依据，按回本条件反推所需的年收益",
    "条件式": "收益和成本均有项目无法测算，只列示已计入部分",
}


def _gaps(case: Mapping[str, Any]) -> str:
    return "、".join(r["名称"] for r in case.get("未计入", []))


def _scenario_layers(record: Mapping[str, Any], tier: str) -> list[str]:
    """条件式测算：缺客户数据时用情景值和已有数据算的区间与回本条件，不是正式测算结果。"""
    case = record.get("情景")
    if not case:
        return []
    mode = case.get("方式", "完整")
    full = mode == "完整"
    parts = ["### 情景测算与回本条件" if full else "### 条件式测算与回本条件"]
    if case["假设"] and tier != "简版":
        parts.append(_table(
            "情景假设",
            "客户尚未提供的数据按公开参考或工程经验设定低、中、高三档，情景假设如下表所示。",
            ("参数", "低", "中", "高", "单位", "设定依据"),
            [(a["标签"], _num(a["低"]), _num(a["中"]), _num(a["高"]), a["单位"],
              _plain_basis(a["依据"])) for a in case["假设"]],
            "情景值不是本项目实际数据，只用于判断投资在什么条件下可行，正式测算待客户数据补齐后复算。",
        ))  # fmt: skip
    gaps = _gaps(case)
    lead = f"本节测算方式：{_MODES[mode]}。"
    if gaps:
        lead += f"{gaps}暂无测算依据，未计入下表，也不按零计。"
    head = ("情景", "年收益（万元）", "年运营支出（万元）", "建设投资（万元）")
    if not full:
        head = (
            "情景",
            "已计入年收益（万元）",
            "已计入年运营支出（万元）",
            "已计入建设投资（万元）",
        )
    extra: tuple[str, ...] = {
        "完整": ("净现值（万元）", "静态回收期"),
        "投资上限": ("未计入一次性投资上限（万元）", "或未计入年支出上限（万元/年）"),
        "最低收益": ("所需稳定年收益（万元/年）",),
        "条件式": (),
    }[mode]

    def cells(r: Mapping[str, Any]) -> tuple[str, ...]:
        more = {
            "完整": (wan(r["净现值"]), _payback(r["回收期"])),
            "投资上限": (_ceiling(r.get("投资上限", 0)), _ceiling(r.get("年支出上限", 0))),
            "最低收益": (wan(r.get("所需年收益", 0)),),
            "条件式": (),
        }[mode]
        return (r["情景"], wan(r["年收益"]), wan(r["年运营支出"]), wan(r["总投资"]), *more)

    parts.append(_table(
        "情景测算结果" if full else "条件式测算结果",
        lead + "测算结果如下表所示。",
        (*head, *extra),
        [cells(r) for r in case["结果"]],
        _NOTES[mode],
    ))  # fmt: skip
    even = case.get("盈亏平衡")
    if even:
        parts.append(
            f"其他情景参数取中值时，测算期内收回投资（净现值不小于零）要求{even['标签']}"
            f"{even['方向']} {_num(even['取值'])} {even['单位']}，基准情景设定为 "
            f"{_num(even['基准'])} {even['单位']}。试点阶段应优先核实这一参数。"
        )
    return parts


def _ceiling(value: float) -> str:
    return wan(value) if value > 0 else "已计入部分不能回本"


_NOTES = {
    "完整": "各情景使用同一测算模型和同一组已确认参数，差别只在情景假设。",
    "投资上限": "上限按测算期内净现值不小于零反推，两列是同一条件的两种表达："
    "未计入成本全是一次性投资（按建设当年支付、不计期末残值）时看前一列，全是年度支出时看后一列，两类都有时按占用比例合计。",
    "最低收益": "所需年收益指达产后的稳定年收益，投产初期按同一爬坡比例计，测算期内净现值为零。",
    "条件式": "收益和成本两侧都有项目未计入，表中数字只反映已计入部分，不能据此判断项目能否回本。",
}


def _scenario_sentence(record: Mapping[str, Any]) -> str:
    case = record.get("情景")
    if not case:
        return ""
    mode = case.get("方式", "完整")
    rows = {r["情景"]: r for r in case["结果"]}
    mid = rows.get("基准") or next(iter(rows.values()))
    low = rows.get("保守")
    gaps = _gaps(case)
    tail = (
        "这一结果建立在情景假设和现有资料上，不构成收益承诺；"
        "建议以试点核实关键参数，满足回本条件后再扩大投入。"
    )
    if mode == "完整":
        worse = f"，保守情景净现值为 {wan(low['净现值'])} 万元" if low else ""
        return (f"按情景测算，基准情景净现值为 {wan(mid['净现值'])} 万元、静态回收期 "
                f"{_payback(mid['回收期'])}{worse}。" + tail)  # fmt: skip
    if mode == "投资上限" and mid["投资上限"] <= 0:
        return (
            f"{gaps}尚无依据，不给出项目整体的净现值和回收期；按{mid['情景']}口径，"
            "仅已计入部分在测算期内已不能收回投资，补齐这些成本后结论不会更好。" + tail
        )
    if mode == "投资上限":
        return (f"已计入部分的收益可以测算，但{gaps}尚无依据，因此不给出项目整体的净现值和回收期。"
                f"按{mid['情景']}口径，未计入的一次性投资不超过 {wan(mid['投资上限'])} 万元"
                f"（或年支出不超过 {wan(mid['年支出上限'])} 万元）时，测算期内可以收回投资。"
                + tail)  # fmt: skip
    if mode == "最低收益":
        return (f"成本可以测算，但{gaps}尚无依据，因此不给出项目整体的净现值和回收期。"
                f"按{mid['情景']}口径，达产后每年至少需要 {wan(mid['所需年收益'])} 万元收益，"
                "测算期内才能收回投资。" + tail)  # fmt: skip
    return (
        f"收益和成本两侧均有项目（{gaps}）尚无依据，现阶段只能列示已计入部分，"
        "不对项目能否回本下结论。" + tail
    )


def _conclusion(record: Mapping[str, Any], locked: Mapping[str, Any]) -> str:
    missing = "、".join(r["标签"] for r in record["待补"])
    if not record["完整"] and record.get("情景"):
        text = "正式测算缺少客户数据，不给出确定的净收益、净现值和回收期。" + _scenario_sentence(
            record
        )
        missing = ""  # 未计入的项在上一句里已点名
    elif not record["完整"]:
        text = (
            "必要成本缺少数据，本方案不给出净收益、净现值和投资回收期，只列示已能量化的收益和成本。"
        )
    else:
        c, cf = locked["结论"], locked["现金流"]
        pay = c["静态回收期"]
        payback = f"静态投资回收期为 {pay:.2f} 年" if pay is not None else "测算期内未收回投资"
        stable = c["年收益合计"] - cf["运营成本"][-1]
        text = (
            f"按计入项测算，稳定运营年收益为 {wan(c['年收益合计'])} 万元，运营现金支出为 "
            f"{wan(cf['运营成本'][-1])} 万元，年度净现金流为 {wan(stable)} 万元；"
            f"建设投资 {wan(c['总投资'])} 万元，{payback}，净现值为 {wan(c['NPV'])} 万元。"
        )
    if missing:
        text += f"资料尚未给出{missing}，相关项暂不计入，尽调补齐后按同一模型复算。"
    return text + "投资决策以财务签认的实测量、价格口径和分项预算为条件。"


_CAPTION = re.compile(r"^\[TABLE:[^\]]*\]\s*$")


def _drop_bare_captions(text: str) -> str:
    """测算章的表都由测算结果生成；写作稿里自己写的表题下面没有表，删掉免得成品只剩表题。"""
    lines = text.splitlines()
    keep = []
    for i, line in enumerate(lines):
        if _CAPTION.match(line.strip()):
            rest = next((x.strip() for x in lines[i + 1 :] if x.strip()), "")
            if not rest.startswith("|"):
                continue
        keep.append(line)
    return "\n".join(keep)


def compose_planned(  # noqa: PLR0913
    first: str, second: str, locked: Mapping[str, Any], record: Mapping[str, Any],
    fragments: Mapping[str, str], chart: str,
) -> str:  # fmt: skip
    """按测算记录拼测算章，披露多少看档位。

    简版给取舍、汇总和结论；中版加收益测算、三表和现金流；详版再加资源盘点、推导、
    参数来源和投资明细（满足测算章形态闸）。

    Args:
        first: 写作代理写的第一节（测算口径）。
        second: 写作代理写的第二节（风险与待确认事项），测算图 32 已插好。
        locked: 锁定载荷的默认口径。
        record: 项目配置里的“测算”记录。
        fragments: 引擎渲染片段（用到 8：逐年现金流表）。
        chart: 图 31 的引出句和图片标记（没有这张图时为空）。
    """
    labels = {p["参数ID"]: p["标签"] for p in record["参数"]} | {
        p["参数ID"]: p["标签"] for p in record["待补"]
    }
    tier, complete = record["披露"], record["完整"]
    title, prose = first.strip().split("\n", 1)
    prose, second = _drop_bare_captions(prose), _drop_bare_captions(second)
    head = [
        title,
        "测算只计入下表列明的收益和成本项，不含未列明的收益品种、补贴和税费影响，"
        "文中数字均取自同一套参数和计算结果。",
        "### 测算口径与依据",
        prose.strip(),
        _decisions(record, labels),
    ]
    if tier == "详版":
        head += _detail_layers(record, locked, labels)
    elif tier != "简版":  # 中版的收益计算表引用参数表，参数表要在
        head += ["### 测算参数", _parameters(record, locked)]
    if tier == "简版" or not locked["收益"]:
        head += ["### 收益与成本汇总", chart, _summary_table(locked, complete=complete)]
    else:
        head += _revenue_layers(record, locked, labels, chart)
    cash = ""
    if complete and tier != "简版":
        table = fragments["8"].replace("默认口径逐年现金流测算", "逐年现金流测算")
        cash = (
            "### 现金流与投资回收\n\n逐年投资、收益、运营支出和累计净现金流如下表所示。\n" + table
        )
    body2 = insert_blocks(second, cash, "") if cash else second
    if cash and cash not in body2:
        body2 = body2.strip() + "\n\n" + cash
    parts = [
        *head, body2.strip(), *_scenario_layers(record, tier),
        "### 经济效益结论", _conclusion(record, locked),
    ]  # fmt: skip
    return "\n\n".join(p for p in parts if p)
