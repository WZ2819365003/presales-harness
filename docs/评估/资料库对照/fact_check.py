# ruff: noqa
"""逐条查关键事实：长材料对照的 18 条 + 埋在新增长文档里的 4 条。用法：python fact_check.py <运行A> <运行B>"""

import glob
import re
import sys

import docx

sys.path.insert(0, __file__.rsplit("/", 2)[0] + "/长材料对照")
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
    # 新增：埋在长文档中段
    "新·2 号冷机 2026 年 3 月大修停机 6 天": r"大修.{0,30}6\s*天|停机\s*6\s*天",
    "新·储能舱防火间距 ≥12 米": r"12\s*米",
    "新·国产数据库（达梦/人大金仓）": r"达梦|人大金仓",
    "新·首付款 ≤30%": r"首付款.{0,20}30\s*%|30\s*%.{0,10}首付",
}
texts = {}
for tag, rid in (("A-现行", sys.argv[1]), ("B-资料库", sys.argv[2])):
    path = glob.glob(f".runtime/projects/{rid}/交付/*.docx")[0]
    d = docx.Document(path)
    body = "\n".join(p.text for p in d.paragraphs)
    body += "\n".join(c.text for t in d.tables for r in t.rows for c in r.cells)
    texts[tag] = body
total = {tag: 0 for tag in texts}
for name, rx in checks.items():
    row = []
    for tag, body in texts.items():
        hit = bool(re.search(rx, body))
        total[tag] += hit
        row.append("✔" if hit else "✘")
    print(f"{name:28}", *row)
print("合计", total, "共", len(checks))
