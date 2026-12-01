"""Build the decision report through OpenCode, the existing Harness, and Ark."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import sys

import pipeline
import runtime
from benchmark import asset_charts, asset_pass, case, finance, native, run
from materials import board, context, length, lessons

TECHNICAL = {"11","21","22"}
# 逐节最低汉字数：[叙述节, 测算节]。叙述节目标约 950–1250 字。
MIN_HAN = (750, 500)
# 每次写作调用最多写几个三级单元，避免单次输出过长。
BATCH = 3
FIELDS = {
    "年迁移电量": (1,100_000_000), "综合价差": (.001,100),
    "系统建设投资": (1,100_000_000), "固定年运营费": (0,100_000_000),
    "系统折旧年限": (1,40),
}


def validate(payload):
    if not isinstance(payload.get("financial"),dict) or set(payload["financial"])!=set(FIELDS):
        raise ValueError("请填写完整的试算参数。")
    for key,(low,high) in FIELDS.items():
        value=payload["financial"][key]
        if type(value) not in (int,float) or not low<=value<=high:
            raise ValueError(f"{key}超出试算范围。")
    if not isinstance(payload["financial"]["系统折旧年限"],int):
        raise ValueError("折旧期须为整年。")
    images=payload.get("images")
    if not isinstance(images,dict) or set(images)!=TECHNICAL:
        raise ValueError("请填写站区、架构与试点流程三个图位。")
    for row in images.values():
        if (not isinstance(row,dict) or any(not isinstance(row.get(k),str) or not 1<=len(row[k].strip())<=n
              for k,n in (("caption",64),("prompt",2600))) or re.search(r"[\[\]|\r\n]",row["caption"])):
            raise ValueError("图题与豆包提示词格式无效。")
    resources=payload.get("resources")
    if (not isinstance(resources,list) or not 1<=len(resources)<=12 or
        any(not isinstance(row,list) or len(row)!=3 or any(not isinstance(s,str) or not 1<=len(s.strip())<=120
            or re.search(r"[|\r\n]",s) for s in row) for row in resources)):
        raise ValueError("测算资源须提供名称、规模口径与确认依据。")
    return {**{key:payload[key] for key in ("financial","images","resources")},
            "length":length.validate_target(payload.get("length")),
            "figure_mode":figure_mode(payload.get("figure_mode"))}


def figure_mode(value):
    from materials.figure_tool import MODES
    if value in (None,""):
        return "cache-first"
    if value not in MODES:
        raise ValueError("配图模式须为 cache-first、cache-only 或 generate。")
    return value


def gate(work, script, *args):
    result=pipeline.shell(work,script,*args)
    file=work/"logs"/(script+"-"+"-".join(args).replace("/","_")+".txt")
    file.write_text(result.stdout+result.stderr)
    if result.returncode>=2 or result.returncode<0:
        raise RuntimeError(f"{script} {args}: "+(result.stderr+result.stdout)[-5300:])
    return result


def setup(work, job):
    cfg,locked=case.prepare(work,job)
    project=work/"project"
    (project/"素材库/AI生图").mkdir(exist_ok=True,parents=True)
    (project/"中间件/模型包").mkdir(exist_ok=True,parents=True)
    (project/"中间件/已审").mkdir(exist_ok=True,parents=True)
    runtime.dump(work/"figure-jobs.json",job["images"])
    runtime.dump(work/"figure-policy.json",{"mode":job.get("figure_mode","cache-first")})
    outline=project/"预处理/大纲.md"
    number=""
    lines=[]
    for line in outline.read_text().splitlines():
        match=re.match(r"### (\d+)\.(\d+) ",line)
        if match:
            number=match[1]+match[2]
        if line.startswith("图表："):
            line="图表：" + ("1 图 1 表" if number in asset_pass.FILES else "0 图 1 表")
        lines.append(line)
    outline.write_text("\n".join(lines)+"\n")
    finance.register_locked(work)
    for name,args in [("harness_run.py",("run","p0")),("harness_run.py",("run","p1")),("figure_plan.py",()),
                      ("harness_run.py",("run","p2")),("harness_run.py",("run","p3a"))]:
        gate(work,name,*args)
    return cfg,locked


def clean(text, heading, titles=(), partial=False):
    text=re.sub(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$","",text.strip(),flags=re.I)
    text=finance.clean_model_output(text).replace("万千瓦时","万 kWh")
    text=re.sub(r"元(?:/|每)千瓦时","元/kWh",text).replace("千瓦时","kWh")
    text=re.sub(r"(?m)^\[(?:IMAGE|IMAGE_ASSET)(?::[^\n]*)?\]\s*\n","",text)
    # 写作代理的插图标记：格式完整的保留，残缺的删去。
    text=re.sub(r"(?m)^\s*\[(?:FIGURE|图)\s*[:：]\s*([^|｜\]\n]+?)\s*[|｜]\s*([^\]\n]+?)\s*\]\s*$",
                lambda m:f"[FIGURE: {m.group(1).strip()} | {m.group(2).strip()}]",text)
    text=re.sub(r"(?m)^\s*\[(?:FIGURE|图)\b(?![^\n]*\|)[^\n]*\n?","",text)
    # 三级标题去掉模型自加的编号（编号由 Word 生成器统一给）。
    text=re.sub(r"(?m)^(###)\s+(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+、)\s*",r"\1 ",text)
    headline="## "+heading
    if partial:
        first=re.search(r"(?m)^### ",text)
        text=text[first.start():] if first else text
    else:
        match=re.search(r"(?m)^"+re.escape(headline)+r"[ \t]*$",text)
        if match:
            text=text[match.start():]
        elif not re.search(r"(?m)^## ",text):
            # 模型偶尔漏掉标题行，正文本身合格；补回标题，免得整稿重写。
            text=headline+"\n\n"+text.strip()
    found=re.findall(r"(?m)^### (.+?)[ \t]*$",text)
    if titles and found and not partial and len(found)==len(titles):
        # 单元数与规划一致时，标题以规划为准（代码规整，不退改）。
        it=iter(titles)
        text=re.sub(r"(?m)^### .+?[ \t]*$",lambda _:"### "+next(it),text)
    # 「因此本节的验收口径」一类限定词式自指，删去限定词后语义不变。
    return SELFREF_DETERMINER.sub("",text)


SELFREF_DETERMINER=re.compile(r"(?:(?<=[此故以而则，、；：。])|^)本(?:小节|节|章)的?(?=[一-鿿])",re.M)


def banned_phrases(work):
    """口语词表中的阻断级词条，写作前告知模型，减少事后退改。"""
    path=work/"assets/contracts/口语词表.json"
    if not path.is_file():
        return ""
    table=json.loads(path.read_text())
    words=[row["词"] for rows in table.values() if isinstance(rows,list)
           for row in rows if isinstance(row,dict) and row.get("级别")=="阻断" and row.get("词")]
    return "、".join(dict.fromkeys(words))


def blocks(body):
    """[(name, text)]：name 为 'lead'（## 标题与引子段）或三级单元标题。"""
    parts=re.split(r"(?m)^(?=### )",body.strip())
    out=[("lead",parts[0].strip())]
    for part in parts[1:]:
        title=part.split("\n",1)[0][4:].strip()
        out.append((title,part.strip()))
    return out


