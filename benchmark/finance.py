"""Assemble the Harness's required financial layers from the locked pilot data."""
from __future__ import annotations

import re

import runtime


def paragraph_and_table(title, lead, columns, rows, close):
    head="| "+" | ".join(columns)+" |"
    div="|"+"---|"*len(columns)
    lines=["| "+" | ".join(map(str,row))+" |" for row in rows]
    return "\n".join([lead,f"[TABLE: {title}]","",head,div,*lines,"",close])


def compose(body, cash, param, locked, resources=None):
    c=locked["结论"]
    p=locked["参数"]
    flow=locked["现金流"]
    wan=lambda x:f"{x/10000:.2f}"
    e=p["年迁移电量"]["取值"]
    spread=p["综合价差"]["取值"]
    opex=p["固定年运营费"]["取值"]
    rev=c["年收益合计"]
    capex=c["总投资"]
    net=flow["净现金流"][2]
    block=body.replace(param+"\n\n","").strip()
    title, prose=block.split("\n",1)
    resources=resources or [("甲站冷站、充电区","只读采集后核定","电表点号、设备台账和班次记录"),
                            ("乙站可错峰生产负荷","仿真核验后确认","工序可暂停范围和生产窗口")]
    energy=f"{e/10000:.2f} 万 kWh/年"
    yield_investment=paragraph_and_table("纳入试算的负荷与边界",
        "折算以可错峰时段电量为单位。两站仅登记可核验资源，缺少计量和审批证据的量在实测签认前作开口项。资源盘点口径如下表所示。",
        ("资源","规模口径","确认依据"),
        (*resources,("合计",energy+"，示意值","按同一时间边界核对可迁移电量")),
        "合计口径用于本轮试算，尚不能分摊到单个设备。实测应剔除运行安排改变和临时不可用资源造成的读数变化。")
    derivation=paragraph_and_table("自用迁移收益派生量",
        "推导顺序沿用同一口径的迁移电量、有效价差和现金支出。示意基准量与各步输出如下表所示。",
        ("步骤","基准量","折算方式","输出"),
        (("确认可迁移规模",energy,"按相同量测边界汇总","稳定年可迁移电量"),
         ("确认有效价差",f"{spread:.2f} 元/kWh","按迁移前后可适用电费差归集","综合价差"),
         ("计算稳定年节约","电量、综合价差","以可迁移电量乘综合价差",f"{wan(rev)} 万元"),
         ("分离固定支出","运营支出","扣除固定运营现金支出",f"{wan(opex)} 万元"),
         ("核定净额","节约与现金支出","总节约扣固定支出",f"{wan(net)} 万元")),
        "同一笔移峰电量仅在电费节约口径内计算。固定支出从运营起计提，建设投资单独计入采购支出。")
    timing=paragraph_and_table("资金与投产时间参数",
        "爬坡对应点表核验和策略逐步可用后的兑现比例，折旧用于区分年化成本与现金支出。时序参数如下表所示。",
        ("参数","取值","取值依据"),
        (("收益达成率","首年 50%，次年 85%，第三年起 100%","按试点投产爬坡的示意设定"),
         ("投资发生","首年一次支付","按单期建设的示意口径"),
         ("系统折旧年限","10 年","按本轮固定测算期末无残值设定")),
        "两站试点的实际进入时间由验收条件决定。试算时序用来观察投资先付与收益后续释放叠加后形成的资金压力。")
    investment=paragraph_and_table("首期建设投资构成",
        "系统投资以首期覆盖的数据采集、平台和现场验证为边界，尚未取得分项报价。试算金额及采用方式如下表所示。",
        ("预算项目","试算金额（万元）","测算方式"),
        (("首期合计",wan(capex),"采用项目交底预算上限的示意总额"),
         ("设备、软件及服务分项","待尽调","按点表、接口和现场工作量定边界后询价")),
        "试算使用总额，使现金流能够在没有报价拆分时先比较。定标前需核对设备与服务边界、采购归属和支付节点。")
    financial_tables=[]
    for title7,value,meaning in [
        ("稳定年电费节约",rev,"反映稳定运营条件下自用时段迁移可节约的电费。"),
        ("稳定年运营现金支出",opex,"仅包括固定运营费用，建设支出在投资发生年度另外入账。"),
        ("稳定年净运营现金流",net,"用于年度净流入观察，实际收益变动不意味着固定运营费同步下降。"),
    ]:
        financial_tables.append(paragraph_and_table(title7,
            f"{title7}按项目自用口径单独列示，具体金额如下表所示。",
            ("指标","数值（万元/年）"),
            ((title7,wan(value)),),meaning))
    formula=(
        "只计算由园区自用负荷跨时段迁移产生的电费节约。认可的迁移电量与同一口径的有效价差相乘，"
        "得出稳定年节约。实际运行需要先剔除因生产计划变化引起的负荷差异。年节约金额按下式计算。\n\n"
        "```formula 3-1 | 年电费节约\n"
        "S=E\\times d\nS|年电费节约（元/年）\nE|稳定年迁移电量（kWh/年）\nd|有效价差（元/kWh）\n```\n\n"
        "按示意参数代入，可得：\n\n"
        f"```formula\n{e:.0f}\\times {spread:.2f}={rev:.0f}\n```\n\n"
        "代入参数取自已锁定的试算参数表。计入收益前需以相同计量边界、相同价差口径核对。价差为零或没有可调电量时，这项收益归零，固定支出继续发生，试算期内不能回收。")
    conclusion=(
        "经济效益取决于量测链路完整和用能时段能够按生产安排迁移。试点可形成调节记录和事后复核依据，"
        "便于判断现场用能与策略偏差。在尚未完成稳定运行核验时，方案不承诺财务收益，也不量化社会和环境效益。"
        "投资决策以财务签认的实测量、有效价差和分项预算为条件。")
    prefix="\n\n".join([
        title,"测算边界与参数口径以园区自用时段迁移为评估范围。资源资格、派生量、参数与资金流向采用同一取值口径，"
        "原始量测尚未核定时仅用于示意分析。依据链把现场量测、可执行时段和财务假设依次串联，"
        "用于区分技术上可实施的调节与能够确认的财务节约，避免把未批准的交易或容量补偿计入项目收入。",
        "### 测算口径与依据",prose.strip(),
        "### 资源盘点",yield_investment,
        "### 派生量计算",derivation,
        "### 参数与来源",param,timing,
        "### 建设投资明细",investment,
        "### 收益测算",formula,
        "### 运营成本与年净收益",*financial_tables,
    ])
    return prefix+"\n\n"+cash.strip()+"\n\n### 经济效益结论\n\n"+conclusion


