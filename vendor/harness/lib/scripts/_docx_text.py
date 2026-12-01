#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""docx 文本抽取的共用件。

多个出件后回扫的闸都要从 docx 里取文本（口语回扫、编号闸、指标一致性），
抽取逻辑集中在此，避免各闸各写一份正则、行为不一致。
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

P_RE = re.compile(r"<w:p\b[^>]*>.*?</w:p>", re.S)
T_RE = re.compile(r"<w:t[^>]*>([^<]*)</w:t>")
TBL_RE = re.compile(r"<w:tbl>.*?</w:tbl>", re.S)
# docx-js 写 pStyle val="Heading2"；Word 手工另存后常重映射为纯数字 "2"。两种都要认。
STYLE_RE = re.compile(r'w:pStyle w:val="(?:Heading)?(\d)"')


def document_xml(path: Path) -> str:
    return zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")


def paragraphs(xml: str, *, skip_tables: bool = False) -> list[tuple[int, str]]:
    """返回 [(标题级别, 文本)]，级别 0 表示正文段。"""
    src = TBL_RE.sub("", xml) if skip_tables else xml
    out: list[tuple[int, str]] = []
    for p in P_RE.findall(src):
        text = "".join(T_RE.findall(p)).strip()
        if not text:
            continue
        m = STYLE_RE.search(p)
        out.append((int(m.group(1)) if m else 0, text))
    return out


def headings(xml: str, level: int | None = None) -> list[tuple[int, str]]:
    hs = [(lv, t) for lv, t in paragraphs(xml) if lv > 0]
    return [h for h in hs if level is None or h[0] == level] if hs else []


def flat_text(xml: str) -> str:
    return "".join(T_RE.findall(xml))


def iter_docx(targets: list[str]) -> list[Path]:
    """把命令行给的文件/目录展开成 docx 列表，跳过 Word 锁文件与备份目录。"""
    found: list[Path] = []
    for t in targets:
        p = Path(t)
        if p.is_dir():
            found += [q for q in sorted(p.rglob("*.docx")) if not q.name.startswith("~$")]
        elif p.suffix.lower() == ".docx" and not p.name.startswith("~$"):
            found.append(p)
    return found
