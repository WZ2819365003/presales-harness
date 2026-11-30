"""An anonymized four-chapter comparison case, with invented commercial inputs."""
from __future__ import annotations

import json
from copy import deepcopy
import re
import statistics
from pathlib import Path

import pipeline
import runtime

ANCHOR = "某综合能源综合能源管理平台"
NAME = "示范园区综合用能协同试点售前方案"
ALIAS = "示范园区能源运行组"
BRIEF = """本交底由同类认可稿的业务主题重新编制，站点、规模、价格和预算均为虚构示意值，实际以尽调与初步设计核定为准。
园区有甲、乙两个站区。甲站有冷站、充电区和既有总表，乙站有分布式光伏、可错峰生产负荷和既有总表。设备点号、控制权、可暂停负荷范围和生产窗口须由园区值班组逐项复核。园区目前按班次复核用电，暂未形成贯穿电表、设备和调节结果的证据链。甲站优先打通只读采集；乙站先以仿真方式校验计划，条件具备后再做人工批准的调控试点。首期无自动闭环控制，控制权留给现场值班组；通信中断、点位争议或生产冲突时，平台冻结策略并进入人工复核，禁止发控制指令。
平台需保留采集点表、调节登记、计划版本、审批记录、执行记录和量测对账。进入实控前使用同口径基线回放；回落考核需区分负荷迁移、生产计划变化和不可用资源三种原因。建设过程分为点表核验、仿真对账和有人值守的试点；以点表确认、对账通过、回退演练通过分别作为阶段进入条件。交易补贴、对外售电收入和容量补偿均未确认，均不纳入本轮现金流。
测算只评估园区自用时段迁移的电费节约。试算假设为稳定年可迁移电量60万千瓦时、综合峰谷价差0.60元/千瓦时、系统总投资96万元、固定运营费用8万元/年、折旧年限10年、测算期10年、折现率8%。首年投资，收益达成率从50%到85%再到100%。数值只供方案筛选，客户财务签认后才可用于采购决策。"""
CHAPTERS = (
    ("现状与建设需求", (
        ("资源现状与证据缺口", "0015", 2, "区分甲乙资源、计量现状、权责边界与现状证据缺口；讲清优先核对什么。"),
        ("建设需求与验收口径", "0017", 3, "从业务缺口推出建设需求和可验收的记录，写清甲乙阶段目标。"),
    )),
    ("总体方案与实施安排", (
        ("平台分层与业务闭环", "0020", 6, "说明设备与采集、数据与策略、审查及执行追溯的划分理由，写清失败降级。"),
        ("实施阶段与进入条件", "0027", 10, "给出三阶段的先后原因、每阶段进入与退出条件、责任方及产物。"),
    )),
    ("成本与收益测算", (
        ("测算边界与参数口径", "0029", 11, "解释园区自用时段迁移的收益机理、证据条件和不纳入范围，参数表由引擎插入。"),
        ("现金流与投资回收", "0034", 11, "解释爬坡、投资与运营费用对回收的作用和退出边界，现金流表及数字由引擎插入。"),
    )),
    ("投资建议与实施风险", (
        ("投资决策与推进条件", "0039", 12, "给出有条件实施的决策依据、触发复核条件、下一步确认事项。"),
        ("风险归属与处置安排", "0040", 10, "把点号、控制权、基线偏差、价差波动等风险落到责任与处置动作。"),
    )),
)
MODEL = {
    "预设引用":"脱敏园区试算", "测算期":10, "折现率":0.08,
    "期次":[{"id":"试点", "投资发生年":1,"capex占比":1,
             "收益起始年":1,"收益爬坡":[.5,.85,1]}],
    "参数":[
        {"参数ID":name,"取值":val,"单位":unit,"标签":name,"来源层":"L3",
         "取值依据":"脱敏试算示意值，实际以尽调与初步设计核定为准"}
        for name,val,unit in [
            ("年迁移电量",600000,"kWh/年"),("综合价差",.6,"元/kWh"),
            ("系统建设投资",960000,"元"),("固定年运营费",80000,"元/年"),
            ("系统折旧年限",10,"年")]
    ],
    "收益品种":[{"id":"shift", "名称":"时段迁移电费节约","分层":"项目收益",
                   "expr":"年迁移电量 * 综合价差","资源基底ID":"园区用电","收益事件ID":"时段迁移"}],
    "成本项":[
        {"id":"investment","名称":"建设投资年化","分层":"年化成本",
         "expr":"系统建设投资 / 系统折旧年限","资本性":True,
         "capex总额":"系统建设投资","折旧年限参数":"系统折旧年限","归属期次":"试点"},
        {"id":"opex","名称":"固定运营费用","分层":"年化成本","expr":"固定年运营费","资本性":False},
    ],
}
HAN = re.compile(r"[\u3400-\u9fff]")


