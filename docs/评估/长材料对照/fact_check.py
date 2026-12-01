# ruff: noqa
import glob
import re
import sys

import docx

checks = {
    "-22℃ 预降温下限": r"-22\s*℃|－22|零下\s*22",
    "融霜间隔 8 小时": r"8\s*小时",
    "回收期 ≤5 年(集团)": r"5\s*年",
    "50 万元审批线": r"50\s*万",
    "回退 ≤15 分钟": r"15\s*分钟",
    "对账误差 ≤3%": r"3\s*%",
    "甲站 31 万 kWh": r"31\s*万",
    "乙站 17 万 kWh": r"17\s*万",
    "年用电 797 万": r"797",
    "峰段 1.14 元": r"1\.14",
    "谷段 0.38 元": r"0\.38",
    "私有云/本地存放": r"私有云",
    "全自动群控被否": r"群控",
    "2025 人工错峰失败": r"人工错峰",
    "冰池 40 吨": r"40\s*吨",
    "二级告警/三级告警": r"[二三]级告警",
    "2027 电价政策风险": r"2027",
    "分阶段付款": r"分阶段付款|付款节点|分期付款",
}
for tag, rid in (("A-整理", sys.argv[1]), ("B-整包原文", sys.argv[2])):
    path = glob.glob(f".runtime/projects/{rid}/交付/*.docx")[0]
    d = docx.Document(path)
    text = (
        "\n".join(p.text for p in d.paragraphs)
        + "\n"
        + "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    )
    hits = {k: len(re.findall(v, text)) for k, v in checks.items()}
    print(tag, "汉字", len(re.findall(r"[一-鿿]", text)), "表", len(d.tables))
    for k, n in hits.items():
        print(f"   {'✓' if n else '✗'} {k} ({n})")