def join(parts):
    return "\n\n".join(text for _,text in parts if text)+"\n"


def prose_han(body):
    return len(case.HAN.findall("".join(l for l in body.splitlines() if not l.startswith("|"))))


ADVICE_RATIO=.75


def length_advice(body, target, units):
    """篇幅建议：低于目标 75% 时给出一次按差额扩写的意见，不阻断。"""
    if not target:
        return None
    han=prose_han(body)
    if han>=target*ADVICE_RATIO:
        return None
    per=(target-length.LEAD)//max(1,len(units)) if units else target
    return (f"篇幅建议：约 {han} 字，目标约 {target} 字，差约 {target-han} 字；"
            f"每单元约 {per} 字。把下列单元扩写到这个体量，补对象、判据、责任方、产物或异常处置，不灌水。")


FIGURE_MARK=re.compile(r"(?m)^\[FIGURE: ([^|\]]+) \| ([^\]]+)\]$")


def section_checks(work, key, body, heading, kind, titles=(), target=None, figures=0):
    problems=[]
    have=len(FIGURE_MARK.findall(body))
    if have<figures:
        problems.append(f"需要插图：本小节至少插入 {figures} 张示意图，现有 {have} 张。"
                        "在适合图示的单元里先写一句引出句（……如下图所示。），下一行单独写 [FIGURE: 图题 | 画面描述]。")
    rest=body.split("\n",1)[-1]
    found=re.findall(r"(?m)^(#{1,6}) (.+?)[ \t]*$",rest)
    if not body.startswith("## "+heading+"\n") or found!=[("###",t) for t in titles]:
        want="、".join("### "+t for t in titles) or "无"
        problems.append(f"开篇必须是给定二级标题；三级标题须依次为：{want}；不得有其他标题。")
    # 按目标字数的篇幅只作建议（见 length_advice）；这里只拦没有篇幅目标的小节的绝对下限。
    # 单元级的真实下限由颗粒度闸（认可稿标定的 L3 段数与字数下限）负责。
    if not target and prose_han(body)<MIN_HAN[kind==11]:
        problems.append(f"正文太短：约 {prose_han(body)} 字，低于下限 {MIN_HAN[kind==11]} 字。")
    if kind!=11 and not re.search(r"(?m)^\| *[-: ]+\|",body):
        problems.append("缺少必需的决策表。")
    draft_validation=work/"logs/预检/草稿"
    draft_validation.mkdir(exist_ok=True,parents=True)
    path=draft_validation/f"{key}.md"
    path.write_text(body)
    for check,args in (("check_colloquial.py",()),("check_granularity.py",("--strict",)),
                       ("check_report_style.py",("--hook",))):
        lint=pipeline.shell(work,check,str(path),*args)
        output=lint.stdout+lint.stderr
        # 口语闸的提示级命中（如「任何以」误中「何以」）不退改，只有阻断级才退改。
        blocking=re.search(r"阻断\s*([1-9]\d*)\s*处",output) or "❌" in output
        if lint.returncode>=2 or (lint.returncode and check=="check_colloquial.py" and blocking):
            message=(lint.stdout+lint.stderr).replace(str(work)+"/","")[-2000:]
            if "文档部件自指密度" in message:
                lines=[f"第 {i} 行：{line}" for i,line in enumerate(body.splitlines(),1)
                       if re.search(r"(?<![成资])本(?:节(?![约省])|章|维度|小节|表|图)",line)]
                message+="\n逐句改写以下命中行，改用业务对象作主语：\n"+"\n".join(lines)
            problems.append(message)
    return problems


