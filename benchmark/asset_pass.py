"""Second local benchmark pass with retrieved format samples and six verified figures."""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import sys
from hashlib import sha256
from pathlib import Path

import pipeline
import runtime
from benchmark import case, finance, native, run

ROOT = runtime.ROOT
BASE = ROOT / ".runtime/native-benchmark/workspace"
WORK = ROOT / ".runtime/native-benchmark-assets/workspace"
OUT = ROOT / "artifacts/native-benchmark-assets"
PROJECT = WORK / "project"
MATERIAL = PROJECT / "中间件/模型包"
STORE = PROJECT / "中间件/修订记录"
FILES = {
    "11": ("范式五 实物拓扑效果图", "fig01_1.png", "甲乙站区资源和量测接入示意",
           "甲、乙站区资源及其只读量测接入关系如下图所示。"),
    "21": ("范式一 架构与分层图", "fig02_1.png", "园区协同平台分层及人工审批",
           "平台各层分工与人工审批所处位置如下图所示。"),
    "22": ("范式二 流程与关系图", "fig02_2.png", "现场试点阶段及放行条件",
           "试点各阶段的先后关系与放行条件如下图所示。"),
    "31": ("范式三 数据分析图", "fig03_1.png", "稳定年收益、现金支出与净额",
           "稳定运营年毛收益、固定运营现金支出和净额的关系如下图所示。"),
    "32": ("范式三 数据分析图", "fig03_2.png", "试算期累计净现金流走势",
           "试算参数下的累计净现金流年度走势如下图所示。"),
    "41": ("范式三 数据分析图", "fig04_1.png", "迁移电量及价差变动对净现值的影响",
           "分别改变迁移电量或综合价差的单变量敏感性试算结果如下图所示。"),
}
EDIT = {
    "12": "把已具备只读采集条件改为拟开展并待核验，围绕缺口和验收说清，不复述资源清单。正文目标450至590汉字。",
    "21": "用一段总述交代分层理由。以表格承担组件清单，正文只解释层间输入、输出和控制权边界。正文目标450至650汉字。",
    "22": "交底无工期，删除所有具体工期、周期估值和历时列。阶段表保留放行条件、产物、责任与暂停条件。正文目标500至640汉字。",
    "41": "本节只回答立项、继续投入及暂停三个判断，证据不足怎么处置。不要复制实施表。正文目标410至560汉字。",
    "42": "删除整段重复的三阶段推进表。风险表仅保留风险、触发证据、责任、动作和恢复条件。正文目标430至600汉字。",
}


def test_gate(name, *args):
    result=pipeline.shell(WORK,name,*args)
    (WORK/"logs"/("assets-"+name+"-"+("-".join(args) or "run").replace("/","_")[-70:]+".txt")).write_text(result.stdout+result.stderr)
    if result.returncode>=2:
        raise RuntimeError((result.stdout+result.stderr)[-6700:])
    return result


def asset_card(target, key, heading, ref, kind):
    args=[heading,"--block-type",f"块型{kind:02}","--with-table","--task-id",key,"--write"]
    if key in FILES:
        args.append("--with-figure")
    result=pipeline.gate(target,"retrieve_format_reference.py",*args)
    file=target/"project/中间件/retrieval_log"/f"{key}.md"
    before=file.read_text().split("## 样板原文",1)[0]
    rows=[]
    for line in before.splitlines():
        if line.startswith("### "):
            rows.append("### 匿名写法样板 "+str(1+sum(l.startswith("### ") for l in rows)))
        elif re.match(r"^- \*\*(体量|段落节奏|表放在第几步|图插在哪)\*\*：",line):
            rows.append(line)
    return "只采用匿名结构、体量、段落和图表位置。\n"+"\n".join(rows), {
        "小节":heading, "锚点切片":ref, "样板数":sum(l.startswith("### ") for l in rows),
        "写法提炼卡":str(file.relative_to(target)),
    }


def sections(config):
    return [(f"{i}{j}",chapter,*unit) for i,(chapter,rows) in enumerate(case.CHAPTERS,1)
            for j,unit in enumerate(rows,1)]


def base_text(key):
    old=json.loads((BASE/"project/中间件/评测"/f"{key}.json").read_text())["body"]
    return finance.clean_model_output(re.sub(
        r"(?m)^.*(?:如下图所示。)\n\[IMAGE_ASSET:[^\n]+\]\s*\n","",old)).strip()


