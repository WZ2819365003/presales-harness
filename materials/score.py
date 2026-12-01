"""Independent, read-only OpenCode scoring session for published Word reports."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import runtime
from benchmark import native
from materials import diagnose
from presales.config import default_config
from pipeline import output_json

WEIGHTS={"facts":("交底与事实",25),"decision":("投资决策",20),"delivery":("可实施性",15),
         "finance":("测算与决策联系",20),"visuals":("图表与版式",15),"writing":("报告表达",5)}
SEVERITIES=("critical","important","minor")
SCOPES=("brief","content","figure","layout","finance")


def loads_lenient(text):
    """Parse the scorer's JSON, repairing trailing commas and stray ASCII quotes inside strings."""
    raw=text[text.find("{"):text.rfind("}")+1] if "{" in text else text
    try:
        return output_json(text)
    except ValueError:
        pass
    raw=re.sub(r",\s*([}\]])",r"\1",raw)
    out=[]
    in_str=False
    i=0
    while i<len(raw):
        ch=raw[i]
        if ch=="\\" and in_str:
            out.append(raw[i:i+2]); i+=2; continue
        if ch=='"':
            if not in_str:
                in_str=True
            else:
                rest=raw[i+1:].lstrip()
                if not rest or rest[0] in ",:}]":
                    in_str=False
                else:
                    ch="\\\""  # quote inside a value
        out.append(ch); i+=1
    return json.loads("".join(out))