FIGURE_RULE=("插图写法：先写一句引出句（……如下图所示。），下一行单独写 [FIGURE: 图题 | 画面描述]。"
             "图题不超过 24 字；画面描述不超过 200 字，写清版式、节点、连线方向和图上的简体中文短标签，"
             "不写数字、日期、金额和交底以外的事实；一个单元最多一张图，图与表不相邻。")


def section_slots(job, work, unit, profile, card, target=None, units=(), figures=0):
    heading,_,kind,scope=unit
    fill,block=run.get_contract(kind)
    common=("避免自指（本节/本章/本维度/本小节/本表/本图/本文/下文）、营销话术和加粗。"
            "未确认的状态或工期均待核验。未在资料中的数量、日期、标准、报价均不得添加。"
            "不要把图表文字和正文逐项重复。每段只承担一个判断。")
    if kind==11:
        instructions=("仅返回指定标题开始的 Markdown，不加子标题、图标记、自检或前言。"
                      "开篇陈述业务判断并覆盖标题对象，首段约120至150汉字，首段须出现标题中的关键词。"
                      "目标5至6个自然段，合计约650至850汉字。"+common+
                      "只写测算口径和风险，公式、投资/收益数字和表格由锁定载荷接入，避免引用流程术语和数据处理实现细节。")
    elif not units:
        low,high=int(target*.9),int(target*1.15)
        instructions=("仅返回指定标题开始的 Markdown，不加子标题、图标记、自检或前言。"
                      "开篇陈述业务判断并覆盖标题对象，首段约120至150汉字，首段须出现标题中的关键词。"
                      f"合计约 {low} 至 {high} 汉字，约 {max(3,round(target/110))} 个自然段。"
                      "展开写清对象、判据、责任方、产物和异常处置，把交底中的约束落到具体做法，不用空泛原则句凑字数。"
                      +common+"正文必须有一个能辅助判断的 Markdown 表格，每个表前有贴邻的引出句，表后说明表内取舍。"
                      "用 [TABLE: 表名] 标注，但不要手编图表编号。")
    else:
        size=(target-length.LEAD)//len(units)
        instructions=(f"本小节由 1 段约 {length.LEAD} 字的引子段和 {len(units)} 个三级单元组成，单元标题与顺序由规划确定，"
                      "引子段陈述本小节的业务判断并出现标题中的关键词。"
                      f"每个单元用「### 单元标题」开头（不加编号），2 至 4 个自然段、约 {size} 汉字，"
                      "围绕单元的覆盖范围写到对象、判据、责任方、产物或异常处置这一层。"
                      "全节至少一个能辅助判断的 Markdown 表格，放在最适合列举的单元里，表前有贴邻引出句，表后说明取舍，"
                      "用 [TABLE: 表名] 标注，不手编图表编号；表格不要连续出现在相邻单元的开头。"+common)
    if figures:
        instructions+=f"全节须插入 {figures} 张示意图，放在最需要图示的位置。"+FIGURE_RULE
    return {"_head":f"现在撰写：## {heading}","小节目标":scope,"成稿要求":instructions,
            "经验":lessons.slot_text()[0],
            "禁用词":banned_phrases(work),"交底":job["brief"],
            "样板":json.dumps(profile,ensure_ascii=False)+"\n"+card,"契约":block+"\n"+fill}