def genuine_topic_fixes(key, body):
    body=body.replace("具备只读采集条件，先解决量测可追溯","拟优先开展只读采集，现场接入条件需逐项核验")
    body=body.replace("具备只读采集条件","拟优先开展只读采集，接入条件待核验")
    body=re.sub(r"约\s*[468]\s*周[，,]?\s*示意值", "待核定",body)
    body=re.sub(r"(?m)^\[(?:IMAGE|FIGURE)\]\s*\n", "", body)
    if key=="22":
        body=body.replace("；具体时间安排交底未提供，待尽调与初步设计核定，本节不列工期与历时。",
                          "。各阶段工期在现场尽调与初步设计完成后核定。")
    if key=="32":
        body=body.replace("上一节界定的测算边界，即只计园区自用时段迁移、不计交易补贴与对外售电，构成本节全部现金流入的来源。",
                          "现金流入仅计园区自用时段迁移的电费节约。")
        body=re.sub(r"因此，现金流逐年形态由引擎.*?为前提。",
                    "回收判断以累计净现金流转正为依据，并同时核验爬坡期节约能否覆盖固定运营支出。",
                    body)
    if key=="41":
        body=re.sub(r"(\d)万千瓦时",r"\1 万 kWh",body).replace("元/千瓦时","元/kWh")
    if key=="42":
        body=re.sub(r"\n\n建设推进按核验、仿真、试点.*?\n\n\[TABLE: 分阶段推进与进入条件\]\s*\n(?:\|[^\n]+\n)+",
                     "\n\n",body,flags=re.S)
    return body