def scrub(text):
    for value, alias in {
        ANCHOR:"决策型原认可稿", "某综合能源":"匿名认可案例甲", "某省认可稿":"匿名认可案例甲",
        "某省":"区域甲", "某铝业":"匿名认可案例乙", "某市":"案例乙",
        "某港区":"区域丙", "大东":"案例丁", "联东":"设施甲", "山西":"区域丁",
        "中山二期":"历史案例戊", "临港物流园区":"案例丙", "南昌":"区域戊",
    }.items():
        text=text.replace(value,alias)
    return text


def case_profile(work, reference):
    output = pipeline.gate(work,"fetch_reference.py","--case",ANCHOR,"--unit",reference).stdout
    tag=re.search(r"字数:(\d+)\s*\|\s*段:(\d+)\s*\|\s*图:(\d+)\s*\|\s*表:(\d+)",output)
    if not tag:
        raise ValueError(f"认可稿切片 {reference} 的结构不可解析")
    counts=[int(i) for i in tag.groups()]
    rhythm=[]
    for para in re.split(r"\n\s*\n", output):
        para=para.strip()
        if not para or para.startswith(("#","=====","<!--","🔥","- ")):
            continue
        if "[IMAGE" in para:
            rhythm.append("图")
        elif "[TABLE:" in para or para.startswith("|"):
            if not rhythm or rhythm[-1] != "表":
                rhythm.append("表")
        elif len(HAN.findall(para)) >= 15:
            rhythm.append("正文段")
    return dict(zip(("汉字","段","图","表"),counts), 节奏="→".join(rhythm[:24]), 切片=reference)


