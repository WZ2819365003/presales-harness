"""Reproducible local run. python3 -m benchmark.run"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
from pathlib import Path

import pipeline
import runtime
from benchmark import case, native, finance

ROOT = runtime.ROOT
RUN = ROOT / ".runtime/native-benchmark"
WORK = RUN / "workspace"
ARTIFACTS = ROOT / "artifacts/native-benchmark"
MATERIAL = WORK / "project/中间件/模型包"
REVIEW = WORK / "project/中间件/评测"
CANDIDATES = WORK / "project/中间件/已审"


def progress(message):
    print(message, flush=True)


def get_contract(kind):
    text = (runtime.ENGINE/"assets/contracts/块级要素契约.md").read_text()
    fill = text.split("## 二、",1)[1].split("## 二·五、",1)[0]
    parts = re.split(r"(?m)(?=^### 块型 \d+\b)",text)
    block = next(x for x in parts if x.startswith(f"### 块型 {kind} "))
    return case.scrub("## 二、"+fill), case.scrub(block.split("\n## 四、",1)[0])


def read_prompt(name, values):
    return case.scrub(pipeline.template(pipeline.PROMPTS/name,values))


def ask_file(op, role, key, message):
    text, proof = op.delegate(role, f"{role}-{key}", message)
    with (REVIEW/"delegation.jsonl").open("a") as log:
        log.write(json.dumps(dict(proof,key=key),ensure_ascii=False)+"\n")
    return text


def approval_answer(text):
    match=re.search(r'\{\s*"pass"\s*:\s*(true|false)\s*(?:,\s*"feedback"\s*:\s*"(?:[^"\\]|\\.)*")?\s*\}',text)
    return bool(match and match[1]=="true")


def revision_prompt(reasons):
    return ("\n\n当前是退改。按以下证据修订，保留原稿中已经成立的判断和资料边界。"
            "\n\n"+reasons)


def check_block(key, body):
    temporary=REVIEW/f"{key}.md"
    temporary.write_text(body+"\n")
    runners=[("check_granularity.py","--strict"),("check_colloquial.py",),
             ("check_report_style.py",),("check_formula_syntax.py",),("check_formula_sanity.py",)]
    errors=[]
    for name,*flags in runners:
        result=pipeline.shell(WORK,name,str(temporary),*flags)
        if result.returncode>=2:
            errors.append((result.stdout+result.stderr).replace(str(WORK)+"/","")[-1750:])
    return "\n\n".join(errors)


def make_block(op, spec, payload, figures):
    key, chapter, heading, ref, kind, scope = spec
    out_file=REVIEW/f"{key}.json"
    saved=json.loads(out_file.read_text()) if out_file.is_file() else None
    if saved and (saved["passed"] or key not in ("21","31") or
                  any(item.get("adapter_repair") for item in saved["attempts"])):
        return saved
    fill, block=get_contract(kind)
    profile=case.case_profile(WORK,ref)
    lens="认可稿同功能节的本地取材结果："+json.dumps(profile,ensure_ascii=False)
    ch_outline=chapter+"\n"+"\n".join("- "+x[0]+"："+x[3] for title, data in case.CHAPTERS if chapter==title for x in data)
    materials=case.BRIEF
    if kind==11:
        materials += "\n测算结果已由引擎锁定，本节正文只解释方法、条件或风险。"
    fragment, display = figures.get(key,("", ""))
    end_instruction=(
        f"\n\n产出要求：只返回从【## {heading}】开始的完整 Markdown。"
        "不写其他井号标题、不加 Markdown 围栏。正文自然段约四至六段，首段超过110汉字并点明标题对象。"
        "参照该节认可稿的颗粒度，常规档一般约450至650汉字，允许较重要处到750字。"
        "每张表使用 [TABLE: 表名] 标记、标准 Markdown 列和行。"
        "保留边界和适用条件，避免宣称客户已经批准或设备已完成现场验证。"
        "资料中示意参数以外的数字不得新编，且技术章节不重复测算金额。"
    )
    if kind==11:
        end_instruction += (" 只写质性正文，不写任何金额、比率、回收期数值、公式或表格；"
                            "测算数值、表格和图由脚本在正文段落间就地回填。"
                            "首段不要使用指代不明的“本节介绍”，用业务判断直接开篇。")
    else:
        end_instruction += " 正文至少含一张承担真实内容的表。表前给出贴邻的引出句，表后说明关键判断。图由本地生成，不在正文插图。"
    prompt=read_prompt("写作子代理.md",[
        f"## {heading}\n{scope}","##",ch_outline,"常规","参考实际节颗粒度","常规档",
        materials,lens,"取材仅保留抽象节奏，不传原文、主体或真实参数。",f"块型 {kind}",block,fill,"常规",
    ])+end_instruction
    if saved:
        candidate=saved["body"]
        if key=="21":
            candidate=insert_local(candidate.replace(display+"\n\n",""),"",display)
        else:
            candidate=candidate.replace("万千瓦时","万 kWh").replace("元/千瓦时","元/kWh")
        mechanical=check_block(key,candidate)
        audit={"adapter_repair":True,"mechanical":mechanical}
        saved["attempts"].append(audit)
        if not mechanical:
            saved["body"]=candidate
            saved["passed"]=review_block(op,key+"-replay",candidate,block,fill,lens,ch_outline,audit)
        runtime.dump(out_file,saved)
        progress(f"{key} 修复装配适配后复核：{'双审通过' if saved['passed'] else '留有审查意见'}")
        return saved
    retry=""
    record={"key":key,"chapter":chapter,"heading":heading,"profile":profile,"attempts":[]}
    body=""
    for attempt in range(1,4):
        dest=MATERIAL/f"{key}-writer-{attempt}.md"
        dest.write_text(prompt+retry)
        rel=dest.relative_to(WORK)
        raw=ask_file(op,"writer",f"{key}-{attempt}",f"只读取 {rel}，遵循其中交付格式，直接返回成稿。")
        raw=re.sub(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$","",raw.strip(),flags=re.I)
        marker=f"## {heading}"
        match=re.search(r"(?m)^"+re.escape(marker)+r"\s*$",raw)
        if match:
            raw=raw[match.start():]
        raw=re.split(r"(?im)^\s*(?:自检结论|\*\*自检结论)",raw,1)[0].strip()
        if not raw or raw.splitlines()[0]!=marker or re.search(r"(?m)^#{1,6} ", "\n".join(raw.splitlines()[1:])):
            retry=revision_prompt(f"标题必须精确采用「{marker}」，正文不加下级标题或前置说明。\n上一稿：\n{raw}")
            record["attempts"].append({"attempt":attempt,"mechanical":"标题结构需要调整"})
            continue
        body=insert_local(raw,fragment,display)
        mechanical=check_block(key,body)
        run={"attempt":attempt,"mechanical":mechanical}
        record["attempts"].append(run)
        if mechanical:
            progress(f"{key} 第{attempt}稿机械退改")
            retry=revision_prompt(mechanical+"\n上一稿：\n"+raw)
            continue
        if review_block(op,f"{key}-{attempt}",body,block,fill,lens,ch_outline,run):
            record["passed"]=True
            break
        stage="对标审" if "benchmark" in run else "要素审"
        progress(f"{key} 第{attempt}稿{stage}退改")
        retry=revision_prompt((run.get("benchmark") or run["element"])+"\n上一稿：\n"+raw)
    record.setdefault("passed",False)
    if not body:
        raise RuntimeError(f"{key} 没有可装配稿。")
    record["body"]=body
    runtime.dump(out_file,record)
    progress(f"{key} 结束：{'双审通过' if record['passed'] else '留有审查意见'}")
    return record


def review_block(op,key,body,block,fill,lens,ch_outline,record):
    element_prompt=read_prompt("要素审子代理.md",[block+"\n"+fill,body])
    extra=("\n本轮首期试点仅使用匿名交底。案例结构参照不可作为事实。"
           "基于该节职责审查，未获确认的现场数据写明进入条件即可。"
           "\n全章大纲："+ch_outline+"\n分量档：常规。完整回复后另起一行输出 JSON "
           '{"pass":true,"feedback":""}，有明确业务缺失或事实问题才判 false。')
    element=MATERIAL/f"{key}-element.md"
    element.write_text(element_prompt+extra)
    answer=ask_file(op,"element",key,f"只读取 {element.relative_to(WORK)} 后输出完整要素审和最终 JSON。")
    record["element"]=answer
    if not approval_answer(answer):
        return False
    review=read_prompt("对标审子代理.md",[lens,"依真实取材的匿名量尺；常规档","text",answer,body])
    target=MATERIAL/f"{key}-benchmark.md"
    target.write_text(review+extra+
        "\n这里的参照仅有原认可稿的统计和图表节奏；正文差异与风格请据此谨慎描述，不推测原文。")
    result=ask_file(op,"benchmark",key,f"只读取 {target.relative_to(WORK)} 后输出完整对标审和最终 JSON。")
    record["benchmark"]=result
    return approval_answer(result)


def insert_local(body, fragment, visual):
    chunks=re.split(r"\n\s*\n", body.strip())
    if len(chunks)<3:
        return body
    if visual:
        # Keep caption and visual together and stay away from the prose that introduces a table.
        def plain(chunk):
            return not chunk.startswith(("#", "|", "[", "```"))
        places=[i for i in range(2,len(chunks)) if plain(chunks[i-1]) and plain(chunks[i])]
        where=places[0] if places else len(chunks)-1
        chunks[where:where]=[visual]
    if fragment:
        chunks[-1:-1]=[fragment]
    return "\n\n".join(chunks)


def numeric_material(payload, fragments):
    c=payload["结论"]
    cf=payload["现金流"]
    stable=cf["收益"][2]-cf["运营成本"][2]
    wan=lambda x:f"{x/10000:.2f}"
    p=payload["参数"]
    rows="\n".join(f"| {item} | {value} | 新建项目的虚构示意参数 |" for item,value in (
        ("稳定年迁移电量",f"{p['年迁移电量']['取值']/10000:.2f} 万 kWh"),
        ("综合价差",f"{p['综合价差']['取值']:.2f} 元/kWh"),
        ("建设投资",f"{wan(c['总投资'])} 万元"),
        ("固定年运营费用",f"{wan(p['固定年运营费']['取值'])} 万元"),
        ("折现率",f"{c['折现率']:.0%}"),
        ("测算期",f"{cf['测算期']} 年"),
    ))
    parameter_table=(
        "以下数值为示意值，实际以尽调与初步设计核定为准。测算参数及其口径如下表所示。\n"
        "[TABLE: 自用时段迁移试算参数]\n\n| 参数 | 采用值 | 取值口径 |\n|---|---|---|\n"
        +rows+"\n\n年迁移电量对应经复核、可错峰的电量，综合价差以迁移前后的有效电费差为准。"
    )
    output=fragments["8"].replace("默认口径逐年现金流测算","自用时段迁移逐年现金流测算")
    conclusion=(f"稳定运营年收益为 {wan(c['年收益合计'])} 万元，固定运营现金支出为 "
                f"{wan(cf['运营成本'][2])} 万元，年度净现金流为 {wan(stable)} 万元。"
                "年化折旧口径与现金流支出口径分列，初始投资已在发生年一次扣除。"
                f"试算静态投资回收期为 {c['静态回收期']:.2f} 年，净现值为 {wan(c['NPV'])} 万元。")
    cash_table=("投资、收益爬坡、运营支出和累计净现金流的关系如下表所示。\n"+output+
                "\n\n"+conclusion)
    return parameter_table,cash_table


def build_assets(payload):
    from benchmark.visuals import make
    return make(WORK,payload)


def publish(op,cfg,records,payload,param):
    pending=[r["key"] for r in records if not r["passed"]]
    if pending:
        raise RuntimeError("以下小节尚未完成双审："+", ".join(pending))
    for i,(chapter,_) in enumerate(case.CHAPTERS,1):
        key=f"{i:02}"
        draft=cfg["章节"][key]["draft"]
        parts=[finance.clean_model_output(r["body"]) for r in records if r["chapter"]==chapter]
        chapter_body=finance.compose(*parts,param,payload) if i==3 else "\n\n".join(parts)
        (CANDIDATES/draft).write_text(chapter_body+"\n")
    for name in ("逐块撰写","收益测算"):
        (WORK/"project/配置"/f".skill_ack_{name}").touch()
    runtime.dump(WORK/"approved.json",{k:{"draft":v["draft"]} for k,v in cfg["章节"].items()})
    finance.register_locked(WORK)
    # Refresh the source-stage fingerprints before the final P3 gate.
    for upstream in ("p0","p1","p2","p3a"):
        pipeline.gate(WORK,"harness_run.py","run",upstream)
    # Tool hooks run inside OpenCode at both ends of the commit invocation.
    for key,entry in cfg["章节"].items():
        file=WORK/"project/草稿"/entry["draft"]
        if file.is_file() and file.read_bytes()==(CANDIDATES/entry["draft"]).read_bytes():
            continue
        parent,events=op.turn(f"调用 harness_commit，参数 chapter 为字符串 {key}。只调用一次。不要改写章稿。")
        if not file.is_file() or file.read_bytes() != (CANDIDATES/entry["draft"]).read_bytes():
            recent=(WORK/"native-hooks.jsonl").read_text().splitlines()[-14:]
            raise RuntimeError(f"原生 Hook 未放行 {key}\n"+"\n".join(recent))
        progress(f"{key} 已经 OpenCode Hook 落盘")
    op.turn("调用 harness_closeout 工具执行原有收尾 Stop Hook。别使用其他工具。")
    for name,args in [
        ("harness_run.py",("run","p3")),("release.py",("--stage-only",)),
        ("harness_run.py",("run","p4")),("harness_run.py",("run","p5")),
    ]:
        result=pipeline.gate(WORK,name,*args)
        (WORK/"logs"/(name.removesuffix(".py")+"-"+"-".join(args)+".txt")).write_text(result.stdout+result.stderr)
    return WORK/"project/输出"/cfg["单文件输出名"]


def main():
    import shutil
    os.umask(0o077)
    for p in (RUN,ARTIFACTS):
        p.mkdir(exist_ok=True,parents=True)
    project=WORK/"project"
    if not (project/"配置/锁定载荷.json").is_file():
        cfg,payload=case.prepare(WORK)
    else:
        cfg=json.loads((project/"配置/项目配置.json").read_text())
        payload=json.loads((project/"配置/锁定载荷.json").read_text())["默认"]
    for p in (MATERIAL,REVIEW,CANDIDATES):
        p.mkdir(exist_ok=True,parents=True)
    param,cash=numeric_material(payload,case.cost_fragments(WORK))
    images=build_assets(payload)
    fragments={"21":("",images["architecture"]),"31":(param,""),"32":(cash,images["cashflow"])}
    specs=[(f"{i}{j}",chapter,*data) for i,(chapter,sects) in enumerate(case.CHAPTERS,1)
           for j,data in enumerate(sects,1)]
    progress("P0–P3a 已就绪。开始八节原生子会话。")
    with native.gateway() as token, native.Native(WORK,token) as op:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            tasks=[pool.submit(make_block,op,spec,payload,fragments) for spec in specs]
            records=[task.result() for task in tasks]
        word=publish(op,cfg,records,payload,param)
    shutil.copy2(word,ARTIFACTS/word.name)
    progress(str(ARTIFACTS/word.name))


if __name__=="__main__":
    main()
