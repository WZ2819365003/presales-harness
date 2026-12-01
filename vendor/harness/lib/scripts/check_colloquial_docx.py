#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""口语闸 · docx 回扫（堵旁路）。

PostToolUse 钩子只能覆盖「经 Write/Edit 落到草稿」这一条路径。实测漏过的路径：
临时脚本直接生成 docx、用户手工拼装的全书、用户回传的批注件——它们都不经过草稿，
钩子一次也不会触发。本闸对 docx 提取文本后复用同一份词表扫描，作为最终兜底。

复用 check_colloquial.py 的词表与命中判定（load_wordlist / _matches），不另立标准。

用法:
    python3 lib/scripts/check_colloquial_docx.py <文件或目录> [...]
退出码: 0 通过 / 2 有阻断级命中
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _docx_text import document_xml, iter_docx, paragraphs  # noqa: E402
from check_colloquial import _matches, load_wordlist  # noqa: E402


def scan_docx(path: Path, rules: list[dict]) -> list[tuple[int, dict, str]]:
    """返回 [(段序号, 规则, 摘录)]。表格与标题不按正文口径判，与源码闸一致。"""
    out: list[tuple[int, dict, str]] = []
    for idx, (lvl, text) in enumerate(paragraphs(document_xml(path), skip_tables=True), 1):
        if lvl > 0:
            continue
        for rule in rules:
            for at in _matches(text, rule):
                lo = max(0, at - 12)
                hi = min(len(text), at + len(rule["词"]) + 14)
                excerpt = ("…" if lo else "") + text[lo:hi].strip() + ("…" if hi < len(text) else "")
                out.append((idx, rule, excerpt))
    return out


def main() -> int:
    targets = sys.argv[1:]
    if not targets:
        print(__doc__.strip())
        return 2
    files = iter_docx(targets)
    if not files:
        print("❌ 未找到 .docx")
        return 2

    rules = load_wordlist()
    blocking = warning = 0

    for f in files:
        hits = scan_docx(f, rules)
        if not hits:
            continue
        print(f"\n📄 {f.name}")
        for idx, rule, excerpt in hits:
            lv = rule.get("级别", "提示")
            if lv == "阻断":
                blocking += 1
            else:
                warning += 1
            print(f"  {'❌' if lv == '阻断' else '⚠️'} 第{idx}段 「{rule['词']}」（{rule['分类']}）")
            print(f"      {excerpt}")
            print(f"      ↳ 改为：{rule.get('改为', '')}")

    print()
    if blocking:
        print(f"docx 回扫：阻断 {blocking} 处，提示 {warning} 处。")
        print("交付件中不应存在阻断级口语措辞。若源草稿已通过而此处命中，"
              "说明该 docx 未经正规出件路径生成，或经手工编辑后引入。")
        return 2
    if warning:
        print(f"⚠️ docx 回扫：{len(files)} 个文件，提示 {warning} 处，无阻断级。")
        # 闸协议：提示级返 1。旧实现返 0，等于提示在总验收里完全隐形。
        return 1
    print(f"✅ docx 回扫通过：{len(files)} 个文件，未发现口语措辞。")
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
