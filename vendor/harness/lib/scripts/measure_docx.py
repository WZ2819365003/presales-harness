#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
量测成品 docx 的结构基线：章节、图表密度、段落粒度、公式配对、编号合规。

用途有二：
  ① 从用户认可的成品反推契约（有实例时，实例就是唯一基准，不照外部标准）
  ② 重构后回归——重跑产出与基线比对，指标不一致即说明退化

用法:
    python3 lib/scripts/measure_docx.py <成品.docx>
    python3 lib/scripts/measure_docx.py <成品.docx> --json    # 机器可读，供回归比对
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

HAN = re.compile(r"[一-鿿]")
P_RE = re.compile(r"<w:p\b[^>]*>.*?</w:p>", re.S)
T_RE = re.compile(r"<w:t[^>]*>([^<]*)</w:t>")
TBL_RE = re.compile(r"<w:tbl>.*?</w:tbl>", re.S)
# 标题级别：docx-js 生成的 Heading N 落到 pStyle val="N"
STYLE_RE = re.compile(r'w:pStyle w:val="(\d)"')


def _text(xml_frag: str) -> str:
    return "".join(T_RE.findall(xml_frag)).strip()


def measure(path: Path) -> dict:
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")

    # ── 标题层级 ────────────────────────────────────────────
    headings: list[tuple[int, str]] = []
    for p in P_RE.findall(xml):
        m = STYLE_RE.search(p)
        t = _text(p)
        if m and t:
            headings.append((int(m.group(1)), t))

    # ── 正文段落粒度（剔除表格内文字与标题）────────────────
    body_xml = TBL_RE.sub("", xml)
    lens = []
    for p in P_RE.findall(body_xml):
        if STYLE_RE.search(p):
            continue
        n = len(HAN.findall(_text(p)))
        if n >= 15:                      # 15 字以下多为题注/过渡，不计入粒度统计
            lens.append(n)
    lens.sort()

    # ── 图表编号（按章归集）─────────────────────────────────
    flat = "".join(T_RE.findall(xml))
    figs, tbls = defaultdict(set), defaultdict(set)
    for c, n in re.findall(r"图(\d+)-(\d+)", flat):
        figs[c].add(int(n))
    for c, n in re.findall(r"表(\d+)-(\d+)", flat):
        tbls[c].add(int(n))

    # ── 表格形态 ────────────────────────────────────────────
    tables = TBL_RE.findall(xml)
    cols, rows = [], []
    for tb in tables:
        first_row = re.search(r"<w:tr\b.*?</w:tr>", tb, re.S)
        if first_row:
            cols.append(len(re.findall(r"<w:tc[ >]", first_row.group(0))))
        rows.append(len(re.findall(r"<w:tr\b", tb)))

    # ── 编号合规 ────────────────────────────────────────────
    # 二级标题应为「N.M 标题」——编号后恰一个空格
    lvl2 = [t for lv, t in headings if lv == 2]
    no_space = [t for t in lvl2 if re.match(r"^\d+(\.\d+)+[^\s]", t)]
    # 同级编号连续性
    gaps: list[str] = []
    seen: dict[str, list[int]] = defaultdict(list)
    for t in lvl2:
        m = re.match(r"^(\d+)\.(\d+)", t)
        if m:
            seen[m.group(1)].append(int(m.group(2)))
    for chap, nums in seen.items():
        nums.sort()
        missing = [n for n in range(1, max(nums) + 1) if n not in nums]
        if missing:
            gaps.append(f"{chap}.{{{','.join(map(str, missing))}}}")

    return {
        "文件": path.name,
        "规模": {
            "正文自然段": len(lens),
            "正文汉字": sum(lens),
            "段落汉字_中位": st.median(lens) if lens else 0,
            "段落汉字_四分位": [lens[len(lens) // 4], lens[len(lens) // 2], lens[3 * len(lens) // 4]] if lens else [],
            "段落汉字_最长": max(lens) if lens else 0,
            "内嵌图": len(re.findall(r"<w:drawing>", xml)),
            "表格总数": len(tables),
            "公式块": xml.count("<m:oMath>"),
        },
        "章节": [{"级": lv, "标题": t} for lv, t in headings],
        "图表密度": {
            c: {"图": len(figs.get(c, ())), "表": len(tbls.get(c, ()))}
            for c in sorted(set(figs) | set(tbls), key=int)
        },
        "表格形态": {
            "列数分布": dict(sorted(Counter(cols).items())),
            "行数中位": st.median(rows) if rows else 0,
            "行数最大": max(rows) if rows else 0,
        },
        "编号合规": {
            "二级标题数": len(lvl2),
            "编号后缺空格": len(no_space),
            "缺空格样例": no_space[:3],
            "编号空洞": gaps,
        },
    }


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__.strip())
        return 2
    path = Path(args[0])
    if not path.exists():
        print(f"❌ 文件不存在: {path}")
        return 2

    r = measure(path)
    if "--json" in sys.argv:
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return 0

    s = r["规模"]
    print(f"\n📄 {r['文件']}")
    print("─" * 58)
    print(f"正文 {s['正文自然段']} 段 / {s['正文汉字']:,} 汉字"
          f"　段长中位 {s['段落汉字_中位']:.0f}（四分位 {'/'.join(map(str, s['段落汉字_四分位']))}，最长 {s['段落汉字_最长']}）")
    # 原先按 公式数%2 判「配对」：那是测算章的形态——每个编号公式后跟一个代入行，
    # 恰好成双。但代入行只是测算章的写法要求，方法类章节的公式本就不带代入，
    # 奇数完全正常。按奇偶报警是把一类章节的体例当成了全局规则，故去掉该判定。
    print(f"内嵌图 {s['内嵌图']}　表格 {s['表格总数']}（含公式块）　公式 {s['公式块']}")

    print("\n图表密度")
    for c, d in r["图表密度"].items():
        print(f"  第{c}章　图 {d['图']:>2}　表 {d['表']:>2}")

    t = r["表格形态"]
    print(f"\n表格　列数 {t['列数分布']}　行数中位 {t['行数中位']:.0f} 最大 {t['行数最大']}")

    n = r["编号合规"]
    print("\n编号合规")
    ok = True
    if n["编号后缺空格"]:
        ok = False
        print(f"  ❌ {n['编号后缺空格']}/{n['二级标题数']} 条二级标题编号后缺空格"
              f"　例：{'、'.join(n['缺空格样例'])}")
    if n["编号空洞"]:
        ok = False
        print(f"  ❌ 编号空洞：{'、'.join(n['编号空洞'])}（删节后未重排）")
    if ok:
        print("  ✅ 编号连续且格式规范")
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
