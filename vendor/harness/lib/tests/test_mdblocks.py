#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""块解析器回归。五组边界全部来自实测踩过的坑，不是想象出来的。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from mdblocks import (  # noqa: E402
    Block, MdError, hard_wrapped, lead_block, parse, section_body, table_text_zh,
)


def _w(tmp_path, text: str) -> Path:
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return p


def test_short_lead_is_still_a_lead(tmp_path):
    """30 字的引子段是引子段，不是"没有引子段"。

    旧实现按"单行汉字 ≥40"归类，30 字被归成"短句"跳过，
    于是「标题之下必有引子段」把它判成完全缺失——升阻断就是批量误阻断。
    """
    blocks = parse(_w(tmp_path, "## 节\n\n这一段只有三十字上下，按旧判据会被当成短句跳过。\n"))
    lead = lead_block(blocks, 0)
    assert lead is not None and lead.kind == "正文"
    assert 20 < lead.zh < 40


def test_lead_search_stops_at_next_heading(tmp_path):
    """父节没写引子、直接跟子节时，不许把子节正文当成父节的引子。"""
    blocks = parse(_w(tmp_path, "## 父节\n\n### 子节\n\n子节的正文不该被当作父节的引子段。\n"))
    assert lead_block(blocks, 0) is None          # 父节
    assert lead_block(blocks, 1) is not None      # 子节


def test_lead_rejects_non_prose(tmp_path):
    """标题后先接图、再接子标题：图不是引子段。"""
    blocks = parse(_w(tmp_path, "## 节\n\n[IMAGE: 示意图 | 图名]\n\n### 子节\n\n正文。\n"))
    assert lead_block(blocks, 0) is None


def test_paragraph_merges_hard_wrapped_lines(tmp_path):
    """相邻非空行属同一自然段；空行才分段。"""
    blocks = parse(_w(tmp_path, "## 节\n\n第一行文字，\n第二行文字。\n\n另一段。\n"))
    prose = [b for b in blocks if b.kind == "正文"]
    assert len(prose) == 2
    assert prose[0].text == "第一行文字，第二行文字。"
    assert hard_wrapped(blocks) == [prose[0]]


def test_unclosed_fence_raises(tmp_path):
    """未闭合围栏必须报错——静默吞掉后面的正文是最难发现的一类损坏。"""
    with pytest.raises(MdError, match="未闭合"):
        parse(_w(tmp_path, "## 节\n\n```formula 4-1\nP=a+b\n\n后面这段会被吞掉。\n"))


def test_illegal_image_syntax_detected(tmp_path):
    """生成器只认 [IMAGE:] / [IMAGE_ASSET:]；Markdown 与 HTML 图片写了等于内容丢失。"""
    blocks = parse(_w(tmp_path, "## 节\n\n![图](x.png)\n\n<img src='y.png'>\n"))
    assert [b.kind for b in blocks if b.kind == "非法语法"] == ["非法语法", "非法语法"]


def test_both_image_syntaxes_are_legal(tmp_path):
    """[IMAGE:] 是占位图、[IMAGE_ASSET:] 是真实素材，两者都合法。

    修复计划 v1 曾写"只允许 [IMAGE_ASSET:]"，实测生成器同时支持，且旧项目大量用前者。
    """
    blocks = parse(_w(tmp_path, "## 节\n\n[IMAGE: 描述 | 图名]\n\n[IMAGE_ASSET: a.png | 图名]\n"))
    assert [b.kind for b in blocks if b.kind in ("图表", "非法语法")] == ["图表", "图表"]


def test_table_header_not_counted(tmp_path):
    """表格文字量只数数据行——表头是结构不是内容。"""
    blocks = parse(_w(tmp_path,
        "## 节\n\n| 维度名称 | 取值说明 |\n|---|---|\n| 甲项 | 甲项的说明文字 |\n"))
    tbl = next(b for b in blocks if b.kind == "表格")
    assert table_text_zh(tbl) == len("甲项甲项的说明文字")


def test_section_body_scope(tmp_path):
    """节的范围到下一个同级或更高级标题为止，子节算在里面。"""
    blocks = parse(_w(tmp_path, "## 甲\n\n甲的正文。\n\n### 甲一\n\n甲一的正文。\n\n## 乙\n\n乙的正文。\n"))
    body = section_body(blocks, 0)
    assert [b.kind for b in body] == ["正文", "标题", "正文"]


def test_formula_fence_recognized(tmp_path):
    blocks = parse(_w(tmp_path, "## 节\n\n```formula 4-1 | 供电保障边界\nP=a+b\nP|功率\n```\n"))
    f = next(b for b in blocks if b.kind == "公式")
    assert f.text == "formula 4-1 | 供电保障边界"


def test_real_drafts_parse_without_error():
    """九份实际草稿必须都能解析——解析器是所有块级判据的地基。"""
    root = Path(__file__).resolve().parents[2]
    drafts = sorted(root.glob("projects/*/草稿/0*.md"))
    if not drafts:
        pytest.skip("无草稿")
    for f in drafts:
        blocks = parse(f)
        assert blocks, f"{f.name} 解析为空"
        assert not [b for b in blocks if b.kind == "非法语法"], f"{f.name} 含非法图片语法"
