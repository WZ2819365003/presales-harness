#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付件内联意见提取器——把用户写在 docx 正文里的修改意见抽成台账。

为什么需要它：用户的修改意见**不一定是 Word 批注**。实测三轮，每一轮都是
直接把「（修改N:…）」打在标题或段落末尾——comments.xml 不存在、w:ins 为零、
无高亮无颜色。此前每一轮我都靠临时脚本去捞，捞法还错过一次（把 `<w:insideH>`
当成修订标记追了一轮）。捞取本身是确定性的，应当固化。

配套 `docx_to_md.py`（正文回流）构成完整闭环：
    extract_review_notes.py  取意见 → 台账
    docx_to_md.py --apply    取正文 → 草稿
两者分工明确：意见是**要执行的指令**，正文是**要保留的内容**，不能混在一起回流。

用法:
    python3 lib/scripts/extract_review_notes.py <docx>                 # 打印台账
    python3 lib/scripts/extract_review_notes.py <docx> --out <md>      # 写入台账文件
    python3 lib/scripts/extract_review_notes.py <docx> --strip <out.docx>  # 另存一份去掉意见的干净件
退出码: 0 找到意见 / 1 一条也没找到（多半是找错了文件）
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 内联意见的写法。用户三轮都写「（修改N:…）」，另兼容不带编号与中英括号/冒号的变体。
NOTE_HEAD = re.compile(r"[（(]\s*(修改|意见|批注)\s*(\d+)?\s*[:：]?\s*")


def _scan_notes(text: str):
    """按括号配对扫描意见，返回 [(编号, 意见文, 起, 止)]。

    不能用 `[^）)]*` 一把捞：意见里常含全角括号（如「改为式（4-1）」），
    正则会在第一个右括号处截断——实测把一条意见截成半句，剩下半句漏进正文
    被当成内容回流。故按嵌套深度配对，未闭合时吃到段末。
    """
    out, i = [], 0
    while True:
        m = NOTE_HEAD.search(text, i)
        if not m:
            return out
        j, depth = m.end(), 1
        while j < len(text) and depth:
            if text[j] in "（(":
                depth += 1
            elif text[j] in "）)":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append((m.group(2), text[m.end():j].strip(), m.start(), min(j + 1, len(text))))
        i = j + 1


# 标题层级判定：生成端写 "Heading1"，而 Word 另存后会把样式名改成 "1"。
# 只认 "Heading\d" 会在用户保存过的文件上丢掉全部标题结构——回流出来是一锅平铺正文。
# 实测 2026-08-19 踩到：提取器把所有意见的位置都报成"（正文段）"。
_HEAD_RE = __import__("re").compile(r"^(?:Heading|heading|标题)?\s*([1-6])$")


def heading_level(p, W):
    """返回 1~6；非标题返回 0。同时兼容 pStyle 与 outlineLvl 两种写法。"""
    st = p.find(W + "pPr/" + W + "pStyle")
    if st is not None:
        m = _HEAD_RE.match((st.get(W + "val") or "").strip())
        if m:
            return int(m.group(1))
    ol = p.find(W + "pPr/" + W + "outlineLvl")
    if ol is not None:
        try:
            return int(ol.get(W + "val")) + 1
        except (TypeError, ValueError):
            pass
    return 0


def _para_text(p) -> str:
    return "".join(n.text or "" for n in p.iter(W + "t")).strip()


def extract(docx: Path) -> list[dict]:
    root = ET.fromstring(zipfile.ZipFile(docx).read("word/document.xml"))
    out, cur_head = [], ""
    for p in root.iter(W + "p"):
        t = _para_text(p)
        if not t:
            continue
        if heading_level(p, W):
            h = t
            for _, _, a, b in reversed(_scan_notes(h)):
                h = h[:a] + h[b:]
            cur_head = h.strip()
        found = _scan_notes(t)
        if found:
            body = t
            for _, _, a, b in reversed(found):
                body = body[:a] + body[b:]
            for num, note, _, _ in found:
                out.append({"编号": num or "-", "位置": cur_head or "（正文段）",
                            "意见": note, "原段落": body.strip()})
    return out


def _ledger(docx: Path, notes: list[dict]) -> str:
    lines = [f"# 修改意见台账（自 {docx.name} 提取）", "",
             f"> 共 {len(notes)} 条。意见系用户在 docx 正文内联标注，由 "
             f"`extract_review_notes.py` 自动提取，原文照录不改写。", "",
             "| # | 位置 | 意见原文 | 状态 |", "|---|---|---|---|"]
    for n in notes:
        yj = n["意见"].replace("|", "／")
        lines.append(f"| {n['编号']} | {n['位置'][:26]} | {yj} | ☐ |")
    lines += ["", "## 各条所在段落原文", ""]
    for n in notes:
        lines += [f"### 修改{n['编号']}　〔{n['位置'][:30]}〕", "",
                  f"**意见**：{n['意见']}", "",
                  f"**所在段落**：{n['原段落'][:400] or '（标题行，无正文）'}", ""]
    return "\n".join(lines)


def _strip(src: Path, dst: Path) -> None:
    zin = zipfile.ZipFile(src)
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == "word/document.xml":
                x = data.decode()
                for _, _, a, b in reversed(_scan_notes(x)):
                    x = x[:a] + x[b:]
                data = x.encode()
            zout.writestr(it, data)


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("用法: extract_review_notes.py <docx> [--out 台账.md] [--strip 干净件.docx]")
        return 1
    docx = Path(args[0])
    if not docx.exists():
        print(f"❌ 找不到 {docx}")
        return 1

    notes = extract(docx)
    print(f"\n📝 自 {docx.name} 提取到 {len(notes)} 条内联意见")
    print("─" * 62)
    if not notes:
        print("  一条也没找到。核对三件事：")
        print("   1) 是不是打开了错的文件（版本链里同名文件多，按 mtime 与指纹核）；")
        print("   2) 意见是不是写成了 Word 批注或修订——那要走 comments.xml / w:ins；")
        print("   3) 意见的括号写法是否落在识别范围内（（修改N:…）/（意见:…）/（批注:…））。")
        return 1
    for n in notes:
        print(f"  修改{n['编号']:<3} 〔{n['位置'][:22]}〕 {n['意见'][:56]}")

    for i, a in enumerate(sys.argv):
        if a == "--out" and i + 1 < len(sys.argv):
            Path(sys.argv[i + 1]).write_text(_ledger(docx, notes), encoding="utf-8")
            print(f"\n✅ 台账 → {sys.argv[i + 1]}")
        if a == "--strip" and i + 1 < len(sys.argv):
            _strip(docx, Path(sys.argv[i + 1]))
            print(f"✅ 去意见干净件 → {sys.argv[i + 1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