def prepare(work, job=None):
    work.mkdir(parents=True,exist_ok=True,mode=0o700)
    job=job or {"name":NAME,"customer":ALIAS,"brief":BRIEF}
    pipeline.setup(work,{**job,"chapter":CHAPTERS[0][0]})
    project=work/"project"
    conf=project/"配置"
    old=json.loads((conf/"项目配置.json").read_text())
    old["章节"]={}
    old["测算章"]={"启用":True,"理由":"检验收益测算锁定与现金流回填。"}
    old["参照案例"]=[{"case_id":ANCHOR,"参照":["原文组织方式","表格列式","写作画像"],
                       "说明":"只取已认可切片的段落、图表统计及叙事顺序；客户、规模、价格等全部改为虚构。"}]
    old["参照案例说明"]="同等任务范围对照匿名认可稿，事实只取脱敏交底。"
    old["框架依据"]="面向园区能源项目决策。按现状、技术路径、投资与建议展开。"
    names="一二三四"
    outline=[]
    for i,(chapter,sections) in enumerate(CHAPTERS,1):
        key=f"{i:02}"
        old["章节"][key]={"章号":i,"中文编号":names[i-1],"标题":chapter,
                          "draft":f"{key}_{chapter}.md","out":f"{key}_{chapter}.docx",
                          "测算章":i==3}
        outline.append(f"## {names[i-1]}、{chapter}")
        for ix,(title,_,kind,scope) in enumerate(sections,1):
            declared = "1 图 1 表" if (i,ix) in [(2,1),(3,2)] else "0 图 1 表"
            outline.extend([f"### {i}.{ix} {title}",scope,f"块型：{kind}" + (" 测算块" if kind==11 else ""),
                            "分量档：常规",f"图表：{declared}",""])
    runtime.dump(conf/"项目配置.json",old)
    assets=work/"assets"
    if assets.is_symlink():
        source=assets.resolve()
        assets.unlink()
        assets.mkdir()
        for child in source.iterdir():
            if child.name!="presets":
                (assets/child.name).symlink_to(child)
        presets=assets/"presets"
        presets.mkdir()
        for child in (source/"presets").iterdir():
            if child.name!="测算预设":
                (presets/child.name).symlink_to(child)
        models=presets/"测算预设"
        models.mkdir()
        for child in (source/"presets/测算预设").iterdir():
            (models/child.name).symlink_to(child)
        runtime.dump(models/"脱敏园区试算.json",{"预设名":"脱敏园区试算","说明":"项目自有示意参数，不继承历史案例取值。"})
    model=deepcopy(MODEL)
    for row in model["参数"]:
        if row["参数ID"] in job.get("financial",{}):
            row["取值"]=job["financial"][row["参数ID"]]
    runtime.dump(conf/"测算模型.json",model)
    facts=json.loads((conf/"数据来源.json").read_text())
    facts["登记"]=[{"id":"SYN01","规范文本":"示意值","类别":"示意值",
                     "证据":{"标注句式":"以下数值为示意值，实际以尽调与初步设计核定为准"},
                     "作用域":[c["draft"] for c in old["章节"].values()],
                     "失效时间":None,"豁免理由":None}]
    runtime.dump(conf/"数据来源.json",facts)
    if "financial" not in job:
        runtime.dump(conf/"测算基准.json",{"默认":{"收益":36,"投资":96,"回收":4.26,"npv":77.697094}})
    financial={r["参数ID"]:r["取值"] for r in model["参数"]}
    e=financial["年迁移电量"]
    spread=financial["综合价差"]
    opex=financial["固定年运营费"]
    revenue=e*spread/10000
    runtime.dump(conf/"数值台账.json",{"校验项":[
        {"名称":"稳定年电费节约","表达式":"energy * spread / 10000","容差":0.001,
         "样本":[{"入":{"energy":e,"spread":spread},"值":revenue}]},
        {"名称":"稳定年净现金流","表达式":"(energy * spread - opex) / 10000","容差":0.001,
         "样本":[{"入":{"energy":e,"spread":spread,"opex":opex},"值":revenue-opex/10000}]},
    ]})
    (project/"预处理/大纲.md").write_text("\n".join(outline)+"\n")
    (conf/"大纲已确认").touch()
    (work/"logs").mkdir(exist_ok=True)
    for name,args in [
        ("harness_run.py",("run","p0")),("harness_run.py",("run","p1")),("figure_plan.py",()),
        ("harness_run.py",("run","p2")),("build_cost_model.py",("validate",)),
        ("build_cost_model.py",("compute",)),("harness_run.py",("run","p3a")),
    ]:
        result=pipeline.gate(work,name,*args)
        if name=="build_cost_model.py" and not (result.returncode==0):
            raise RuntimeError(result.stdout+result.stderr)
        (work/"logs"/(name.removesuffix(".py")+"-"+("-".join(args) or "run")+".txt")).write_text(result.stdout+result.stderr)
    return old, json.loads((conf/"锁定载荷.json").read_text())["默认"]


def cost_fragments(work):
    return {x:pipeline.gate(work,"build_cost_model.py","render",x).stdout.strip() for x in ("2","7","8")}
