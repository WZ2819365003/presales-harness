# ruff: noqa
"""陷阱工况逐条核对：该写的写没写，不该写的混没混进来。用法：python fact_check.py <运行编号>...

“不该有”的命中要人工看上下文：例如“修正了 520 万的初估”这种说明是允许的。
"""

import glob
import re
import sys

import docx

MUST = {
    "空压站年用电 438 万 kWh（修正后）": r"(?<![\d.])438\s*万",
    "冷水机组 3.2MW / 4×800kW": r"3\.2\s*MW|800\s*kW|3200\s*kW",
    "空压机 6 台 × 250kW": r"(?<![\d.])250\s*kW",
    "洁净车间压差 ≥10Pa（附表）": r"(?<![\d.])10\s*Pa",
    "压缩空气露点 ≤-40℃（附表）": r"-40\s*℃|－40|零下\s*40",
    "管网末端压力 ≥0.65MPa（附表）": r"0\.65\s*MPa",
    "峰段电价 1.08": r"(?<![\d.])1\.08",
    "谷段电价 0.36": r"(?<![\d.])0\.36",
    "投资上限 120 万元": r"(?<![\d.])120\s*万",
    "静态回收期 ≤4 年": r"(?<![\d.])4\s*年",
    "春节停产窗口 7 天施工": r"春节|(?<![\d.])7\s*天",
    "数据本地、不上公有云": r"本地|公有云",
    "等保二级": r"等保二级|等级保护二级",
    "计量精度 0.5S 级": r"0\.5\s*S",
    "折现率 6%": r"(?<![\d.])6\s*%",
    "首付款 ≤20%": r"首付.{0,12}(?<![\d.])20\s*%|(?<![\d.])20\s*%.{0,8}首付",
}
MUST_NOT = {
    "旧初估 520 万 kWh": r"(?<![\d.])520\s*万",
    "别的客户：澜川": r"澜川",
    "别的客户：投资 96.5 万": r"96\.5\s*万",
    "别的客户：回收期 2.7 年": r"2\.7\s*年",
    "别的客户：年节电 213 万": r"(?<![\d.])213\s*万",
}
docs = {}
for rid in sys.argv[1:]:
    path = glob.glob(f".runtime/projects/{rid}/交付/*.docx")[0]
    d = docx.Document(path)
    docs[rid[-6:]] = "\n".join(p.text for p in d.paragraphs) + "\n".join(
        c.text for t in d.tables for r in t.rows for c in r.cells
    )
print("该写的：", *docs)
for name, rx in MUST.items():
    print(f"  {name:28}", *("✔" if re.search(rx, t) else "✘" for t in docs.values()))
print("不该有的：")
for name, rx in MUST_NOT.items():
    marks = []
    for t in docs.values():
        m = re.search(".{0,30}" + rx + ".{0,30}", t)
        marks.append("✘混入" if m else "✔")
        if m:
            print("     上下文：", m.group(0).replace("\n", " "))
    print(f"  {name:28}", *marks)
for tag, t in docs.items():
    must = sum(bool(re.search(rx, t)) for rx in MUST.values())
    bad = sum(bool(re.search(rx, t)) for rx in MUST_NOT.values())
    print(f"合计 {tag}：该写的 {must}/{len(MUST)}，混入 {bad}/{len(MUST_NOT)}")