def unit_list(units, start, stop):
    return "\n".join(f"### {u['标题']}（覆盖：{u['覆盖']}）" for u in units[start:stop])


def draft(writers, chapter, key, heading, attempt, slots, units, event):
    """按批写一稿：先写引子段和前三个单元，再在同一会话里接着写后续单元。"""
    titles=[u["标题"] for u in units]
    if units:
        slots=dict(slots)
        slots["_head"]+=("。本次先返回 ## 标题行、引子段和以下单元，到最后一个列出的单元为止：\n"
                         +unit_list(units,0,BATCH))
    raw,receipt=writers.ask(chapter,f"材料-{key}-{attempt}",slots)
    body=clean(raw,heading)
    for start in range(BATCH,len(units),BATCH):
        more,_=writers.ask(chapter,f"材料-{key}-{attempt}-续{start//BATCH}",
                           {"_head":f"接着写 ## {heading} 的以下单元，只返回这些 ### 单元，不重复已写内容：\n"
                                    +unit_list(units,start,start+BATCH)})
        body=body.rstrip()+"\n\n"+clean(more,heading,partial=True)
    return clean(body,heading,titles),receipt


def locate(problems, body, titles, target):
    """把检查意见定位到需要重写的块：引子段或若干三级单元。返回块名列表，空表示整节重写。"""
    parts=blocks(body)
    if not titles:
        return []
    names=[n for n,_ in parts]
    if names[1:]!=titles:
        missing=[t for t in titles if t not in names]
        return missing or []
    line_of=[]
    for name,text in parts:
        line_of.extend([name]*(text.count("\n")+2))
    wanted=[]
    for problem in problems:
        for n in re.findall(r"第\s*(\d+)\s*行",problem):
            i=int(n)-1
            if 0<=i<len(line_of) and line_of[i] not in wanted:
                wanted.append(line_of[i])
        if problem.startswith(("正文太短","篇幅建议")):
            # 按差额一次挑够单元：从最短的开始，累计可补字数直到覆盖差额。
            gap=int(re.search(r"差约 (\d+) 字",problem).group(1)) if "差约" in problem else 0
            per=int(re.search(r"每单元约 (\d+) 字",problem).group(1)) if "每单元约" in problem else 0
            sizes=sorted(((len(case.HAN.findall(t)),n) for n,t in parts[1:]))
            if not gap or not per:
                wanted.extend(n for _,n in sizes[:max(1,len(sizes)//3)] if n not in wanted)
            for have,n in sizes:
                if gap<=0:
                    break
                if n not in wanted:
                    wanted.append(n)
                gap-=max(per-have,per//3)
        if problem.startswith("需要插图"):
            m=re.search(r"至少插入 (\d+) 张示意图，现有 (\d+) 张",problem)
            missing=int(m.group(1))-int(m.group(2)) if m else 1
            bare=sorted((p for p in parts[1:] if not FIGURE_MARK.search(p[1])),key=lambda p:-len(p[1]))
            wanted.extend(n for n,_ in bare[:missing] if n not in wanted)
        if "缺少必需的决策表" in problem:
            longest=max(parts[1:],key=lambda p:len(p[1]))[0]
            if longest not in wanted:
                wanted.append(longest)
    return wanted


def revise(writers, chapter, key, heading, attempt, body, problems, units):
    """P3 定点修订：只重写被定位到的块，代码换回原稿。"""
    titles=[u["标题"] for u in units]
    targets=locate(problems,body,titles,None)
    feedback=context.compact_feedback(problems,body)
    if not targets:
        slots={"_head":f"上一稿 ## {heading} 未通过检查。只改下列句子，其余保持原样，返回完整小节。","退改":feedback}
        raw,receipt=writers.ask(chapter,f"材料-{key}-{attempt}",slots)
        return clean(raw,heading,titles),receipt,["整节"]
    cover={u["标题"]:u["覆盖"] for u in units}
    per=next((int(m.group(1)) for p in problems for m in [re.search(r"每单元约 (\d+) 字",p)] if m),0)
    grow=f"，扩写到约 {per} 字" if per else ""
    asks=["引子段（连同 ## "+heading+" 标题行返回）" if t=="lead" else f"### {t}（覆盖：{cover.get(t,'')}{grow}）" for t in targets]
    slots={"_head":(f"上一稿 ## {heading} 未通过检查。只重写下列部分，按顺序返回这些部分的完整内容，"
                    "引子段连同 ## 标题行、单元连同 ### 标题行，其余部分保持不变不要返回：\n"+"\n".join(asks)),
           "退改":feedback}
    raw,receipt=writers.ask(chapter,f"材料-{key}-{attempt}",slots)
    text=re.sub(r"^\s*```(?:markdown|md)?\s*\n|\n```\s*$","",raw.strip(),flags=re.I)
    returned=dict(blocks(text if text.startswith("## ") else "## "+heading+"\n\n"+text))
    merged=[]
    for name,old in blocks(body):
        new=returned.get(name)
        if name=="lead" and "lead" in targets and returned.get("lead","").strip()!="## "+heading:
            new=returned["lead"]
        merged.append((name,new if (new and name in targets) else old))
    if not titles or [n for n,_ in merged][1:]!=titles:
        # 缺失单元：按规划顺序补入返回的块。
        have=dict(merged)
        have.update({n:t for n,t in returned.items() if n in titles})
        merged=[("lead",have.get("lead",""))]+[(t,have[t]) for t in titles if t in have]
    return clean(join(merged),heading,titles),receipt,targets


def write_section(writers, job, work, key, unit, profile, card, event, done_in_chapter, extra=None,
                  target=None, units=(), figures=0):
    heading,_,kind,_=unit
    chapter=key[0]
    titles=[u["标题"] for u in units]
    result=work/"logs"/f"section-{key}.json"
    saved=json.loads(result.read_text()) if result.is_file() else None
    if saved:
        cached_problems=section_checks(work,key,saved["body"],heading,kind,titles,target,figures)
        if not cached_problems:
            return saved["body"]
        event("退改",f"{key} 旧稿在同口径草稿检查中退回", "\n".join(cached_problems))
    slots=section_slots(job,work,unit,profile,card,target,units,figures)
    # 同章先写的小节若来自缓存，不在本会话里，作为衔接材料补给。
    if writers.sessions.get(chapter) in (None,"") and done_in_chapter:
        slots["衔接"]="\n\n".join(done_in_chapter)
    slots.update(extra or {})
    attempts=[int(f.stem.rsplit("-",1)[1]) for f in (work/"logs").glob(f"section-{key}-attempt-*.json")]
    start=max(attempts,default=0)+1
    body,problems=None,[]
    model=runtime.MODELS[job["writer"]]
    expanded=False
    for attempt in range(start,start+4):
        if body is None:
            event("写作",f"{model[0]} 开始 {key} {heading} 第 {attempt} 稿（第 {chapter} 章会话，"
                        f"{len(units) or 1} 个单元，目标约 {target or '—'} 字）")
            body,receipt=draft(writers,chapter,key,heading,attempt,slots,units,event)
            touched=["整节"]
        else:
            body,receipt,touched=revise(writers,chapter,key,heading,attempt,body,problems,units)
            event("写作",f"{key} 第 {attempt} 稿只重写：{'、'.join(touched)}")
        (work/"logs"/f"section-{key}-attempt-{attempt}.md").write_text(body)
        problems=section_checks(work,key,body,heading,kind,titles,target,figures)
        advice=length_advice(body,target,units)
        runtime.dump(work/"logs"/f"section-{key}-attempt-{attempt}.json",
                     {"receipt":receipt,"model":model[1],"problems":problems,"advice":advice,"rewrote":touched,
                      "target":target,"han":prose_han(body),"units":titles,"figures_required":figures,
                      "figures_marked":len(FIGURE_MARK.findall(body))})
        if not problems and advice and not expanded and attempt<start+3:
            # 篇幅只建议：给一次按差额扩写的机会，之后不论字数都放行。
            expanded=True
            problems=[advice]
            event("篇幅",f"{key} 约 {prose_han(body)} 字，目标约 {target} 字，按建议扩写一次")
            continue
        if not problems:
            runtime.dump(result,{"body":body,"receipt":receipt,"attempt":attempt,"han":prose_han(body),"target":target})
            note=f"（篇幅达成 {prose_han(body)/target:.0%}）" if target else ""
            event("写作",f"{key} 已通过逐节检查{note}")
            return body
        event("退改",f"{key} 第 {attempt} 稿退回", "\n".join(problems))
    raise RuntimeError(f"{key} 多稿仍有阻断问题（标题、表、插图、口语或颗粒度），详见逐稿日志。")


def write_waves(writers, job, work, cards, event):
    """P2：先规划分工与篇幅，再分两批写。第一批写各章第一节，第二批带着第一批的摘要卡写各章其余小节。"""
    units={key:row[0] for key,row in cards.items()}
    headings={key:u[0] for key,u in units.items()}
    sizes={key:length.unit_size(work,key) for key,u in units.items() if u[2]!=11}
    target=job.get("length") or length.DEFAULT_TARGET
    text,keys=lessons.slot_text()
    runtime.dump(work/"logs/lessons-injected.json",{"keys":keys,"text":text})
    if keys:
        event("经验",f"向写作会话注入 {len(keys)} 条往次经验")
    plan=board.make_plan(writers,work,job["brief"],units,event,target,sizes)
    alloc={k:len(plan["单元"][k]) for k in sizes}
    fig_need=length.figure_plan(target,alloc,TECHNICAL)
    event("配图",f"图下限 {length.figure_floor(target)} 张（固定 {length.FIXED_FIGURES} 张），"
                f"各节需自行插图：{'、'.join(f'{k}×{n}' for k,n in fig_need.items() if n) or '无'}")
    runtime.dump(work/"logs/figure-floor.json",{"floor":length.figure_floor(target),"fixed":length.FIXED_FIGURES,"need":fig_need})
    waves={}
    for key in cards:
        waves.setdefault(int(key[1:]),[]).append(key)
    bodies,summaries={},{}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(case.CHAPTERS)) as pool:
        for order in sorted(waves):
            jobs={}
            for key in waves[order]:
                unit,profile,card,_=cards[key]
                done=[bodies[k] for k in sorted(bodies) if k[0]==key[0]]
                others=[summaries[k] for k in sorted(summaries) if k[0]!=key[0]]
                extra={"分工":board.division(plan,key,headings)}
                if others:
                    extra["定稿摘要"]=board.board_text(others)
                plan_units=board.units_of(plan,key) if key in sizes else []
                section_target=(length.section_target(len(plan["单元"][key]),sizes[key]) if key in sizes else None)
                jobs[key]=pool.submit(write_section,writers,job,work,key,unit,profile,card,event,done,extra,
                                      section_target,plan_units,fig_need.get(key,0))
            for key,future in jobs.items():
                bodies[key]=future.result()
                summaries[key]=board.card(key,headings[key],bodies[key],plan)
            board.save_cards(work,summaries)
            event("状态板",f"第 {order} 批 {len(jobs)} 节定稿，摘要卡已更新")
    return bodies


IMAGE_STYLE=("横向企业售前技术示意图，白底，蓝色为主、橙色只作强调，扁平矢量信息图风格，留白充足。")
IMAGE_TAIL=("图中只用正确的简体中文短标签，不写数字、日期、金额和品牌，不画人物照片，文字不变形。")


def render_marked(work, sections, event):
    """把写作代理的 [FIGURE: 图题 | 画面描述] 交给豆包生成，并在原位换成图片行。闸只数数量，不判质量。"""
    from materials import figure_tool
    jobs=json.loads((work/"figure-jobs.json").read_text())
    marks=[]
    for key in sorted(sections):
        for i,(caption,scene) in enumerate(FIGURE_MARK.findall(sections[key])):
            slot=f"{key}{chr(97+i)}"
            jobs[slot]={"caption":caption.strip()[:64],"prompt":IMAGE_STYLE+scene.strip()+IMAGE_TAIL}
            marks.append((key,slot,caption,scene))
    if not marks:
        return {}
    runtime.dump(work/"figure-jobs.json",jobs)
    results={}
    def one(slot):
        for attempt in (1,2):
            try:
                return figure_tool.render(work,slot)
            except Exception as ex:
                if attempt==2:
                    raise RuntimeError(f"插图 {slot} 生成失败：{ex}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures={slot:pool.submit(one,slot) for _,slot,_,_ in marks}
        for slot,future in futures.items():
            data=future.result()
            results[slot]=data
            how="复用缓存" if data.get("reused_from_cache") else f"由 {data.get('model','')} 生成"
            event("生图",f"插图 {slot}「{data['caption']}」{how}")
    out={}
    for key,slot,caption,scene in marks:
        data=results[slot]
        line=f"[FIGURE: {caption} | {scene}]"
        asset=f"[IMAGE_ASSET: 素材库/AI生图/{data['filename']} | {data['caption']}]"
        sections[key]=sections[key].replace(line,asset,1)
        out[slot]={**data,"inline":True,"范式":"范式二 流程与关系图"}
    leftover=[k for k,v in sections.items() if FIGURE_MARK.search(v)]
    if leftover:
        raise RuntimeError(f"插图标记未全部回填：{leftover}")
    return out


def do_figure(op, work, slot, event):
    from materials import figure_tool
    task=json.loads((work/"figure-jobs.json").read_text())[slot]
    if figure_tool.policy(work)!="generate" and figure_tool.cached(task["prompt"]):
        # 同提示词的图已在缓存：本地复用，不调用豆包，也不占主代理一轮。
        data=figure_tool.render(work,slot)
        event("生图",f"{slot} 复用缓存中同提示词的图（{data.get('model','')}），未调用豆包")
        return data
    start=f"仅调用 harness_render_figure 一次，参数 slot 为字符串 {slot}。得到结果后结束。"
    parent,events=op.turn(start,label=f"seedream-{slot}")
    record=work/"project/素材库/AI生图"/f"fig{slot}.json"
    if not record.is_file():
        details=[e.get("part",{}).get("state",{}) for e in events if e.get("type")=="tool_use"]
        raise RuntimeError(f"豆包图位 {slot} 未完成：{str(details)[-1800:]}")
    data=json.loads(record.read_text())
    data["session"]=parent
    event("生图",f"{slot} 由 {data['model']} 生成，调用编号 {data['request_id']}")
    return data


def finalize(work, job, cfg, locked, sections, figures):
    project=work/"project"
    params,cash_table=run.numeric_material(locked,case.cost_fragments(work))
    assets=project/"素材库/AI生图"
    numerical={key:asset_pass.FILES[key][1] for key in ("31","32","41")}
    scenarios=asset_charts.create(work,locked,numerical)
    runtime.dump(work/"logs/locked-scenarios.json",scenarios)
    for key,filename in numerical.items():
        figures[key]={"filename":filename,"caption":asset_pass.FILES[key][2],"model":"Harness 锁定测算引擎"}
    for key,fig in figures.items():
        fig["source"]=str((assets/fig["filename"]).relative_to(work))
        if key=="31" or fig.get("inline"):
            continue
        description=f"{fig['caption']}如下图所示。\n[IMAGE_ASSET: 素材库/AI生图/{fig['filename']} | {fig['caption']}]"
        sections[key]=run.insert_local(sections[key],"",description)
    low=min(row["净现值万元"] for row in scenarios)
    high=max(row["净现值万元"] for row in scenarios)
    sections["41"]+=f"\n\n迁移电量或价差分别变动 20% 时，试算净现值区间为 {low:.2f} 至 {high:.2f} 万元。尽调应分别锁定生产班次可调电量及适用价差，再据此复核资金承诺。"
    assembled=finance.compose(sections["31"],run.insert_local(sections["32"],cash_table,""),params,locked,job["resources"])
    fig=figures["31"]
    lead="稳定年运营现金支出按项目自用口径单独列示"
    insertion="稳定年毛收益、固定支出和净现金流的关系如下图所示。\n"
    insertion+=f"[IMAGE_ASSET: 素材库/AI生图/{fig['filename']} | {fig['caption']}]\n\n"
    insertion+="净现金流用于观察稳定年的运营净额，建设支出在投资年度单列。\n\n"
    if lead not in assembled:
        raise RuntimeError("无法定位测算图位。")
    assembled=assembled.replace(lead,insertion+lead,1)
    approved={}
    for i in range(1,5):
        key=f"{i:02}"
        draft=cfg["章节"][key]["draft"]
        body=assembled if i==3 else "\n\n".join(sections[f"{i}{n}"] for n in (1,2))
        candidate=project/"中间件/已审"/draft
        candidate.write_text(body.strip()+"\n")
        approved[key]={"draft":draft}
    runtime.dump(work/"approved.json",approved)
    runtime.dump(work/"logs/figures.json",figures)
    return approved


def publish(op, work, cfg, approved, figures, event):
    project=work/"project"
    for ack in ("逐块撰写","收益测算"):
        (project/"配置"/f".skill_ack_{ack}").touch()
    for key,info in approved.items():
        draft=info["draft"]
        out=project/"草稿"/draft
        candidate=project/"中间件/已审"/draft
        if not out.is_file() or out.read_bytes()!=candidate.read_bytes():
            _,events=op.turn(f"只调用一次 harness_commit，chapter 为字符串 {key}。无论返回什么都结束，不用其他工具。",
                             label=f"commit-{key}")
            if not out.is_file() or out.read_bytes()!=candidate.read_bytes():
                detail=[e.get("part",{}).get("state",{}) for e in events if e.get("type")=="tool_use"]
                raise RuntimeError(f"第{key}章写后 Hook 未放行：{str(detail)[-3300:]}")
        event("Hook",f"第 {key} 章原生提交检查通过")
    sys.path.insert(0,str(work/"lib/scripts"))
    from gen_image import 草稿指纹
    from datetime import datetime
    provenance={}
    for key,fig in figures.items():
        draft=approved["0"+key[0]]["draft"]
        path=work/fig["source"]
        provenance[fig["filename"]]={"图名":fig["caption"],"描述":fig["caption"],"草稿":draft,
            "草稿指纹":草稿指纹((project/"草稿"/draft).read_text()),"范式":fig.get("范式") or asset_pass.FILES[key][0],
            "回填时间":datetime.now().astimezone().isoformat(timespec="seconds"),"产出方式":fig["model"],
            "sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
    runtime.dump(project/"素材库/AI生图/生成留痕.json",provenance)
    gate(work,"check_figure_provenance.py")
    op.turn("只调用一次 harness_closeout 做收尾预检，结束。",label="closeout")
    for script,args in [("harness_run.py",("run","p3")),("release.py",("--stage-only",)),
                        ("harness_run.py",("run","p4")),("harness_run.py",("run","p5"))]:
        result=gate(work,script,*args)
        event("发布",f"{args[-1]} 已完成，退出码 {result.returncode}")
    output=project/"输出"/cfg["单文件输出名"]
    if not output.is_file():
        raise RuntimeError("发布未生成 Word。")
    # 交付物是 Word：放到运行目录顶层的 交付/，与中间件、评分、诊断分开。
    deliver=work.parent/"交付"
    deliver.mkdir(exist_ok=True)
    import shutil
    shutil.copy2(output,deliver/output.name)
    event("交付",f"Word 已放入 交付/{output.name}")
    return {"filename":output.name,"material_path":"workspace","figure_count":len(figures)}


def execute(work, job, event, token):
    event("建档","启动多章售前流程。")
    cfg,locked=setup(work,job)
    cards={}
    for i,(_,units) in enumerate(case.CHAPTERS,1):
        for j,unit in enumerate(units,1):
            key=f"{i}{j}"
            name,ref,kind,_=unit
            card,retrieval=asset_pass.asset_card(work,key,name,ref,kind)
            cards[key]=(unit,case.case_profile(work,ref),card,retrieval)
    runtime.dump(work/"logs/retrieval.json",{k:v[3] for k,v in cards.items()})
    event("取材",f"为 {len(cards)} 节召回 {sum(v[3]['样板数'] for v in cards.values())} 条写法样板")
    with native.Native(work,token,materials=True,text=job["writer"]) as op:
        ledger=context.Ledger(work)
        op.ledger=ledger
        # 会话上限：每章一个写作会话 + 一个规划会话。
        writers=context.ChapterSessions(op,work,ledger,cap=len(case.CHAPTERS)+1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(TECHNICAL)) as pool:
            figure_jobs={slot:pool.submit(do_figure,op,work,slot,event) for slot in sorted(TECHNICAL)}
            sections=write_waves(writers,job,work,cards,event)
            figures={key:future.result() for key,future in figure_jobs.items()}
        figures.update(render_marked(work,sections,event))
        event("会话",f"模型会话 {len([s for s in writers.sessions.values() if s])} 个（上限 {writers.cap}，含规划 1 个）")
        approved=finalize(work,job,cfg,locked,sections,figures)
        result=publish(op,work,cfg,approved,figures,event)
    learned=lessons.learn_from_run(work,work.parent.name)
    if not learned.get("跳过"):
        event("经验",f"从本轮退改学习：命中 {learned['命中']} 类，新增 {learned['新增']}，"
                    f"恢复 {learned['恢复']}，降级 {learned['降级']}")
    return result
