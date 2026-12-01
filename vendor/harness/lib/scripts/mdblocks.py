#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown 块解析器——颗粒度闸与报告体闸共用，消除两边的口径分歧。

**为什么要单独抽出来**：两个闸各自按行扫描，各自定义"什么算一段"，于是同一份草稿
在两个闸眼里结构不同。更糟的是判据本身有洞：

- 报告体闸按"单行汉字数 ≥40"决定是不是正文，**一段 30 字的引子会被归成"短句"跳过**，
  于是"标题之下必有引子段"这条检查把它判成"完全没有引子段"。
  这个洞不修就给该项升阻断，等于批量误阻断。
- 找引子段时不看作用域，**会一路找进子节的正文**——父节没写引子却判通过。
- 未闭合的 ```formula 围栏被静默吞掉，后面的正文整段消失而无人知晓。

本模块把这些统一到一处：按空行/围栏/标题/图表标记组装自然段，
标题作用域到下一个同级或更高级标题为止，围栏不闭合直接报错。

用法（库）:
    from mdblocks import parse, Block
    blocks = parse(path)            # 顺序块列表
    lead = lead_block(blocks, i)    # 第 i 个标题块的引子段（无则 None）
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
# 图表标记只认完整语法。生成器支持 [IMAGE:]（占位图）与 [IMAGE_ASSET:]（真实素材）
# 两种，旧项目大量使用前者，两者都合法；Markdown ![]() 与 <img> 生成器认不出，
# 写了等于内容静默丢失，故判为非法语法。
VISUAL = re.compile(r"^\[(IMAGE_ASSET|IMAGE|TABLE)\s*[:：]", re.I)
BAD_VISUAL = re.compile(r"^\s*(!\[[^\]]*\]\(|<img\b)", re.I)
FENCE = re.compile(r"^\s*```(.*)$")
LIST_ITEM = re.compile(r"^\s*([-*+]|\d+[.、])\s+")
QUOTE = re.compile(r"^\s*>")


class MdError(Exception):
    """源码语法错误。按闸协议属执行错误级，调用方须返 2。"""


@dataclass
class Block:
    kind: str            # 标题 / 正文 / 图表 / 表格 / 公式 / 列表 / 引用 / 非法语法
    line: int            # 1-based 起始行号
    text: str            # 正文块为合并后的整段；标题为标题文字（已剥编号）
    depth: int = 0       # 标题层级
    raw: list[str] = field(default_factory=list)

    @property
    def zh(self) -> int:
        return len(re.findall(r"[一-鿿]", self.text))


def _strip_num(t: str) -> str:
    """剥掉手写的小节编号——渲染端会自动派生，源码里本不该有。"""
    return re.sub(r"^[\d.、\s]+", "", t).strip()


def parse(path: Path | str) -> list[Block]:
    """把一份 md 解析成顺序块列表。

    正文段的定义是 **Markdown 自然段**（相邻非空行合并，空行分段），
    不是"一行"，也不按字数分类——字数是判据的事，不是解析的事。
    """
    p = Path(path)
    lines = p.read_text(encoding="utf-8").splitlines()
    out: list[Block] = []
    buf: list[str] = []
    buf_at = 0

    def flush():
        nonlocal buf, buf_at
        if buf:
            out.append(Block("正文", buf_at, "".join(x.strip() for x in buf), raw=list(buf)))
            buf = []

    i = 0
    while i < len(lines):
        raw = lines[i]
        s = raw.strip()

        if not s:
            flush()
            i += 1
            continue

        m = FENCE.match(raw)
        if m:
            flush()
            info = m.group(1).strip()
            j = i + 1
            while j < len(lines) and not FENCE.match(lines[j]):
                j += 1
            if j >= len(lines):
                raise MdError(f"{p.name}:{i + 1} 围栏 ```{info} 未闭合——"
                              "后面的正文会被静默吞掉，必须补上闭合行")
            kind = "公式" if info.lower().startswith("formula") else "代码"
            out.append(Block(kind, i + 1, info, raw=lines[i:j + 1]))
            i = j + 1
            continue

        m = HEADING.match(s)
        if m:
            flush()
            out.append(Block("标题", i + 1, _strip_num(m.group(2)), depth=len(m.group(1)),
                             raw=[raw]))
            i += 1
            continue

        if BAD_VISUAL.match(raw):
            flush()
            out.append(Block("非法语法", i + 1, s, raw=[raw]))
            i += 1
            continue

        if VISUAL.match(s):
            flush()
            out.append(Block("图表", i + 1, s, raw=[raw]))
            i += 1
            continue

        if s.startswith("|"):
            flush()
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            out.append(Block("表格", i + 1, "", raw=lines[i:j]))
            i = j
            continue

        if QUOTE.match(raw):
            flush()
            out.append(Block("引用", i + 1, s, raw=[raw]))
            i += 1
            continue

        if LIST_ITEM.match(raw):
            flush()
            out.append(Block("列表", i + 1, LIST_ITEM.sub("", raw).strip(), raw=[raw]))
            i += 1
            continue

        if not buf:
            buf_at = i + 1
        buf.append(raw)
        i += 1

    flush()
    return out


def lead_block(blocks: list[Block], idx: int) -> Block | None:
    """标题块 blocks[idx] 的引子段：本节内第一个正文自然段。

    两条边界，都是实测踩过的：
    - **遇到下一个标题即停**，不跨进子节取正文——否则父节没写引子也判通过。
    - **只接受正文自然段**，图表/公式/引用/列表都不算引子。
    """
    head = blocks[idx]
    assert head.kind == "标题"
    for b in blocks[idx + 1:]:
        if b.kind == "标题":
            return None
        if b.kind == "正文":
            return b
    return None


def section_body(blocks: list[Block], idx: int) -> list[Block]:
    """标题 blocks[idx] 名下的全部块，到下一个同级或更高级标题为止。"""
    head = blocks[idx]
    out = []
    for b in blocks[idx + 1:]:
        if b.kind == "标题" and b.depth <= head.depth:
            break
        out.append(b)
    return out


def table_text_zh(b: Block) -> int:
    """表格的正文汉字量：只数**数据行**单元格，表头不计（表头是结构不是内容）。"""
    assert b.kind == "表格"
    rows = [r for r in b.raw if r.strip().startswith("|")]
    # 第 2 行是 |---|---| 分隔线；其前为表头，其后为数据行
    sep = next((k for k, r in enumerate(rows) if re.match(r"^\|[\s:|-]+\|$", r.strip())), None)
    data = rows[sep + 1:] if sep is not None else rows
    return sum(len(re.findall(r"[一-鿿]", r)) for r in data)


def hard_wrapped(blocks: list[Block]) -> list[Block]:
    """正文自然段里有硬换行的块。

    源码方言是「正文一行即一个自然段」——生成器按源码行生成 Word 段落，
    硬换行会被拼成一段，看不出问题，但回流、字数统计与引子判定都会受影响。
    """
    return [b for b in blocks if b.kind == "正文" and len(b.raw) > 1]