NS={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def extract(word, locked):
    def txt(node):
        return "".join(ch.text or "" for ch in node.findall(".//w:t",NS)).strip()
    with ZipFile(word) as archive:
        if archive.testzip():
            raise RuntimeError("Word 压缩结构校验失败。")
        tree=ET.fromstring(archive.read("word/document.xml"))
        images=[archive.read(n) for n in archive.namelist() if n.startswith("word/media/") and not n.endswith("/")]
    blocks=[]
    cash=None
    for node in tree.find("w:body",NS):
        if node.tag.endswith("}tbl"):
            rows=[[txt(c) for c in r.findall("w:tc",NS)] for r in node.findall("w:tr",NS)]
            if rows and any("累计净现金流" in c for c in rows[0]):
                cash=rows[1:]
            blocks.extend(" | ".join(r) for r in rows)
        else:
            text=txt(node)
            if text:
                blocks.append(text)
    if cash is None:
        raise RuntimeError("Word 缺少现金流表。")
    cf=locked["现金流"]
    vals=locked["参数"]
    amount=lambda k:vals[k]["取值"]
    rev=amount("年迁移电量")*amount("综合价差")
    opex=amount("固定年运营费")
    investment=amount("系统建设投资")
    discount=locked["结论"]["折现率"]
    rows=[r for r in cash if re.search(r"第\s*\d+\s*年",r[0])]
    if len(rows)!=cf["测算期"]:
        raise RuntimeError("Word 现金流日期行数与测算期不符。")
    independent=[]
    for i,row in enumerate(rows):
        realized=rev*(.5,.85,1)[min(i,2)]
        capex=investment if i==0 else 0
        value=realized-opex-capex
        independent.append(value)
        expected=[realized,opex,capex,value,sum(independent)]
        observed=[0 if cell.strip() in ("","—","-") else float(cell.replace("−","-").replace(",",""))
                  for cell in row[1:]]
        if len(observed)!=5 or not all(math.isclose(x*10000,y,rel_tol=0,abs_tol=50.1)
                                     for x,y in zip(observed,expected)):
            raise RuntimeError(f"Word 第 {i+1} 年现金流与独立复算不一致。")
    npv=sum(v/(1+discount)**(i+1) for i,v in enumerate(independent))/10000
    if not math.isclose(npv,locked["结论"]["NPV"]/10000,rel_tol=0,abs_tol=.005):
        raise RuntimeError("净现值与独立复算不一致。")
    return blocks,images,len(rows)*5,npv


def validate(answer,evidence):
    values=answer["scores"]
    if set(values)!=set(WEIGHTS) or not isinstance(answer["summary"],str):
        raise ValueError("评分结果缺少维度或摘要。")
    for key,row in values.items():
        if type(row["points"]) is not int or not 0<=row["points"]<=WEIGHTS[key][1]:
            raise ValueError(f"{key} 分值超出范围。")
        if (not isinstance(row["quote"],str) or len(row["quote"])<3
                or row["quote"] not in evidence.get(row["evidence"],"")):
            raise ValueError(f"{key} 引文未命中 {row['evidence']}；结果引文 {row['quote']}")
        if not isinstance(row["reason"],str) or not row["reason"]:
            raise ValueError(f"{key} 缺少评分理由。")
    if not isinstance(answer["issues"],list) or not 1<=len(answer["issues"])<=5:
        raise ValueError("改进项须为一至五条。")
    for n,issue in enumerate(answer["issues"],1):
        if issue.get("evidence") not in evidence:
            raise ValueError(f"第 {n} 条改进项的 evidence {issue.get('evidence')} 不是证据编号。")
        if issue.get("severity") not in SEVERITIES:
            raise ValueError(f"第 {n} 条改进项 severity 只能取 {'/'.join(SEVERITIES)}，收到 {issue.get('severity')}。")
        if issue.get("scope") not in SCOPES:
            raise ValueError(f"第 {n} 条改进项 scope 只能取 {'/'.join(SCOPES)}，收到 {issue.get('scope')}。")
        if any(not isinstance(issue.get(k),str) or not issue[k] for k in ("problem","fix")):
            raise ValueError(f"第 {n} 条改进项缺少 problem 或 fix。")
    return sum(row["points"] for row in values.values())


def scale_caps(ratio):
    """Hard ceilings from scorer.md when the report is much thinner than approved anchors."""
    caps={}
    # 用户选了篇幅档位时，按所选目标衡量展开是否到位；否则按决策型认可稿。
    rules=default_config().scoring
    text=ratio.get("篇幅目标",ratio.get("正文汉字"))
    if text is not None:
        hit=next((c for c in rules.text_caps if text<c.below),None)
        if hit:
            caps.update(decision=hit.decision,delivery=hit.delivery,writing=hit.writing)
    figures=ratio.get("图")
    if figures is not None:
        hit=next((c for c in rules.figure_caps if figures<c.below),None)
        if hit:
            caps["visuals"]=hit.visuals
    return caps


def layout_evidence(word):
    """分页证据。PDF 只是读分页用的临时件，转出、读完即删；交付物始终是 Word。"""
    office=shutil.which("soffice") or "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if not Path(office).is_file() or not shutil.which("pdftotext"):
        return ["分页证据：本机没有配置 Word 分页渲染，图像可从 OCR 和文件内容检查。"]
    with tempfile.TemporaryDirectory(prefix="presales-score-") as folder:
        subprocess.run([office,f"-env:UserInstallation={Path(folder).as_uri()}","--headless",
                        "--convert-to","pdf","--outdir",folder,str(word)],
                       check=True,capture_output=True,text=True,timeout=90)
        pdf=Path(folder)/(word.stem+".pdf")
        text=subprocess.run(["pdftotext","-layout",str(pdf),"-"],check=True,capture_output=True,text=True,timeout=20).stdout
    pages=[[ln.strip() for ln in page.splitlines() if ln.strip()] for page in text.split("\f") if page.strip()]
    evidence=[f"分页证据：LibreOffice 渲染 {len(pages)} 页。"]
    for i,page in enumerate(pages,1):
        if len(page)<=7 and not any(re.match(r"^图\s*\d",line) for line in page):
            evidence.append(f"分页证据：第 {i} 页内容稀疏，仅 {len(page)} 行非空文本，含页码。")
        if i<len(pages) and re.search("如下图所示[。.]?",page[-2] if len(page)>1 else page[-1]):
            evidence.append(f"分页证据：第 {i} 页图前引出句与后一页的图跨页。")
    return evidence


def score(root, provider=None):
    provider=provider or os.environ.get("PRESALES_SCORE_PROVIDER") or "deepseek"
    job=json.loads((root/"status.json").read_text())
    if job["status"]!="ready" or job.get("workflow")!="materials":
        raise RuntimeError("多章报告发布后才能评分。")
    work=root/"workspace"
    project=work/"project"
    output=project/"输出"/job["filename"]
    locked=json.loads((project/"配置/锁定载荷.json").read_text())["默认"]
    blocks,images,checked,npv=extract(output,locked)
    plan=json.loads((work/"logs/figures.json").read_text())
    hashes={hashlib.sha256(blob).hexdigest() for blob in images}
    for item in plan.values():
        if hashlib.sha256((work/item["source"]).read_bytes()).hexdigest() not in hashes:
            raise RuntimeError("Word 配图与登记文件不同。")
    assets=[str(work/i["source"]) for i in plan.values()]
    ocr=subprocess.run(["swift",str(Path(__file__).with_name("ocr.swift")),*assets],
                       capture_output=True,text=True,timeout=90)
    if ocr.returncode:
        ocr_lines=["图像 OCR 不可用："+ocr.stderr[-180:].replace("\n"," ")]
    else:
        ocr_lines=["图像 OCR "+s.replace("\t"," | ") for s in ocr.stdout.splitlines()]
    report_facts=[
        f"结构核验：Word 实际包含 {len(hashes)} 张不同图像，其中豆包示意图 {sum('request_id' in i for i in plan.values())} 张。",
        f"独立复算：Word 的 {checked} 个现金流单元格一致，净现值为 {npv:.2f} 万元。",
        *["图位 "+key+" "+row["caption"]+"，文件 "+row["filename"] for key,row in sorted(plan.items())],
    ]
    diag=diagnose.collect(root)
    report_facts.extend(diagnose.evidence_lines(diag))
    entries=["客户原交底 "+job["brief"],*report_facts,*ocr_lines,*blocks]
    desc=Path(__file__).with_name("scorer.md")
    rubric=desc.read_text()
    directory=root/"评分"
    directory.mkdir(exist_ok=True)
    entries.extend(layout_evidence(output))
    evidence={f"E{i:03}":line for i,line in enumerate(entries,1)}
    prompt="按评分说明输出 JSON。以下为连续编号的真实验收证据。\n\n"+"\n".join(f"{k} | {v}" for k,v in evidence.items())
    runtime.dump(directory/"证据.json",evidence)
    (directory/"评分量尺.md").write_text(rubric)
    with native.gateway() as token:
        runtime.configure(directory)
        config=json.loads((directory/"opencode.json").read_text())
        config["agents"]={"presales-score":{"description":"独立售前成稿评分","mode":"primary","system":rubric}}
        config["permissions"]=[{"action":"*","resource":"*","effect":"deny"}]
        runtime.dump(directory/"opencode.json",config)
        os.environ[runtime.MODELS[provider][3]]=token
        error=[]
        for i in range(1,4):
            text,session,tools=runtime.run(directory,provider,"presales-score",prompt+"\n"+("\n".join(error) if error else ""),isolated=True)
            (directory/f"响应-{i}.txt").write_text(text)
            try:
                if tools:
                    raise ValueError("评分会话出现了工具调用。")
                answer=loads_lenient(text)
                total=validate(answer,evidence)
                break
            except (ValueError,TypeError,KeyError) as ex:
                error=["上次评分格式验收失败："+str(ex)+"。请重新输出，并核对引文为编号行的连续原文。"]
        else:
            raise RuntimeError(error[0])
    for code,cap in scale_caps(diag["scale_ratio"]).items():
        row=answer["scores"][code]
        if row["points"]>cap:
            row["reason"]+=f"（体量上限：评分员给 {row['points']} 分，按量尺截为 {cap} 分）"
            total-=row["points"]-cap
            row["points"]=cap
    critical=any(x["severity"]=="critical" for x in answer["issues"])
    from materials import lessons
    proposed=lessons.propose_from_score(answer,root.name)
    state="人工复审后可对外" if total>=85 and not critical else "内部评审，按扣分整改"
    runtime.dump(directory/"评分.json",{**answer,"total":total,"state":state,"score_session":session,
                 "model":runtime.MODELS[provider][1],"word_sha256":hashlib.sha256(output.read_bytes()).hexdigest()})
    lines=["# 售前方案评分","",f"**{total}/100 · {state}**　评分模型：{runtime.MODELS[provider][0]}","",answer["summary"],"",
           "| 维度 | 得分 | 扣分或给分依据 |","|---|---:|---|"]
    for code,(label,weight) in WEIGHTS.items():
        row=answer["scores"][code]
        lines.append(f"| {label} | {row['points']}/{weight} | {row['reason'].replace('|','｜')}（{row['evidence']}） |")
    lines.extend(["","## 优先改进",""])
    for issue in answer["issues"]:
        lines.append(f"- **{issue['problem']}**（{issue['evidence']}）{issue['fix']}")
    scale_facts=[s for s in report_facts if s.startswith("体量比例")]
    lines.extend(["","## 核验与证据","",*["- "+s for s in report_facts[:2]+scale_facts],"",
                  "逐条评分引文见同目录的评分 JSON 和证据 JSON。运行过程的稿次与退改见 `诊断/运行诊断.md`。"])
    diagnose.write(root)
    report=directory/"售前评分.md"
    report.write_text("\n".join(lines)+"\n")
    return report
