"""Measure only matched report units and verify the Word's financial cells."""
from __future__ import annotations

import math
import json
import re
import sys
from collections import Counter
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from benchmark import case, run
import pipeline
import runtime

sys.path.insert(0,str(runtime.ENGINE/"lib/scripts"))
from measure_against_anchor import compute_metrics
from kb_vendor.ooxml_doc import parse_docx

CANONICAL = run.WORK/"project/配置/锁定载荷.json"


def find_section(doc,title):
    headings=doc["blocks"]
    pos=next((i for i,b in enumerate(headings)
              if b.get("type")=="heading" and title in b.get("text","")),None)
    if pos is None:
        found=[b["text"] for b in headings if b.get("type")=="heading"]
        raise ValueError(f"未定位节 {title}：{found}")
    level=headings[pos].get("heading_level",2)
    end=next((i for i in range(pos+1,len(headings))
              if headings[i].get("type")=="heading" and headings[i].get("heading_level",9)<=level),len(headings))
    return headings[pos:end]


def reference_title(reference):
    files=(runtime.ENGINE/"assets/案例资源库"/case.ANCHOR/"切片").glob(reference+"_*.md")
    return next(files).stem.split("_",1)[1]


def docx_text_and_rows(word):
    with ZipFile(word) as archive:
        assert archive.testzip() is None, "Word ZIP 完整性检查失败"
        tree=ET.fromstring(archive.read("word/document.xml"))
    ns={"w":"http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    txt=lambda x:"".join(n.text or "" for n in x.findall(".//w:t",ns))
    return txt(tree),[[[txt(cell) for cell in row.findall("w:tc",ns)] for row in t.findall("w:tr",ns)]
                     for t in tree.findall(".//w:tbl",ns)]


def verify_numeric(word):
    locked=json.loads(CANONICAL.read_text())["默认"]
    result=locked["结论"]
    flow=locked["现金流"]
    text, tables=docx_text_and_rows(word)
    cash=next(t for t in tables if "累计净现金流" in t[0][-1])
    rows=[r for r in cash[1:] if re.search(r"第\s*\d+\s*年",r[0])]
    assert len(rows)==10
    passed=0
    independent=[]
    for i,row in enumerate(rows):
        expected=[flow[k][i]/10000 for k in ("收益","运营成本","投资支出","净现金流","累计净现金流")]
        get=lambda value:0.0 if value.strip() in ("—","") else float(value.strip().replace("−","-").replace(",",""))
        values=list(map(get,row[1:]))
        assert len(values)==5
        assert all(math.isclose(x,y,abs_tol=.005) for x,y in zip(values,expected)), (i,row,expected)
        rate=(.50,.85,1)[min(i,2)]
        revenue,opex,capex=360000*rate,80000,960000 if i==0 else 0
        independent.append(revenue-opex-capex)
        assert all(math.isclose(x*10000,y,abs_tol=50) for x,y in zip(values,
            (revenue,opex,capex,revenue-opex-capex,sum(independent))))
        passed+=5
    accumulation=0
    payback=None
    for i,value in enumerate(independent):
        if accumulation<0<=accumulation+value:
            payback=i+(-accumulation)/value
            break
        accumulation+=value
    npv=sum(v/(1.08**(i+1)) for i,v in enumerate(independent))
    assert round(payback,2)==result["静态回收期"], (payback,result)
    assert abs(npv-result["NPV"])<.01, (npv,result)
    for term in ("4.26","77.70","28.00","36.00","96.00"):
        assert term in text, term
    return {"现金流核验单元格":passed,"总投资万元":96,"稳定年收益万元":36,"稳定年净现金流万元":28,
            "静态回收期年":round(payback,2),"净现值万元":round(npv/10000,2)}


def metrics_for(sections):
    blocks=[b for section in sections for b in section]
    density={str(i): {"figures":sum(bool(b.get("image_relationship_ids")) for b in part)}
             for i,part in enumerate(sections,1)}
    return compute_metrics({"blocks":blocks,"statistics":{"section_density":density}})


def main():
    word=run.ARTIFACTS/(case.NAME+".docx")
    original=json.loads((runtime.ENGINE/"assets/案例资源库"/case.ANCHOR/"结构.json").read_text())
    produced=parse_docx(word)
    matched=[]
    old_all,new_all=[],[]
    old_noncalc,new_noncalc=[],[]
    calc_sources={"0029":("0029","0030","0031","0032","0033"),"0034":("0034","0035","0036","0037")}
    for i,(chapter,sections) in enumerate(case.CHAPTERS,1):
        for j,(title,ref,kind,scope) in enumerate(sections,1):
            paired=calc_sources.get(ref,(ref,))
            base=[b for one in paired for b in find_section(original,reference_title(one))]
            new=find_section(produced,title)
            old_all.append(base)
            new_all.append(new)
            if i!=3:
                old_noncalc.append(base)
                new_noncalc.append(new)
            report=json.loads((run.REVIEW/f"{i}{j}.json").read_text())
            matched.append({"编号":f"{i}.{j}","小节":title,"锚点切片":paired,
                "认可稿":metrics_for([base]),
                "评测稿":metrics_for([new]),
                "写作轮数":sum(not a.get("adapter_repair") for a in report["attempts"]),"双审通过":report["passed"]})
    hooks=[json.loads(line) for line in (run.WORK/"native-hooks.jsonl").read_text().splitlines()]
    delegation=[json.loads(line) for line in (run.REVIEW/"delegation.jsonl").read_text().splitlines()]
    assert all(d["parent"]!=d["child"] for d in delegation)
    metrics={
        "比较范围":"四章八节同功能配对；原认可稿其余部分剔除。",
        "认可稿":metrics_for(old_all),
        "评测稿":metrics_for(new_all),
        "非测算六节":{"认可稿":metrics_for(old_noncalc),"评测稿":metrics_for(new_noncalc)},
        "分节":matched,
        "测算":verify_numeric(word),
        "子会话数":dict(Counter(d["role"] for d in delegation)),
        "Hook成功数":dict(Counter(d["hook"] for d in hooks if d.get("hook") and d.get("status")==0)),
        "盲评":"未做。模型审查判据与客观指标分别呈现。",
    }
    runtime.dump(run.ARTIFACTS/"对照证据.json",metrics)
    print(json.dumps({k:v for k,v in metrics.items() if k!="分节"},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