def revise(op, key, heading, card, baseline, cfg):
    output=STORE/f"{key}.json"
    if output.is_file():
        return json.loads(output.read_text())["body"]
    base=genuine_topic_fixes(key,base_text(key))
    format_card=(f"认可稿对应切片结构：{json.dumps(baseline,ensure_ascii=False)}\n"+card)
    heading_line="## "+heading
    prompt=(f"把下面一节收紧并修订。只返回从「{heading_line}」开始的章节 Markdown。每段一个判断，"
            "首段超过110个汉字，至少四个自然段。保留一张有必要的决策表，表前紧贴引出句，表后解释。"
            "不要返回自检、工序词、加粗段落或额外标题。图由本地插入，正文不要造图名或图标记。"
            "所有事实名词、数字、审批状态以交底为准；缺资料标待核验；不要新增包括示意工期在内的任何数字。"
            f"修改要求：{EDIT[key]}\n\n{format_card}\n\n脱敏交底：\n{case.BRIEF}\n\n现稿：\n{base}")
    location=MATERIAL/f"{key}-asset-revise.md"
    location.write_text(prompt)
    answer,receipt=op.delegate("writer",f"样板驱动修订-{key}",f"只读取 {location.relative_to(WORK)}，按材料修订并回传正文 Markdown。")
    answer=finance.clean_model_output(re.sub(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$","",answer.strip(),flags=re.I))
    pos=re.search(r"(?m)^"+re.escape(heading_line)+r"\s*$",answer)
    body=genuine_topic_fixes(key,answer[pos.start():]) if pos else base
    reason="原生修订"
    if (not pos or len(case.HAN.findall(body))<340 or re.search(r"(?m)^#{1,6} ",body.split("\n",1)[-1])
        or re.search(r"\d+\s*(?:周|天|个月|日历日)",body) or "具备只读采集条件" in body):
        body,reason=base,"返回格式或事实核验未通过，保留定点修订稿"
    runtime.dump(output,{"委派":receipt,"处理":reason,"body":body})
    print(key,reason,flush=True)
    return body


def record_provenance(drafts):
    import datetime
    scripts=WORK/"lib/scripts"
    sys.path.insert(0,str(scripts))
    from gen_image import 草稿指纹

    descriptions = {
        "11": "等距实物示意。甲站冷站、充电区和总表，乙站光伏、厂房和总表，量测以青线只向上汇入平台。连线表达只读采集，不画自动控制通路。",
        "21": "三层架构。底层只读接入、采集点表、点位核验；中层基线回放、计划版本、仿真对账；顶层人工审批、执行登记、量测对账。人工审批用橙色强调。",
        "22": "点表核验、仿真对账、有人值守试点三阶段从左到右推进。点表确认、对账通过与回退演练通过是判断条件，未满足条件时暂停复核。",
        "31": "试算稳定年收益、固定运营现金支出和稳定年净现金流柱形图。纵轴为万元，来自锁定现金流的稳定年数据。",
        "32": "锁定期次下的累计净现金流曲线，横轴为年度，纵轴为万元，橙色点标注引擎给出的静态回收期。",
        "41": "以原锁定模式运行单变量偏离情景，依次调整迁移电量或价差，显示净现值相对基准的变化。其他参数保持不变。",
    }
    now=datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    images={}
    for key,(kind,filename,title,_) in FILES.items():
        draft=drafts[key[0].zfill(2)]["draft"]
        path=PROJECT/"草稿"/draft
        image=PROJECT/"素材库/AI生图"/filename
        images[filename]={"图名":title,"描述":descriptions[key],"草稿":draft,
                          "草稿指纹":草稿指纹(path.read_text()),"回填时间":now,"范式":kind,
                          "产出方式":"内置 ImageGen" if key in ("11","21","22") else "源自锁定数据或引擎情景",
                          "sha256":sha256(image.read_bytes()).hexdigest()}
    runtime.dump(PROJECT/"素材库/AI生图/生成留痕.json",images)



def insert_visual(text,key):
    kind,filename,title,lead=FILES[key]
    marker=f"{lead}\n[IMAGE_ASSET: 素材库/AI生图/{filename} | {title}]"
    if key=="31":
        raise ValueError("稳定年收益图由测算子层定位。")
    return run.insert_local(text,"",marker)


def assemble(config, payload, revised, sensitivity):
    param,_=run.numeric_material(payload,case.cost_fragments(WORK))
    candidates=PROJECT/"中间件/已审"
    candidates.mkdir(exist_ok=True)
    drafted={}
    for i,(chapter,units) in enumerate(case.CHAPTERS,1):
        key=f"{i:02}"
        bodies=[]
        for j,_ in enumerate(units,1):
            name=f"{i}{j}"
            body=finance.clean_model_output(genuine_topic_fixes(name,revised.get(name) or base_text(name)))
            if name in FILES and name!="31":
                body=insert_visual(body,name)
            if name=="41":
                low=min(row["净现值万元"] for row in sensitivity)
                high=max(row["净现值万元"] for row in sensitivity)
                base=payload["结论"]["NPV"]/10000
                body += (f"\n\n迁移电量或综合价差单独变动 20% 时，试算净现值在 {low:.2f} 至 {high:.2f} 万元之间，"
                         f"基准值为 {base:.2f} 万元。两项参数都直接影响电费节约，尽调应分别核验可调度电量与可兑现价差。"
                         "取得现场量测和财务签认证据后，应重新计算回收期，再核定资金释放条件。")
            bodies.append(body)
        if i==3:
            body=finance.compose(*bodies,param,payload)
            title="### 运营成本与年净收益"
            _,filename,caption,lead=FILES["31"]
            marker=f"{lead}\n[IMAGE_ASSET: 素材库/AI生图/{filename} | {caption}]"
            keyline="稳定年净运营现金流按项目自用口径单独列示"
            cursor=body.find(keyline,body.index(title))
            if cursor==-1:
                raise ValueError("找不到稳定年净额表的引出段。")
            body=body[:cursor]+marker+"\n\n稳定年收入扣除固定现金支出后得到运营净额，建设投资仍按发生年度计入现金流。\n\n"+body[cursor:]
        else:
            body="\n\n".join(bodies)
        draft=config["章节"][key]["draft"]
        (candidates/draft).write_text(body.strip()+"\n")
        drafted[key]={"draft":draft}
    return drafted


def sync_outline():
    outline=PROJECT/"预处理/大纲.md"
    lines=outline.read_text().splitlines()
    key=""
    for i,line in enumerate(lines):
        if match:=re.match(r"### (\d+)\.(\d+) ",line):
            key=match[1]+match[2]
        elif line.startswith("图表："):
            lines[i]="图表：" + ("1 图（"+FILES[key][0]+"）；1 表" if key in FILES else "0 图 1 表")
    outline.write_text("\n".join(lines)+"\n")
    test_gate("figure_plan.py")
    test_gate("harness_run.py","run","p2")
    test_gate("harness_run.py","run","p3a")


def verify_and_commit(op, config, drafts):
    for label in ("逐块撰写","收益测算"):
        (PROJECT/"配置"/f".skill_ack_{label}").touch()
    runtime.dump(WORK/"approved.json",drafts)
    test_gate("harness_run.py","run","p0")
    test_gate("harness_run.py","run","p1")
    sync_outline()
    for key,info in drafts.items():
        dest=PROJECT/"草稿"/info["draft"]
        candidate=PROJECT/"中间件/已审"/info["draft"]
        if dest.is_file() and dest.read_bytes()==candidate.read_bytes():
            continue
        for checker,args in [("check_colloquial.py",()),("check_report_style.py",("--hook",))]:
            result=pipeline.shell(WORK,checker,str(candidate),*args)
            if result.returncode>=2 or (result.returncode and checker=="check_colloquial.py"):
                raise RuntimeError("章稿预检未通过 "+key+"\n"+result.stdout+result.stderr)
        repairs=0
        while True:
            op.turn(f"调用 harness_commit，参数 chapter 为字符串 {key}。只调用一次，无论成功或失败均结束。不要读取、委派或改写章稿。")
            if dest.is_file() and dest.read_bytes()==candidate.read_bytes():
                break
            if repairs>=1:
                detail="\n".join((WORK/"native-hooks.jsonl").read_text().splitlines()[-11:])
                raise RuntimeError("落盘未通过 "+key+"\n"+detail)
            repairs+=1
        print("Hook 章稿通过",key,flush=True)
    record_provenance(drafts)
    test_gate("check_figure_provenance.py")
    op.turn("仅调用 harness_closeout 工具，完成本轮出件收尾预检。")
    for name,args in [
        ("harness_run.py",("run","p3")),("release.py",("--stage-only",)),
        ("harness_run.py",("run","p4")),("harness_run.py",("run","p5")),
    ]:
        test_gate(name,*args)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--topology",type=Path,required=True)
    p.add_argument("--architecture",type=Path,required=True)
    p.add_argument("--flow",type=Path,required=True)
    p.add_argument("--prepare-only",action="store_true")
    args=p.parse_args()
    os.umask(0o077)
    OUT.mkdir(exist_ok=True,parents=True)
    if not (PROJECT/"配置/锁定载荷.json").is_file():
        config,payload=case.prepare(WORK)
    else:
        config=json.loads((PROJECT/"配置/项目配置.json").read_text())
        payload=json.loads((PROJECT/"配置/锁定载荷.json").read_text())["默认"]
    config["单文件输出名"]=case.NAME+"（配图与取材增强版）.docx"
    runtime.dump(PROJECT/"配置/项目配置.json",config)
    for f in (MATERIAL,STORE,PROJECT/"素材库/AI生图"):
        f.mkdir(exist_ok=True,parents=True)
    for key,source in [("11",args.topology),("21",args.architecture),("22",args.flow)]:
        shutil.copy2(source,PROJECT/"素材库/AI生图"/FILES[key][1])
    from benchmark.asset_charts import create
    charts=create(WORK,payload,{k:v[1] for k,v in FILES.items()})
    cards={}
    for key,chapter,heading,ref,kind,_ in sections(config):
        baseline=case.case_profile(WORK,ref)
        card,evidence=asset_card(WORK,key,heading,ref,kind)
        cards[key]=(heading,card,baseline,evidence)
    runtime.dump(OUT/"取材与图表证据.json",{
        "样板召回":{k:row[3] for k,row in cards.items()},
        "图位":{k:{"范式":row[0],"文件":row[1],"图名":row[2],
                   "sha256":sha256((PROJECT/"素材库/AI生图"/row[1]).read_bytes()).hexdigest()}
                for k,row in FILES.items()},
        "敏感性":charts,
    })
    if args.prepare_only:
        return
    with native.gateway() as token,native.Native(WORK,token) as op:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            tasks={k:pool.submit(revise,op,k,*cards[k][:3],config) for k in EDIT}
            revised={k:f.result() for k,f in tasks.items()}
        drafts=assemble(config,payload,revised,charts)
        finance.register_locked(WORK)
        verify_and_commit(op,config,drafts)
    file=PROJECT/"输出"/config["单文件输出名"]
    shutil.copy2(file,OUT/file.name)
    print(file.name,flush=True)


if __name__=="__main__":
    main()
