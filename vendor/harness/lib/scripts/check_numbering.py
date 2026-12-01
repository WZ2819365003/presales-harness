#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""编号格式与连续性闸（出件后回扫）。

为什么必须回扫 docx 而不是查草稿：实测 `generate_docx.js` 产出的标题编号空格
是完好的（`2.1 行业发展态势`），但用户手工拼装成全书后 36 条全部变成
`2.1行业发展态势`——空格丢在 Word 粘贴环节。这类劣化只有在最终件上才看得见。

检查三项：
  ① 节标题编号后须恰一个空格
  ② 同章内同级编号连续、无跳号（删节后忘记重排会留空洞）
  ③ 图表编号自 1 起连续

用法:
    python3 lib/scripts/check_numbering.py <文件或目录> [...]
退出码: 0 通过 / 2 有 ERROR
"""
from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _docx_text import document_xml, flat_text, headings, iter_docx  # noqa: E402

# 「2.1 标题」——编号后恰一个空格再接非空白
NUM_OK = re.compile(r"^\d+(?:\.\d+)+ \S")
NUM_ANY = re.compile(r"^\d+(?:\.\d+)+")


def check(path: Path) -> list[str]:
    xml = document_xml(path)
    errs: list[str] = []

    # ① 编号后空格
    numbered = [(lv, t) for lv, t in headings(xml) if NUM_ANY.match(t)]
    bad = [t for _, t in numbered if not NUM_OK.match(t)]
    if bad:
        errs.append(f"编号后缺空格 {len(bad)}/{len(numbered)} 条，例：" + "、".join(bad[:3]))

    # ② 同级编号连续性
    groups: dict[str, set[int]] = defaultdict(set)
    for _, t in numbered:
        m = re.match(r"^(\d+(?:\.\d+)*)\.(\d+)", t)
        if m:
            groups[m.group(1)].add(int(m.group(2)))
    for prefix, nums in sorted(groups.items()):
        missing = [n for n in range(1, max(nums) + 1) if n not in nums]
        if missing:
            errs.append(f"编号空洞 {prefix}.{{{','.join(map(str, missing))}}}（删节后未重排）")

    # ③ 图表编号连续性
    flat = flat_text(xml)
    for kind in ("图", "表"):
        per_chap: dict[str, set[int]] = defaultdict(set)
        for c, n in re.findall(rf"{kind}(\d+)-(\d+)", flat):
            per_chap[c].add(int(n))
        for c, nums in sorted(per_chap.items(), key=lambda kv: int(kv[0])):
            missing = [n for n in range(1, max(nums) + 1) if n not in nums]
            if missing:
                errs.append(f"{kind}编号空洞 第{c}章 缺 {kind}{c}-{{{','.join(map(str, missing))}}}")
    return errs


def main() -> int:
    targets = sys.argv[1:]
    if not targets:
        print(__doc__.strip())
        return 2
    files = iter_docx(targets)
    if not files:
        print("❌ 未找到 .docx")
        return 2

    total = 0
    for f in files:
        errs = check(f)
        if errs:
            total += len(errs)
            print(f"\n📄 {f.name}")
            for e in errs:
                print(f"  ❌ {e}")

    print()
    if total:
        print(f"编号闸：{len(files)} 个文件，发现 {total} 项问题。")
        print("编号后空格多因 Word 手工拼装时丢失，需在最终件中修正；编号空洞须重排后续小节。")
        return 2
    print(f"✅ 编号闸通过：{len(files)} 个文件，编号格式与连续性均合规。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
