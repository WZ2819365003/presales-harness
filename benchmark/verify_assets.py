"""Check the enhanced DOCX against the first benchmark and its source assets."""
from __future__ import annotations

import json
import re
from collections import Counter
from hashlib import sha256
from zipfile import ZipFile

import runtime
from benchmark import asset_pass as run, case, compare
from benchmark.compare import find_section, metrics_for, parse_docx


def main():
    output=next(run.OUT.glob("*.docx"))
    decoded=parse_docx(output)
    old=json.loads((runtime.ROOT/"artifacts/native-benchmark/对照证据.json").read_text())
    parts, noncalc=[],[]
    for i,(chapter,sections) in enumerate(case.CHAPTERS,1):
        for title,*_ in sections:
            part=find_section(decoded,title)
            parts.append(part)
            if i!=3:
                noncalc.append(part)
    metrics=metrics_for(parts)
    narrative=metrics_for(noncalc)
    assert metrics["图"]==len(run.FILES)==6
    with ZipFile(output) as z:
        blobs=[z.read(n) for n in z.namelist() if n.startswith("word/media/") and not n.endswith("/")]
        assert len(blobs)==6 and len({sha256(b).digest() for b in blobs})==6
    source=run.PROJECT/"配置"
    compare.CANONICAL=source/"锁定载荷.json"
    numbers=compare.verify_numeric(output)
    plain,_=compare.docx_text_and_rows(output)
    assert all(s not in plain for s in ("约4周","约6周","约8周","具备只读采集条件"))
    flow=json.loads((source/"门禁清单.json").read_text())
    checks={k:v["状态"] for k,v in flow["阶段"].items()}
    assert len(checks)==7 and all(v=="PASS" for v in checks.values()) and not flow["越过记录"]
    staged=json.loads((run.PROJECT/"中间件/待发布/最近装配.json").read_text())
    assert staged["sha256"]==sha256(output.read_bytes()).hexdigest()
    materials=json.loads((run.OUT/"取材与图表证据.json").read_text())
    declarations=json.loads((source/"配图图谱.json").read_text())["planned"]
    assert sum(x["min_figures"] for x in declarations)==6
    records=[json.loads(f.read_text()) for f in sorted(run.STORE.glob("*.json"))]
    use={f.stem:json.loads(f.read_text())["处理"] for f in run.STORE.glob("*.json")}
    for code in run.EDIT:
        prompt=(run.MATERIAL/f"{code}-asset-revise.md").read_text()
        assert "匿名写法样板" in prompt
        assert "## 样板原文" not in prompt
    provenance=json.loads((run.PROJECT/"素材库/AI生图/生成留痕.json").read_text())
    assert len(provenance)==6
    hooks=[json.loads(l) for l in (run.WORK/"native-hooks.jsonl").read_text().splitlines()]
    committed={x.get("file") for x in hooks if x.get("hook")=="hook_formula" and x.get("status")==0}
    assert len(committed)==4
    report={
        "认可稿":old["认可稿"],
        "初版":old["评测稿"],
        "增强版":metrics,
        "非测算六节":{"认可稿":old["非测算六节"]["认可稿"],"初版":old["非测算六节"]["评测稿"],"增强版":narrative},
        "通过的阶段":checks,"强制越过":len(flow["越过记录"]),
        "原生写作修订":use,
        "样板覆盖节数":len(materials["样板召回"]),
        "召回样板数":sum(x["样板数"] for x in materials["样板召回"].values()),
        "图像产出":dict(Counter(x["产出方式"] for x in provenance.values())),
        "财务校验":numbers,
    }
    runtime.dump(run.OUT/"增强版核验.json",report)
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