def register_locked(work):
    project=work/"project"
    conf=project/"配置"
    file=conf/"数据来源.json"
    import json
    d=json.loads(file.read_text())
    locked=json.loads((conf/"锁定载荷.json").read_text())["默认"]
    c=locked["结论"]
    cf=locked["现金流"]
    scope=["03_成本与收益测算.md"]
    entries=[
        ("折现率", f"{c['折现率']:.0%}", "结论.折现率"),
        ("净现值", f"{c['NPV']/10000:.2f} 万元", "结论.NPV"),
        ("现金支出", f"{cf['运营成本'][2]/10000:.2f} 万元", "现金流.运营成本"),
        ("年度净额", f"{cf['净现金流'][2]/10000:.2f} 万元", "现金流.净现金流"),
    ]
    d["登记"]=[e for e in d["登记"] if not str(e["id"]).startswith("LOCK-")]
    for i,(name,literal,key) in enumerate(entries,1):
        d["登记"].append({"id":f"LOCK-{i}", "规范文本":literal, "类别":"计算结果",
             "证据":{"载荷键":"默认."+key},"作用域":scope,"失效时间":None,"豁免理由":None})
    runtime.dump(file,d)


def clean_model_output(text):
    """Remove model return envelopes and make two attested style corrections."""
    text=re.split(r"(?m)^\s*(?:\*\*)?(?:状态|自检结论|已完成检查)(?:\*\*)?\s*[：:]",text,1)[0].strip()
    text=re.sub(r"\*\*([^\n*]+)\*\*",r"\1",text)
    text=re.sub(r"^资源现状盘点要回答的，是园区甲、乙两个站区各自有哪些可调资源、计量到了什么颗粒度、控制权归谁，以及现状证据链断在何处",
        "资源现状盘点用于明确甲、乙站区的可调资源、计量颗粒度、控制权归属和证据缺口",text,flags=re.M)
    text=re.sub(r"^现金流与投资回收回答的是园区在点表核验、仿真对账、有人值守试点三步推进过程中，投入何时被自用时段迁移带来的电费节约所覆盖。",
        "现金流与投资回收取决于园区自用时段迁移的电费节约能否覆盖前期投入和运营支出。",text,flags=re.M)
    return text.replace("先看爬坡期","首先分析爬坡期")
