#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OOXML（docx）解析与售前方言产物写出。

**原样迁入**自 `通用售前方案Harness/lib/scripts/docx_case_ingest.py`（sha256 前缀 0e3a500548e9，2026-10-01，计划 v2 §9.1）。
迁入规则：既有函数的输出**一个字节都不改**（K0 golden 锁定：`lib/tests/test_k1_shouqian_golden.py`）；
新能力（段落 pPr、样式继承等）只**追加**新函数/新字段，不改旧字段。
原 CLI 入口已去掉，入口统一为 `kb 入库`；售前方言产物由 `lib/export/projections/售前.py` 调本模块写出。

Word 是内容权威源；可选基线只用于生成差异报告，不会覆盖终稿内容。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import statistics
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree as ET


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"

TABLE_CAPTION = re.compile(r"^表\s*\d+(?:[-－—.]\d+)?")
FIGURE_CAPTION = re.compile(r"^图\s*\d+(?:[-－—.]\d+)?")
HAN = re.compile(r"[一-鿿]")
NUMBER = re.compile(r"(?<![\d.])[-−]?\d[\d,]*(?:\.\d+)?")
FORMULA_HEAD = re.compile(r"^[A-Za-zCQR][₀-₉0-9]*\s*=")


def _attr(element: ET.Element | None, name: str, default: Any = None) -> Any:
    return element.get(W + name, default) if element is not None else default


def _text(element: ET.Element) -> str:
    chunks: list[str] = []
    def visit(node: ET.Element) -> None:
        if node.tag in {W + "del", W + "moveFrom"}:
            return
        if node.tag in {W + "t", M + "t"} and node.text:
            chunks.append(node.text)
        elif node.tag == W + "tab":
            chunks.append("\t")
        elif node.tag in {W + "br", W + "cr"}:
            chunks.append("\n")
        for child in node:
            visit(child)

    visit(element)
    return "".join(chunks).strip()


def _safe_number(value: str) -> float | None:
    match = NUMBER.search(value.replace("−", "-"))
    if not match:
        return None
    try:
        return float(match.group().replace(",", ""))
    except ValueError:
        return None


def _quantiles(values: list[int]) -> dict[str, float]:
    if not values:
        return {"min": 0, "q1": 0, "median": 0, "q3": 0, "max": 0}
    ordered = sorted(values)
    return {
        "min": ordered[0],
        "q1": ordered[len(ordered) // 4],
        "median": statistics.median(ordered),
        "q3": ordered[(len(ordered) * 3) // 4],
        "max": ordered[-1],
    }


def _parse_styles(xml: bytes | None) -> dict[str, Any]:
    result: dict[str, Any] = {"defaults": {}, "paragraph_styles": {}}
    if not xml:
        return result
    root = ET.fromstring(xml)
    default_rpr = root.find(f"./{W}docDefaults/{W}rPrDefault/{W}rPr")
    if default_rpr is not None:
        fonts = default_rpr.find(W + "rFonts")
        size = default_rpr.find(W + "sz")
        result["defaults"] = {
            "ascii_font": _attr(fonts, "ascii"),
            "east_asia_font": _attr(fonts, "eastAsia"),
            "size_half_points": int(_attr(size, "val", 0) or 0),
        }
    for style in root.findall(W + "style"):
        if _attr(style, "type") != "paragraph":
            continue
        style_id = _attr(style, "styleId", "")
        ppr = style.find(W + "pPr")
        rpr = style.find(W + "rPr")
        name = style.find(W + "name")
        outline = ppr.find(W + "outlineLvl") if ppr is not None else None
        fonts = rpr.find(W + "rFonts") if rpr is not None else None
        size = rpr.find(W + "sz") if rpr is not None else None
        result["paragraph_styles"][style_id] = {
            "name": _attr(name, "val", style_id),
            "outline_level": int(_attr(outline, "val")) if outline is not None else None,
            "ascii_font": _attr(fonts, "ascii"),
            "east_asia_font": _attr(fonts, "eastAsia"),
            "size_half_points": int(_attr(size, "val", 0) or 0),
            "bold": rpr is not None and rpr.find(W + "b") is not None,
            "italic": rpr is not None and rpr.find(W + "i") is not None,
        }
    return result


HEADING_MAX_CHARS = 80
CN_CHAPTER_RE = re.compile(r"^[一二三四五六七八九十百]+\s*[、．.]")
CN_CHAPTER_ALT_RE = re.compile(r"^第[一二三四五六七八九十百千零〇\d]+[章篇]")
ARABIC_HEAD_RE = re.compile(r"^(\d+(?:\.\d+)+)(?![\d.])")
HEADING_STYLE_NAME_RE = re.compile(r"(?:heading|标题)\s*([1-9])", re.I)
HEADING_STYLE_NAME_ANY_RE = re.compile(r"heading|标题", re.I)
HEADING_STYLE_ID_RE = re.compile(r"^(?:heading|标题)?[-_ ]?([1-9])$", re.I)


def _numbered_level(text: str) -> int | None:
    """编号标题的层级只由编号本身决定：`一、`=1，`1.1`=2，`3.2.1`=3。

    真实终稿里作者常把 Word 标题样式套错——某市 V4 把「heading 1」样式套在 `4.1 总体设计`
    这样的二级标题上，也把它套在无编号的章标题上。所以只要编号可读就以编号为准，
    Word 样式退化为「无编号标题」的兜底判据。
    编号必须至少含一个小数点（或是中文章序），避免把「2015年……」这类正文首句误判成标题。
    """
    if not text or len(text) > HEADING_MAX_CHARS:
        return None
    if CN_CHAPTER_RE.match(text) or CN_CHAPTER_ALT_RE.match(text):
        return 1
    match = ARABIC_HEAD_RE.match(text)
    if match:
        return min(match.group(1).count(".") + 1, 6)
    return None


def _style_level(style_id: str, styles: dict[str, Any]) -> tuple[int | None, bool]:
    """按 Word 样式判层级。返回 (层级, 该样式是否是标题样式)。

    优先 `w:outlineLvl`（Word 自己的层级真源），其次样式名里的数字；
    样式在 styles.xml 里没有定义时才退回 styleId 的形态。
    """
    definition = styles.get("paragraph_styles", {}).get(style_id)
    if definition is not None:
        outline = definition.get("outline_level")
        name = definition.get("name") or ""
        if outline is not None:
            return min(int(outline) + 1, 9), True
        name_match = HEADING_STYLE_NAME_RE.search(name)
        if name_match:
            return int(name_match.group(1)), True
        return None, bool(HEADING_STYLE_NAME_ANY_RE.search(name))
    match = HEADING_STYLE_ID_RE.match(style_id or "")
    if match:
        return int(match.group(1)), True
    return None, False


def _classify_heading(
    paragraph: ET.Element,
    text: str,
    styles: dict[str, Any],
    last_numbered_level: int = 0,
) -> tuple[int, str]:
    """判定一个段落是不是标题、是几级、依据是什么。

    返回 (层级, 依据)，依据取值 numbering / style / inferred / ""（非标题）。
    """
    if not text:
        return 0, ""
    pstyle = paragraph.find(f"./{W}pPr/{W}pStyle")
    style_id = _attr(pstyle, "val", "")
    numbered = _numbered_level(text)
    if numbered:
        return numbered, "numbering"
    level, is_heading_style = _style_level(style_id, styles)
    if level:
        return level, "style"
    if is_heading_style:
        return (last_numbered_level or 1), "inferred"
    return 0, ""


def _heading_level(paragraph: ET.Element, text: str, styles: dict[str, Any]) -> int:
    return _classify_heading(paragraph, text, styles)[0]


def _relationships(xml: bytes | None) -> dict[str, str]:
    if not xml:
        return {}
    root = ET.fromstring(xml)
    return {
        rel.get("Id", ""): rel.get("Target", "")
        for rel in root.findall(PR + "Relationship")
        if rel.get("Id") and rel.get("Target")
    }


def _table_rows(table: ET.Element) -> list[list[str]]:
    rows: list[list[str]] = []
    for tr in table.findall(W + "tr"):
        rows.append([_text(tc) for tc in tr.findall(W + "tc")])
    return rows


def _table_kind(table: ET.Element, rows: list[list[str]]) -> str:
    flat = "".join(cell for row in rows for cell in row)
    if table.find(f".//{M}oMath") is not None or FORMULA_HEAD.match(flat):
        return "formula"
    return "data"


def _page_setup(body: ET.Element) -> dict[str, int | str | None]:
    sect = body.find(W + "sectPr")
    if sect is None:
        sect = body.find(f".//{W}sectPr")
    if sect is None:
        return {}
    size = sect.find(W + "pgSz")
    margin = sect.find(W + "pgMar")
    return {
        "width_twips": int(_attr(size, "w", 0) or 0),
        "height_twips": int(_attr(size, "h", 0) or 0),
        "orientation": _attr(size, "orient"),
        "margin_top_twips": int(_attr(margin, "top", 0) or 0),
        "margin_right_twips": int(_attr(margin, "right", 0) or 0),
        "margin_bottom_twips": int(_attr(margin, "bottom", 0) or 0),
        "margin_left_twips": int(_attr(margin, "left", 0) or 0),
    }


def _density_key(section_path: list[str]) -> str:
    """密度桶名：取 section_path 的前两层（章 > 二级节）。"""
    if not section_path:
        return "未分章"
    return " > ".join(section_path[:2])


def _outline_tree(headings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    roots: list[dict[str, Any]] = []
    stack: list[dict[str, Any]] = []
    for heading in headings:
        node = {"id": heading["id"], "level": heading["level"], "text": heading["text"], "children": []}
        while stack and stack[-1]["level"] >= node["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(node)
        else:
            roots.append(node)
        stack.append(node)
    return roots


def parse_docx(path: Path | str) -> dict[str, Any]:
    """解析 DOCX 为统一文档模型，保留主文档阅读顺序。"""
    source = Path(path).resolve()
    if not source.is_file() or source.suffix.lower() != ".docx":
        raise FileNotFoundError(f"DOCX 不存在: {source}")
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        document_xml = archive.read("word/document.xml")
        styles = _parse_styles(archive.read("word/styles.xml") if "word/styles.xml" in names else None)
        rels = _relationships(archive.read("word/_rels/document.xml.rels") if "word/_rels/document.xml.rels" in names else None)
        media = {name: archive.read(name) for name in names if name.startswith("word/media/") and not name.endswith("/")}

    root = ET.fromstring(document_xml)
    revisions = {
        "insertions": len(root.findall(f".//{W}ins")),
        "deletions": len(root.findall(f".//{W}del")),
        "moves_from": len(root.findall(f".//{W}moveFrom")),
        "moves_to": len(root.findall(f".//{W}moveTo")),
    }
    body = root.find(W + "body")
    if body is None:
        raise ValueError("DOCX 缺少 word/document.xml 的 w:body")

    blocks: list[dict[str, Any]] = []
    headings: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    figures: list[dict[str, Any]] = []
    section_stack: list[str] = []
    style_counts: Counter[str] = Counter()
    last_numbered_level = 0
    heading_sources: Counter[str] = Counter()
    unnumbered_headings: list[dict[str, Any]] = []
    heading_level_warnings: list[dict[str, Any]] = []

    for element in body:
        if element.tag == W + "p":
            text = _text(element)
            pstyle = element.find(f"./{W}pPr/{W}pStyle")
            style_id = _attr(pstyle, "val", "")
            style_counts[style_id or "(direct)"] += 1
            level, level_source = _classify_heading(element, text, styles, last_numbered_level)
            if level:
                heading_sources[level_source] += 1
                if level_source == "numbering":
                    last_numbered_level = level
                else:
                    record = {"text": text, "level": level, "style_id": style_id, "source": level_source}
                    unnumbered_headings.append(record)
                    if level_source == "inferred":
                        heading_level_warnings.append(record)
                # section_path 用栈维护：同级编号互为兄弟（1.1 与 1.2 平级），
                # 跳级时补占位，避免子节的路径少一层导致密度桶归错。
                section_stack = section_stack[: level - 1]
                while len(section_stack) < level - 1:
                    section_stack.append("（无标题层）")
                section_stack.append(text)
            image_ids = [node.get(R + "embed", "") for node in element.findall(f".//{A}blip") if node.get(R + "embed")]
            if not text and not image_ids:
                continue
            block_id = f"p-{len(blocks) + 1:04d}"
            num_pr = element.find(f"./{W}pPr/{W}numPr")
            block = {
                "id": block_id,
                "type": "heading" if level else "paragraph",
                "text": text,
                "style_id": style_id,
                "heading_level": level,
                "section_path": list(section_stack),
                "list": num_pr is not None,
                "image_relationship_ids": image_ids,
                "has_formula": element.find(f".//{M}oMath") is not None,
            }
            blocks.append(block)
            if level:
                headings.append({"id": block_id, "level": level, "text": text, "level_source": level_source})
            for rid in image_ids:
                target = rels.get(rid, "")
                normalized = str(PurePosixPath("word") / target) if target else ""
                normalized = str(PurePosixPath(normalized))
                while normalized.startswith("word/../"):
                    normalized = normalized[8:]
                filename = PurePosixPath(target).name or f"figure-{len(figures) + 1:03d}.bin"
                figures.append({
                    "id": f"figure-{len(figures) + 1:03d}",
                    "block_id": block_id,
                    "relationship_id": rid,
                    "source_target": target,
                    "media_key": normalized,
                    "filename": filename,
                    "caption": "",
                    "section_path": list(section_stack),
                })
        elif element.tag == W + "tbl":
            rows = _table_rows(element)
            previous = blocks[-1]["text"] if blocks and blocks[-1]["type"] == "paragraph" else ""
            caption = previous if TABLE_CAPTION.match(previous) else ""
            block_id = f"table-{len(tables) + 1:03d}"
            table = {
                "id": block_id,
                "caption": caption,
                "kind": _table_kind(element, rows),
                "section_path": list(section_stack),
                "row_count": len(rows),
                "column_count": max((len(row) for row in rows), default=0),
                "rows": rows,
            }
            tables.append(table)
            blocks.append({
                "id": block_id,
                "type": "table",
                "table_id": block_id,
                "caption": caption,
                "kind": table["kind"],
                "section_path": list(section_stack),
            })

    block_positions = {block["id"]: index for index, block in enumerate(blocks)}
    for figure in figures:
        pos = block_positions[figure["block_id"]]
        candidates = blocks[pos + 1 : pos + 3] + blocks[max(0, pos - 2) : pos]
        for candidate in candidates:
            if candidate.get("type") == "paragraph" and FIGURE_CAPTION.match(candidate.get("text", "")):
                figure["caption"] = candidate["text"]
                break

    paragraphs = [block for block in blocks if block["type"] == "paragraph" and block["text"]]
    paragraph_lengths = [len(HAN.findall(block["text"])) for block in paragraphs if len(HAN.findall(block["text"])) >= 15]
    # 密度按「二级节」分桶：section_path 前两层拼成桶名。
    # 只落在一级标题下（还没进二级节）的内容自成一桶，标题前的内容归「未分章」，
    # 因此每篇的桶内合计必然等于全文合计——这是逐节密度可用的前提。
    density: dict[str, dict[str, int]] = defaultdict(lambda: {"paragraphs": 0, "tables": 0, "figures": 0})
    chapter_density: dict[str, dict[str, int]] = defaultdict(lambda: {"paragraphs": 0, "tables": 0, "figures": 0})
    for kind, items in (("paragraphs", paragraphs), ("tables", tables), ("figures", figures)):
        for item in items:
            path = item.get("section_path") or []
            density[_density_key(path)][kind] += 1
            chapter_density[path[0] if path else "未分章"][kind] += 1

    return {
        "source": {
            "path": str(source),
            "filename": source.name,
            "size_bytes": source.stat().st_size,
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        },
        "blocks": blocks,
        "headings": headings,
        "outline": _outline_tree(headings),
        "tables": tables,
        "figures": figures,
        "styles": {**styles, "usage": dict(style_counts)},
        "page_setup": _page_setup(body),
        "revisions": revisions,
        "statistics": {
            "blocks": len(blocks),
            "body_paragraphs": len(paragraphs),
            "body_han_characters": sum(paragraph_lengths),
            "paragraph_han_length": _quantiles(paragraph_lengths),
            "headings": len(headings),
            "tables": len(tables),
            "data_tables": sum(table["kind"] == "data" for table in tables),
            "formula_tables": sum(table["kind"] == "formula" for table in tables),
            "figures": len(figures),
            "heading_level_counts": {str(level): count for level, count in sorted(Counter(h["level"] for h in headings).items())},
            "heading_level_sources": dict(heading_sources),
            "unnumbered_headings": unnumbered_headings,
            "section_density": dict(density),
            "chapter_density": dict(chapter_density),
        },
        "heading_level_warnings": heading_level_warnings,
        "_media": media,
    }


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", "<br>").strip()


def _table_markdown(table: dict[str, Any]) -> str:
    rows = table["rows"]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    padded = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(_escape_cell(cell) for cell in padded[0]) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    lines.extend("| " + " | ".join(_escape_cell(cell) for cell in row) + " |" for row in padded[1:])
    return "\n".join(lines)


def document_to_markdown(document: dict[str, Any]) -> str:
    tables = {table["id"]: table for table in document["tables"]}
    figures_by_block: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for figure in document["figures"]:
        figures_by_block[figure["block_id"]].append(figure)
    lines: list[str] = []
    for block in document["blocks"]:
        if block["type"] == "heading":
            lines.append("#" * block["heading_level"] + " " + block["text"])
        elif block["type"] == "table":
            lines.append(_table_markdown(tables[block["table_id"]]))
        else:
            if block["text"]:
                prefix = "- " if block.get("list") else ""
                lines.append(prefix + block["text"])
            for figure in figures_by_block.get(block["id"], []):
                alt = figure["caption"] or figure["filename"]
                lines.append(f"![{alt}](media/{figure['filename']})")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build_writing_profile(document: dict[str, Any]) -> dict[str, Any]:
    paragraphs = [block for block in document["blocks"] if block["type"] == "paragraph" and len(block["text"]) >= 20]
    markers = ["本项目", "本方案", "通过", "因此", "基于", "由此", "形成", "实现", "确保", "建议", "测算显示"]
    marker_counts = {marker: sum(block["text"].count(marker) for block in paragraphs) for marker in markers}
    patterns = {
        "总述与范围": re.compile(r"^(本项目|本方案|本章|总体而言)"),
        "结论先行": re.compile(r"^(测算显示|由此|因此|可见|综上|其一|第一|一是)"),
        "机制解释": re.compile(r"(原因在于|其作用是|反映|意味着|取决于|依据在于)"),
        "实施建议": re.compile(r"^(建议|为确保|实施时|建设过程中)"),
    }
    samples: list[dict[str, Any]] = []
    for label, pattern in patterns.items():
        for block in paragraphs:
            if pattern.search(block["text"]):
                samples.append({"category": label, "block_id": block["id"], "section_path": block["section_path"], "text": block["text"]})
                break
    sentence_counts = [len(re.findall(r"[。！？；]", block["text"])) or 1 for block in paragraphs]
    return {
        "paragraph_count": len(paragraphs),
        "average_sentences_per_paragraph": round(statistics.mean(sentence_counts), 2) if sentence_counts else 0,
        "formal_marker_counts": marker_counts,
        "organization_patterns": dict(Counter(sample["category"] for sample in samples)),
        "samples": samples,
        "reuse_rule": "样例仅用于学习结构与书面表达；项目名称、规模、参数和收益数字不得跨项目复用。",
    }


def _role_ref(table: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": table["id"],
        "caption": table["caption"],
        "section_path": table["section_path"],
        "row_count": table["row_count"],
        "column_count": table["column_count"],
    }


def _find_table_value(table: dict[str, Any], labels: tuple[str, ...]) -> tuple[float, str] | None:
    for row in table["rows"]:
        label = "".join(row)
        if any(token in label for token in labels):
            for cell in row[1:]:
                value = _safe_number(cell)
                if value is not None:
                    return value, " | ".join(row)
    return None


def _find_scope_pair(table: dict[str, Any], labels: tuple[str, ...]) -> tuple[float, float, str] | None:
    """读取“总收益口径、增量收益口径”两列，忽略行中的空白和单位列。"""
    for row in table["rows"]:
        label = row[0].strip() if row else ""
        if not any(token in label for token in labels):
            continue
        values = [value for cell in row[1:] if (value := _safe_number(cell)) is not None]
        if len(values) >= 2:
            return values[-2], values[-1], " | ".join(row)
    return None


def _metric(value: float, unit: str, evidence: str, source_id: str, source_label: str = "") -> dict[str, Any]:
    result = {"value": value, "unit": unit, "evidence": evidence, "source_id": source_id}
    if source_label:
        result["source_label"] = source_label
    return result


def _scoped_paragraph_metric(
    paragraphs: list[dict[str, Any]], marker: str, pattern: str, unit: str
) -> dict[str, Any] | None:
    candidates: list[tuple[int, int, float, str, str]] = []
    boundaries = ("总收益口径", "增量收益口径")
    order = 0
    for block in paragraphs:
        text = block["text"]
        for marker_match in re.finditer(re.escape(marker), text):
            start = marker_match.start()
            ends = [
                position
                for boundary in boundaries
                if boundary != marker
                for position in [text.find(boundary, marker_match.end())]
                if position >= 0
            ]
            segment = text[start : min(ends) if ends else len(text)]
            for value_match in re.finditer(pattern, segment):
                raw = value_match.group(1).replace(",", "")
                precision = len(raw.partition(".")[2])
                candidates.append((precision, -order, float(raw), segment, block["id"]))
                order += 1
    if not candidates:
        return None
    _, _, value, evidence, source_id = max(candidates, key=lambda item: (item[0], item[1]))
    return _metric(value, unit, evidence, source_id)


def extract_cost_benefit_structure(document: dict[str, Any]) -> dict[str, Any]:
    headings = document["headings"]
    chapter = next((heading for heading in headings if re.search(r"成本.{0,3}收益|收益.{0,3}测算|投资.{0,3}收益", heading["text"])), None)
    if not chapter:
        return {"detected": False, "reason": "未识别成本收益测算章节", "roles": {}, "key_metrics": {}}
    chapter_title = chapter["text"]
    chapter_tables = [table for table in document["tables"] if table["section_path"] and table["section_path"][0] == chapter_title]
    chapter_paragraphs = [
        block for block in document["blocks"]
        if block.get("section_path") and block["section_path"][0] == chapter_title and block["type"] == "paragraph"
    ]
    roles: dict[str, list[dict[str, Any]]] = {
        "resource_tables": [], "parameter_tables": [], "investment_tables": [], "revenue_tables": [],
        "operating_cost_tables": [], "cashflow_tables": [], "formula_tables": [], "other_tables": [],
    }
    for table in chapter_tables:
        head = "".join(table["rows"][0]) if table["rows"] else ""
        signal = table["caption"] + head
        if table["kind"] == "formula":
            role = "formula_tables"
        elif "现金流" in signal or ("年度净现金流" in head and "累计净现金流" in head):
            role = "cashflow_tables"
        elif "投资明细" in signal or ("预算项目" in head and "金额" in head):
            role = "investment_tables"
        elif "运营支出" in signal or "运营成本" in signal:
            role = "operating_cost_tables"
        elif "资源" in signal:
            role = "resource_tables"
        elif "参数" in signal or ("取值" in head and "来源" in head):
            role = "parameter_tables"
        elif "收益" in signal:
            role = "revenue_tables"
        else:
            role = "other_tables"
        roles[role].append(_role_ref(table))

    key_metrics: dict[str, dict[str, Any]] = {}
    investment_table_ids = {item["id"] for item in roles["investment_tables"]}
    for table in chapter_tables:
        if table["id"] not in investment_table_ids:
            continue
        checks = {
            "platform_capex": ("综合能源管理平台开发", "平台开发投资"),
            "incremental_investment": ("增量收益口径投资合计", "新增项目口径投资合计", "增量投资合计"),
            "total_investment": ("总收益口径投资合计", "投资计划口径投资合计", "总投资合计"),
        }
        for key, labels in checks.items():
            found = _find_table_value(table, labels)
            if found:
                key_metrics[key] = _metric(found[0], "万元", found[1], table["id"])

    scope_metrics: dict[str, dict[str, Any]] = {
        "total": {"label": "总收益口径"},
        "incremental": {"label": "增量收益口径"},
    }
    investment_keys = {"total": "total_investment", "incremental": "incremental_investment"}
    for scope, key in investment_keys.items():
        if key in key_metrics:
            scope_metrics[scope]["investment"] = key_metrics[key]

    row_metrics = {
        "annual_revenue": (("年收益合计",), "万元/年"),
        "annual_opex": (("年运营支出合计",), "万元/年"),
        "annual_net_income": (("年净收益",), "万元/年"),
        "payback_period": (("静态投资回收期", "投资回报率"), "年"),
    }
    for table in chapter_tables:
        if table["kind"] != "data":
            continue
        for field, (labels, unit) in row_metrics.items():
            pair = _find_scope_pair(table, labels)
            if not pair:
                continue
            total, incremental, evidence = pair
            for scope, value in (("total", total), ("incremental", incremental)):
                scope_metrics[scope].setdefault(
                    field, _metric(value, unit, evidence, table["id"], table["rows"][0][0] if table["rows"] else "")
                )

    for scope, marker in (("incremental", "增量收益口径"), ("total", "总收益口径")):
        payback = _scoped_paragraph_metric(
            chapter_paragraphs, marker, r"静态投资回收期\s*([\d.]+)\s*年", "年"
        )
        npv = _scoped_paragraph_metric(
            chapter_paragraphs, marker, r"净现值(?:（NPV）)?(?:为)?正\s*([\d,.]+)\s*万元", "万元"
        )
        if payback:
            scope_metrics[scope]["payback_period"] = payback
        if npv:
            scope_metrics[scope]["npv"] = npv

    if "payback_period" in scope_metrics["incremental"]:
        key_metrics["payback_period"] = scope_metrics["incremental"]["payback_period"]
    if "npv" in scope_metrics["incremental"]:
        key_metrics["npv"] = scope_metrics["incremental"]["npv"]
    if "payback_period" in scope_metrics["total"]:
        key_metrics["total_payback_period"] = scope_metrics["total"]["payback_period"]
    if "npv" in scope_metrics["total"]:
        key_metrics["total_npv"] = scope_metrics["total"]["npv"]

    formula_refs = roles["formula_tables"]
    formula_pairs: list[dict[str, Any]] = []
    for index in range(0, len(formula_refs), 2):
        first = formula_refs[index]
        second = formula_refs[index + 1] if index + 1 < len(formula_refs) else None
        source_table = next(table for table in chapter_tables if table["id"] == first["id"])
        flat = " ".join(cell for row in source_table["rows"] for cell in row)
        equation = re.search(r"式\s*[（(]?([\d]+[-－—.]\d+)", flat)
        formula_pairs.append({
            "section_path": first["section_path"],
            "equation_no": equation.group(1) if equation else f"6-{index // 2 + 1}",
            "symbolic_table_id": first["id"],
            "substitution_table_id": second["id"] if second else None,
        })

    sections = [heading for heading in headings if heading["text"] == chapter_title or heading["text"].startswith("6.")]
    chapter_figures = [
        figure for figure in document["figures"]
        if figure["section_path"] and figure["section_path"][0] == chapter_title
    ]
    return {
        "detected": True,
        "chapter": chapter_title,
        "sections": sections,
        "roles": roles,
        "key_metrics": key_metrics,
        "scope_metrics": scope_metrics,
        "formula_pairs": formula_pairs,
        "chapter_statistics": {
            "data_tables": sum(table["kind"] == "data" for table in chapter_tables),
            "formula_tables": len(formula_refs),
            "formula_pairs": len(formula_pairs),
            "figures": len(chapter_figures),
        },
        "chain": [
            "测算口径与依据", "资源与参数", "建设投资", "分项收益", "运营成本与年净收益", "现金流与投资回收", "效益分析"
        ],
    }


def _baseline_text(path: Path) -> tuple[str, list[str], list[str]]:
    if path.is_dir():
        files = sorted(path.rglob("*.md"))
        if not files:
            raise FileNotFoundError(f"基线目录中没有 Markdown 文件: {path}")
        latest: dict[str, tuple[int, Path]] = {}
        for file in files:
            match = re.match(r"^(\d+)_?(.*)$", file.stem)
            number = int(match.group(1)) if match else -1
            topic = match.group(2) if match and match.group(2) else file.stem
            if topic not in latest or number > latest[topic][0]:
                latest[topic] = (number, file)
        if "摘要" in latest:
            latest = {topic: item for topic, item in latest.items() if topic == "摘要" or "管理层摘要" not in topic}
        selected = sorted(latest.items(), key=lambda item: item[1][1])
        files = [item[1][1] for item in selected]
        chunks = [file.read_text(encoding="utf-8") for file in files]
        text = "\n\n".join(chunks)
        headings = [topic for topic, _ in selected]
        headings.extend(
            line.lstrip("# ").strip()
            for chunk in chunks for line in chunk.splitlines()
            if line.startswith("#")
        )
        return text, headings, [str(file.resolve()) for file in files]
    if path.suffix.lower() == ".docx":
        doc = parse_docx(path)
        text = "\n".join(block.get("text", "") for block in doc["blocks"] if block["type"] != "table")
        headings = [heading["text"] for heading in doc["headings"]]
        return text, headings, [str(path.resolve())]
    text = path.read_text(encoding="utf-8")
    headings = [line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")]
    return text, headings, [str(path.resolve())]


def _metric_from_text(text: str, metric: str) -> str | None:
    text = text.replace("**", "").replace("__", "")
    patterns = {
        "payback_period": [r"增量收益口径[^。\n]{0,160}?静态投资回收期[^\d]{0,12}([\d.]+)\s*年", r"(?:静态投资)?回收期[^\d]{0,12}([\d.]+)\s*年"],
        "total_payback_period": [r"总收益口径[^。\n]{0,160}?静态投资回收期[^\d]{0,12}([\d.]+)\s*年"],
        "platform_capex": [r"综合能源管理平台开发[^\d\n]{0,24}([\d,.]+)", r"平台(?:开发)?投资[^\d]{0,8}([\d,.]+)\s*万元"],
        "incremental_investment": [r"增量收益口径投资合计[^\d\n]{0,24}([\d,.]+)", r"(?:新增建设|增量(?:收益口径)?).*?投资[^\d]{0,10}([\d,.]+)\s*万元"],
        "total_investment": [r"总收益口径投资合计[^\d\n]{0,24}([\d,.]+)", r"(?:园区综合能源体系)?总投资(?:估算)?[^\d]{0,8}([\d,.]+)\s*万元"],
        "npv": [r"增量收益口径[^。\n]{0,220}?净现值(?:（NPV）)?(?:为)?正\s*([\d,.]+)\s*万元"],
        "total_npv": [r"总收益口径[^。\n]{0,220}?净现值(?:（NPV）)?(?:为)?正\s*([\d,.]+)\s*万元"],
    }
    for pattern in patterns[metric]:
        matches = re.findall(pattern, text)
        if matches:
            normalized = [value.replace(",", "") for value in matches]
            return max(enumerate(normalized), key=lambda item: (len(item[1].partition(".")[2]), item[0]))[1]
    return None


def compare_baseline(document: dict[str, Any], baseline: Path | str) -> dict[str, Any]:
    baseline_path = Path(baseline).resolve()
    before_text, before_headings, baseline_files = _baseline_text(baseline_path)
    after_text = "\n".join(
        block.get("text", "") for block in document["blocks"] if block["type"] != "table"
    ) + "\n" + "\n".join(" | ".join(row) for table in document["tables"] for row in table["rows"])
    after_headings = [heading["text"] for heading in document["headings"]]
    cost = extract_cost_benefit_structure(document)
    numeric_changes: list[dict[str, str]] = []
    labels = {
        "payback_period": "静态投资回收期",
        "total_payback_period": "总收益口径静态投资回收期",
        "platform_capex": "平台开发投资",
        "incremental_investment": "增量投资",
        "total_investment": "总投资",
        "npv": "增量收益口径净现值",
        "total_npv": "总收益口径净现值",
    }
    for metric, label in labels.items():
        before = _metric_from_text(before_text, metric)
        after_value = cost.get("key_metrics", {}).get(metric, {}).get("value")
        after = f"{after_value:.2f}" if isinstance(after_value, (int, float)) else _metric_from_text(after_text, metric)
        if before and after and float(before) != float(after):
            numeric_changes.append({"field": metric, "label": label, "before": before, "after": after})

    def normalized_heading(value: str) -> str:
        return re.sub(r"^[一二三四五六七八九十]+、|^\d+(?:\.\d+)*\s*", "", value).replace(" ", "")

    before_map = {normalized_heading(value): value for value in before_headings}
    after_map = {normalized_heading(value): value for value in after_headings}
    return {
        "baseline": str(baseline_path),
        "baseline_files": baseline_files,
        "headings_added": [after_map[key] for key in after_map.keys() - before_map.keys()],
        "headings_removed": [before_map[key] for key in before_map.keys() - after_map.keys()],
        "numeric_changes": numeric_changes,
        "note": "差异只用于说明终稿相对基线的变化；资源内容始终取最终版 Word。",
    }


def build_quality_report(document: dict[str, Any], cost: dict[str, Any] | None = None) -> dict[str, Any]:
    cost = cost or extract_cost_benefit_structure(document)
    issues: list[dict[str, Any]] = []
    text = "\n".join(block.get("text", "") for block in document["blocks"] if block["type"] != "table")
    exact = cost.get("key_metrics", {}).get("incremental_investment", {}).get("value")
    intro_values = [float(value.replace(",", "")) for value in re.findall(r"新增建设投资(?:估算)?\s*([\d,.]+)\s*万元", text)]
    if exact is not None and any(abs(value - exact) > 0.51 for value in intro_values):
        issues.append({
            "severity": "warning",
            "code": "investment_value_conflict",
            "message": "新增建设投资在引言与投资明细表中不一致。",
            "values": {"prose": intro_values, "investment_table": exact},
        })
    total_exact = cost.get("key_metrics", {}).get("total_investment", {}).get("value")
    total_intro = [float(value.replace(",", "")) for value in re.findall(r"(?:园区综合能源体系)?总投资(?:估算)?\s*([\d,.]+)\s*万元", text)]
    conflicting_total = [value for value in total_intro if total_exact is not None and abs(value - total_exact) > 0.51]
    if total_exact is not None and conflicting_total:
        issues.append({
            "severity": "warning",
            "code": "total_investment_value_conflict",
            "message": "总投资在引言与投资明细表中不一致。",
            "values": {"prose": conflicting_total, "investment_table": total_exact},
        })
    term_unit_mismatches = []
    for table in document["tables"]:
        for row in table["rows"]:
            if row and "率" in row[0] and any("年" in cell for cell in row[1:]):
                term_unit_mismatches.append({"table_id": table["id"], "caption": table["caption"], "row": row})
    if term_unit_mismatches:
        issues.append({
            "severity": "warning",
            "code": "metric_term_unit_mismatch",
            "message": "指标名称使用“率”，但取值单位为“年”；应核对是否应为投资回收期。",
            "locations": term_unit_mismatches,
        })
    revisions = document.get("revisions", {})
    if any(revisions.values()):
        issues.append({
            "severity": "warning",
            "code": "tracked_changes_present",
            "message": "Word 中存在未接受的修订；原文按最终显示口径保留插入、排除删除。",
            "counts": revisions,
        })
    missing_media = [figure["filename"] for figure in document["figures"] if figure["media_key"] not in document.get("_media", {})]
    if missing_media:
        issues.append({"severity": "error", "code": "missing_media", "message": "图片关系未找到媒体文件。", "files": missing_media})
    inferred_headings = document.get("heading_level_warnings") or []
    if inferred_headings:
        issues.append({
            "severity": "warning",
            "code": "unnumbered_heading_level_inferred",
            "message": "存在既无编号、Word 样式也判不出层级的标题，层级按上一个编号标题的同级推断，请人工核对。",
            "headings": [{"text": item["text"], "level": item["level"], "style_id": item["style_id"]} for item in inferred_headings[:20]],
        })
    bad_spacing = [heading["text"] for heading in document["headings"] if re.match(r"^\d+(?:\.\d+)+(?![\d.])(?=\S)", heading["text"])]
    if bad_spacing:
        issues.append({"severity": "warning", "code": "heading_number_spacing", "message": "部分编号标题后缺空格。", "examples": bad_spacing[:10]})
    return {
        "status": "error" if any(issue["severity"] == "error" for issue in issues) else "warning" if issues else "ok",
        "issues": issues,
        "summary": {"errors": sum(issue["severity"] == "error" for issue in issues), "warnings": sum(issue["severity"] == "warning" for issue in issues)},
    }


def _jsonable_document(document: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in document.items() if not key.startswith("_")}


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _writing_samples_markdown(profile: dict[str, Any], case_id: str = "") -> str:
    """写作样例现在是**索引**，不是内容。

    历史上本文件由四条 trivial 正则（^本项目 / ^由此 / 原因在于 / ^建议）各挑一段，
    三四百字就是子代理拿到的全部「写法参照」——给不了段落节奏、总分结构、表放第几步、图插哪里。
    真正的标尺是整节成品（`切片/`）与按块型策展的 approved 样板（`assets/写法样板库/`），
    所以这里只做指路；四条正则的产出降级保留在文末，仅供追溯。
    """
    case = case_id or "<案例>"
    lines = [
        "# 写作样例（索引）",
        "",
        "> **这份文件不再是写法参照本身，只是入口。** 写一块之前按下面三步取料。",
        "",
        "## 一、取整节成品当颗粒度标尺",
        "",
        "```bash",
        f"python3 lib/scripts/fetch_reference.py --case {case} --list          # 看有哪些单元",
        f"python3 lib/scripts/fetch_reference.py --case {case} --unit <单元名>  # 取该节全文",
        "```",
        "",
        f"切片在 `assets/案例资源库/{case}/切片/`，由 `lib/scripts/slice_case.py` 生成；",
        "每片含该节全部正文、`[TABLE:]` 表格与 `[IMAGE_ASSET:]` 图位，头注给字数/段数/图数/表数。",
        "",
        "## 二、按块型取 approved 写法样板",
        "",
        "```bash",
        "python3 lib/scripts/retrieve_format_reference.py \"<块名关键词>\" --block-type 块型05_能力单元实施块 --task-id 3.2.1 --write",
        "```",
        "",
        "样板库在 `assets/写法样板库/<块型目录>/`，按 `assets/contracts/块级要素契约.md` 第三节的 12 个块型分目录；",
        "每个样板的 front-matter 写明 `可借`（段落节奏 / 总分结构 / 表格承载 / 图位）与 `不可借`（事实红线）。",
        "",
        "## 三、事实防火墙",
        "",
        "案例的客户名称、规模、价格、投资收益、政策事实**一律不得进入新稿**",
        "（见 `assets/contracts/报告框架与颗粒度.md` 第三节）。参照只借写法。",
        "",
        "---",
        "",
        "## 附：早期正则摘录（deprecated）",
        "",
        "> 下面四段由 `build_writing_profile` 的四条正则各挑一段生成，**已不作为写法参照**，仅保留追溯。",
        "",
    ]
    for sample in profile["samples"]:
        section = " > ".join(sample["section_path"]) or "未分章"
        lines.extend([f"### {sample['category']}（deprecated）", "", f"来源：{section}（{sample['block_id']}）", "", sample["text"], ""])
    return "\n".join(lines).rstrip() + "\n"


def _diff_markdown(diff: dict[str, Any]) -> str:
    lines = ["# 终稿差异报告", "", diff["note"], "", f"基线：`{diff['baseline']}`", ""]
    if len(diff.get("baseline_files", [])) > 1:
        lines.extend(["实际采用的基线文件：", ""])
        lines.extend(f"- `{path}`" for path in diff["baseline_files"])
        lines.append("")
    lines.extend(["## 关键数值变化", ""])
    if diff["numeric_changes"]:
        lines.extend(["| 项目 | 基线 | Word 终稿 |", "|---|---:|---:|"])
        lines.extend(f"| {item['label']} | {item['before']} | {item['after']} |" for item in diff["numeric_changes"])
    else:
        lines.append("未识别到已登记的关键数值变化。")
    lines.extend(["", "## 章节变化", ""])
    lines.append("新增：" + ("、".join(diff["headings_added"]) if diff["headings_added"] else "无"))
    lines.append("")
    lines.append("删除：" + ("、".join(diff["headings_removed"]) if diff["headings_removed"] else "无"))
    return "\n".join(lines) + "\n"


def _update_index(root: Path, entry: dict[str, Any]) -> None:
    index_path = root / "index.json"
    index = {"version": 1, "cases": [], "pending_cases": []}
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
    cases = [item for item in index.get("cases", []) if item.get("case_id") != entry["case_id"]]
    cases.append(entry)
    index["cases"] = sorted(cases, key=lambda item: item["case_id"])
    index["pending_cases"] = [
        item for item in index.get("pending_cases", []) if item.get("case_id") != entry["case_id"]
    ]
    _write_json(index_path, index)


def _validate_output_path(output: Path, case_id: str) -> None:
    protected = {Path("/").resolve(), Path.home().resolve(), Path.cwd().resolve()}
    if output in protected or output == output.parent or len(output.parts) < 4:
        raise ValueError(f"拒绝使用危险的案例输出路径: {output}")
    if not output.exists() or not any(output.iterdir()):
        return
    manifest = output / "manifest.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"拒绝覆盖非案例目录（缺少有效 manifest.json）: {output}") from exc
    if data.get("authority") != "final_docx" or data.get("case_id") != case_id:
        raise ValueError(f"拒绝覆盖案例标识不匹配的目录: {output}")


def _remove_generated_temp(temp: Path, output_parent: Path, output_name: str) -> None:
    expected_prefix = f".{output_name}-"
    if temp.parent != output_parent or not temp.name.startswith(expected_prefix):
        raise RuntimeError(f"拒绝清理未经校验的临时目录: {temp}")
    shutil.rmtree(temp)


def build_case_resources(
    document: dict[str, Any],
    output_dir: Path | str,
    *,
    case_id: str,
    case_type: str,
    baseline: Path | str | None = None,
    tags: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    output = Path(output_dir).resolve()
    _validate_output_path(output, case_id)
    if output.exists() and any(output.iterdir()) and not force:
        raise FileExistsError(f"案例目录已存在，使用 --force 才能重建: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = Path(tempfile.mkdtemp(prefix=f".{output.name}-", dir=output.parent))
    try:
        media_dir = temp / "media"
        media_dir.mkdir()
        for figure in document["figures"]:
            payload = document.get("_media", {}).get(figure["media_key"])
            if payload is not None:
                (media_dir / figure["filename"]).write_bytes(payload)

        writing = build_writing_profile(document)
        cost = extract_cost_benefit_structure(document)
        quality = build_quality_report(document, cost)
        generated = dt.datetime.now(dt.timezone.utc).isoformat()
        manifest = {
            "schema_version": 1,
            "case_id": case_id,
            "case_type": case_type,
            "tags": tags or [],
            "source": document["source"],
            "revisions": document.get("revisions", {}),
            "generated_at": generated,
            "authority": "final_docx",
            "artifacts": [
                "原文.md", "结构.json", "表格.json", "图表.json", "格式画像.json",
                "写作画像.json", "写作样例.md", "专项结构.json", "质量报告.json",
                *(["差异报告.json", "差异报告.md"] if baseline else []),
                *[f"media/{figure['filename']}" for figure in document["figures"]],
            ],
            "reuse_policy": {
                "similar_project": ["structure", "format", "writing_profile", "original_examples_with_review"],
                "different_project": ["structure", "format", "writing_profile"],
                "forbidden": ["project_names", "project_scale", "prices", "costs", "revenues", "policy_facts_without_revalidation"],
            },
        }
        (temp / "原文.md").write_text(document_to_markdown(document), encoding="utf-8")
        _write_json(temp / "manifest.json", manifest)
        _write_json(temp / "结构.json", {key: _jsonable_document(document)[key] for key in ("blocks", "headings", "outline", "statistics")})
        _write_json(temp / "表格.json", document["tables"])
        _write_json(temp / "图表.json", document["figures"])
        _write_json(temp / "格式画像.json", {"page_setup": document["page_setup"], "styles": document["styles"], "statistics": document["statistics"]})
        _write_json(temp / "写作画像.json", writing)
        (temp / "写作样例.md").write_text(_writing_samples_markdown(writing, case_id), encoding="utf-8")
        _write_json(temp / "专项结构.json", cost)
        _write_json(temp / "质量报告.json", quality)
        if baseline:
            diff = compare_baseline(document, baseline)
            _write_json(temp / "差异报告.json", diff)
            (temp / "差异报告.md").write_text(_diff_markdown(diff), encoding="utf-8")

        previous: Path | None = None
        if output.exists() and any(output.iterdir()):
            _validate_output_path(output, case_id)
            history = output.parent / ".history"
            history.mkdir(exist_ok=True)
            stamp = dt.datetime.now().strftime("%Y%m%dT%H%M%S%f")
            previous = history / f"{output.name}-{stamp}"
            output.replace(previous)
        elif output.exists():
            output.rmdir()
        try:
            temp.replace(output)
        except Exception:
            if previous is not None and not output.exists():
                previous.replace(output)
            raise
        temp = None
        entry = {
            "case_id": case_id,
            "case_type": case_type,
            "tags": tags or [],
            "path": output.name,
            "source_filename": document["source"]["filename"],
            "source_sha256": document["source"]["sha256"],
            "headings": document["statistics"]["headings"],
            "tables": document["statistics"]["tables"],
            "figures": document["statistics"]["figures"],
            "cost_benefit_detected": cost["detected"],
            "quality_status": quality["status"],
        }
        _update_index(output.parent, entry)
        return entry
    finally:
        if temp is not None and temp.exists() and temp.is_dir():
            _remove_generated_temp(temp, output.parent, output.name)



# ═════════════════════════════════════════════════════════════════════════════
# 以下为 K3pat 追加（计划 v2 §5.2「段落级 pPr / 样式级 pPr、rPr + basedOn 继承解析」）。
# 规则：只在文件末尾追加新函数与新常量；上面的既有函数一个字节不改（K0 golden 锁定）。
# 输出里**不含任何正文文本**（只有样式名、字体名、数值、块号、计数、题注编号）——
# 它会进 形.json，而 stats_only 文档的 形.json 不去文本（doc_pipeline 只对 ir.json 做 strip_text）。
# ═════════════════════════════════════════════════════════════════════════════

PPR_SCHEMA_VERSION = 1
# Word 在 docDefaults/样式都没给字号时的隐式缺省（10 磅）与单倍行距（240/240）。
WORD_DEFAULT_SIZE_PT = 10.0
# themeFontLang 的东亚语种 → 主题字体表里的 script 名（ea 槽为空时按它取，如 minorEastAsia → 宋体）。
THEME_EAST_ASIA_SCRIPT = {"zh-CN": "Hans", "zh-SG": "Hans", "zh-TW": "Hant", "zh-HK": "Hant", "zh-MO": "Hant",
                          "ja-JP": "Jpan", "ko-KR": "Hang"}
_THEME_FONT_SLOT = {
    "majorAscii": ("major", "latin"), "majorHAnsi": ("major", "latin"), "majorEastAsia": ("major", "ea"),
    "majorBidi": ("major", "cs"), "minorAscii": ("minor", "latin"), "minorHAnsi": ("minor", "latin"),
    "minorEastAsia": ("minor", "ea"), "minorBidi": ("minor", "cs"),
}
# rFonts 的四个槽：(显式属性, 主题属性)。同一层里主题属性优先；跨层按槽逐个覆盖。
_RFONT_SLOTS = (("ascii", "asciiTheme"), ("hAnsi", "hAnsiTheme"), ("eastAsia", "eastAsiaTheme"), ("cs", "cstheme"))
_SPACING_ATTRS = ("line", "lineRule", "before", "after", "beforeLines", "afterLines",
                  "beforeAutospacing", "afterAutospacing")
_IND_ATTRS = {"firstLine": "firstLine", "firstLineChars": "firstLineChars", "hanging": "hanging",
              "hangingChars": "hangingChars", "left": "left", "leftChars": "leftChars", "start": "left",
              "startChars": "leftChars", "right": "right", "rightChars": "rightChars", "end": "right",
              "endChars": "rightChars"}
_OFF_VALUES = {"0", "false", "off"}
_BORDER_SIDES = ("top", "left", "bottom", "right", "insideH", "insideV")
_CAPTION_NUMBER = re.compile(r"^(?P<label>[图表])\s*(?P<a>\d+)(?:\s*(?P<sep>[-－—.．])\s*(?P<b>\d+))?(?P<space>\s*)")
_CAPTION_MAX_CHARS = 60


def _on_off(element: ET.Element | None) -> bool | None:
    """OOXML 开关属性（w:b、w:i…）：元素在且无 val 或 val 非 0/false/off → True。元素不在 → None（不改继承值）。"""
    if element is None:
        return None
    val = element.get(W + "val")
    return True if val is None else val.strip().lower() not in _OFF_VALUES


def _num_attr(element: ET.Element | None, name: str) -> int | None:
    value = _attr(element, name)
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except ValueError:
        return None


def _theme_fonts(theme_xml: bytes | None, settings_xml: bytes | None) -> dict[str, Any]:
    """主题字体表（major/minor 的 latin/ea/cs 与各 script 字体）+ settings 的 themeFontLang。"""
    out: dict[str, Any] = {"major": {}, "minor": {}, "east_asia_lang": None, "lang": None}
    if settings_xml:
        lang = ET.fromstring(settings_xml).find(W + "themeFontLang")
        out["east_asia_lang"] = _attr(lang, "eastAsia")
        out["lang"] = _attr(lang, "val")
    if theme_xml:
        root = ET.fromstring(theme_xml)
        for kind in ("major", "minor"):
            font = root.find(f".//{A}{kind}Font")
            if font is None:
                continue
            table: dict[str, str | None] = {}
            for slot in ("latin", "ea", "cs"):
                node = font.find(A + slot)
                table[slot] = node.get("typeface") if node is not None else None
            for node in font.findall(A + "font"):
                if node.get("script"):
                    table[node.get("script")] = node.get("typeface")
            out[kind] = table
    return out


def _theme_font_name(theme: dict[str, Any], value: str | None) -> str | None:
    kind, slot = _THEME_FONT_SLOT.get(value or "", (None, None))
    if kind is None:
        return None
    table = theme.get(kind) or {}
    name = table.get(slot)
    if not name and slot == "ea":
        script = THEME_EAST_ASIA_SCRIPT.get(theme.get("east_asia_lang") or "")
        name = table.get(script) if script else None
    return name or None


def _ppr_raw(ppr: ET.Element | None) -> dict[str, Any]:
    """一层 pPr 里**直接写了**的属性（扁平键：spacing.line / ind.firstLineChars / jc / outline_level）。"""
    out: dict[str, Any] = {}
    if ppr is None:
        return out
    spacing = ppr.find(W + "spacing")
    if spacing is not None:
        for name in _SPACING_ATTRS:
            value = _attr(spacing, name)
            if value is not None:
                out[f"spacing.{name}"] = value
    ind = ppr.find(W + "ind")
    if ind is not None:
        for name, key in _IND_ATTRS.items():
            value = _attr(ind, name)
            if value is not None:
                out[f"ind.{key}"] = value
    jc = ppr.find(W + "jc")
    if jc is not None and _attr(jc, "val"):
        out["jc"] = _attr(jc, "val")
    outline = ppr.find(W + "outlineLvl")
    if outline is not None and _num_attr(outline, "val") is not None:
        out["outline_level"] = _num_attr(outline, "val")
    return out


def _rpr_raw(rpr: ET.Element | None, theme: dict[str, Any]) -> dict[str, Any]:
    """一层 rPr 里直接写了的属性：字体四槽（主题字体已解析成字体名）、字号（半磅）、粗体、斜体。"""
    out: dict[str, Any] = {}
    if rpr is None:
        return out
    fonts = rpr.find(W + "rFonts")
    if fonts is not None:
        for slot, theme_attr in _RFONT_SLOTS:
            theme_value = _attr(fonts, theme_attr)
            name = _theme_font_name(theme, theme_value) if theme_value else None
            if name is None:
                name = _attr(fonts, slot)
            if name:
                out[f"font.{slot}"] = name
    size = _num_attr(rpr.find(W + "sz"), "val")
    if size:
        out["sz"] = size
    for tag, key in (("b", "bold"), ("i", "italic")):
        flag = _on_off(rpr.find(W + tag))
        if flag is not None:
            out[key] = flag
    return out


def _merge_ppr(acc: dict[str, Any], layer: dict[str, Any]) -> dict[str, Any]:
    """逐属性覆盖；首行缩进与悬挂缩进互斥（后一层设了其一就清掉前面的另一种）。"""
    out = dict(acc)
    if any(k in layer for k in ("ind.firstLine", "ind.firstLineChars")):
        out.pop("ind.hanging", None)
        out.pop("ind.hangingChars", None)
    if any(k in layer for k in ("ind.hanging", "ind.hangingChars")):
        out.pop("ind.firstLine", None)
        out.pop("ind.firstLineChars", None)
    out.update(layer)
    return out


def _merge_rpr(acc: dict[str, Any], layer: dict[str, Any]) -> dict[str, Any]:
    out = dict(acc)
    out.update(layer)
    return out


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def _rpr_view(raw: dict[str, Any]) -> dict[str, Any]:
    size = raw.get("sz")
    return {
        "east_asia_font": raw.get("font.eastAsia"),
        "ascii_font": raw.get("font.ascii"),
        "h_ansi_font": raw.get("font.hAnsi"),
        "size_pt": size / 2 if size else WORD_DEFAULT_SIZE_PT,
        "bold": bool(raw.get("bold", False)),
        "italic": bool(raw.get("italic", False)),
    }


def _ppr_view(raw: dict[str, Any], size_pt: float) -> dict[str, Any]:
    """把累积后的 pPr 属性换成可比的有效值。

    - 行距：lineRule=auto（或缺省）→ ``line_spacing`` 倍数（line/240）；exact/atLeast → ``line_pt``；都没写 → 单倍 1.0。
    - 首行缩进：*Chars（百分之一字符）非 0 时优先，按段落主字号换成磅；否则用 twips/20；悬挂缩进记负值。
    """
    def num(key: str) -> int | None:
        value = raw.get(key)
        try:
            return int(round(float(value))) if value is not None else None
        except ValueError:
            return None

    line, rule = num("spacing.line"), raw.get("spacing.lineRule") or "auto"
    line_spacing = line_pt = None
    if line is None:
        line_spacing = 1.0
    elif rule == "auto":
        line_spacing = round(line / 240, 3)
    else:
        line_pt = line / 20
    first_chars, first = num("ind.firstLineChars"), num("ind.firstLine")
    hang_chars, hang = num("ind.hangingChars"), num("ind.hanging")
    if hang_chars:
        first_pt = -hang_chars / 100 * size_pt
    elif hang:
        first_pt = -hang / 20
    elif first_chars:
        first_pt = first_chars / 100 * size_pt
    elif first is not None:
        first_pt = first / 20
    else:
        first_pt = 0.0
    left_chars, left = num("ind.leftChars"), num("ind.left")
    before, after = num("spacing.before"), num("spacing.after")
    return {
        "line_spacing": line_spacing,
        "line_pt": line_pt,
        "line_rule": rule if line is not None else None,
        "jc": raw.get("jc") or "left",
        "first_line_pt": _round(first_pt),
        "first_line_chars": first_chars,
        "first_line_twips": first,
        "left_pt": _round(left_chars / 100 * size_pt if left_chars else (left / 20 if left else 0.0)),
        "before_pt": _round(before / 20) if before is not None else 0.0,
        "after_pt": _round(after / 20) if after is not None else 0.0,
        "before_lines": num("spacing.beforeLines"),
        "after_lines": num("spacing.afterLines"),
        "outline_level": raw.get("outline_level"),
    }


def _style_sheet(styles_xml: bytes | None, theme: dict[str, Any]) -> dict[str, Any]:
    """styles.xml → docDefaults + 每个样式的自有属性与 basedOn 链。"""
    sheet: dict[str, Any] = {"defaults": {"ppr": {}, "rpr": {}}, "styles": {}, "default_ids": {}}
    if not styles_xml:
        return sheet
    root = ET.fromstring(styles_xml)
    sheet["defaults"] = {
        "ppr": _ppr_raw(root.find(f"./{W}docDefaults/{W}pPrDefault/{W}pPr")),
        "rpr": _rpr_raw(root.find(f"./{W}docDefaults/{W}rPrDefault/{W}rPr"), theme),
    }
    for style in root.findall(W + "style"):
        style_id = _attr(style, "styleId", "")
        kind = _attr(style, "type")
        tblpr = style.find(W + "tblPr")
        entry = {
            "name": _attr(style.find(W + "name"), "val", style_id),
            "type": kind,
            "based_on": _attr(style.find(W + "basedOn"), "val"),
            "default": (_attr(style, "default") or "").lower() in ("1", "true", "on"),
            "own": {"ppr": _ppr_raw(style.find(W + "pPr")), "rpr": _rpr_raw(style.find(W + "rPr"), theme)},
        }
        borders = _borders_raw(tblpr.find(W + "tblBorders") if tblpr is not None else None)
        if borders:
            entry["own"]["borders"] = borders
        sheet["styles"][style_id] = entry
        if entry["default"] and kind and kind not in sheet["default_ids"]:
            sheet["default_ids"][kind] = style_id
    return sheet


def _borders_raw(borders: ET.Element | None) -> dict[str, str]:
    if borders is None:
        return {}
    out = {}
    for side in _BORDER_SIDES:
        node = borders.find(W + side)
        if node is not None:
            out[side] = _attr(node, "val", "")
    return out


def _style_chain(sheet: dict[str, Any], style_id: str | None) -> list[str]:
    """basedOn 链，根在前。环或缺失定义时截断。"""
    chain: list[str] = []
    seen: set[str] = set()
    current = style_id
    styles = sheet["styles"]
    while current and current in styles and current not in seen:
        seen.add(current)
        chain.append(current)
        current = styles[current]["based_on"]
    return list(reversed(chain))


def _chain_props(sheet: dict[str, Any], style_id: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    """样式链（不含 docDefaults）逐层合并后的 (pPr, rPr) 原始属性。"""
    ppr: dict[str, Any] = {}
    rpr: dict[str, Any] = {}
    for sid in _style_chain(sheet, style_id):
        own = sheet["styles"][sid]["own"]
        ppr = _merge_ppr(ppr, own["ppr"])
        rpr = _merge_rpr(rpr, own["rpr"])
    return ppr, rpr


def _chain_borders(sheet: dict[str, Any], style_id: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for sid in _style_chain(sheet, style_id):
        out.update(sheet["styles"][sid]["own"].get("borders", {}))
    return out


def _run_plain_length(run: ET.Element) -> int:
    total = 0
    for node in run:
        if node.tag == W + "t" and node.text:
            total += len(node.text)
        elif node.tag in (W + "tab", W + "ptab"):
            total += 1
    return total


def _paragraph_runs(paragraph: ET.Element) -> list[ET.Element]:
    """段落里承载文字的 w:r：直接子 run，以及超链接 / 修订插入 / smartTag 里的 run（数学公式 m:r 不算）。"""
    runs: list[ET.Element] = []
    for child in paragraph:
        if child.tag == W + "r":
            runs.append(child)
        elif child.tag in (W + "hyperlink", W + "ins", W + "smartTag", W + "fldSimple", W + "customXml"):
            runs.extend(node for node in child.iter(W + "r"))
    return runs


def _mode(values: list[Any], weights: list[float] | None = None) -> tuple[Any, float]:
    """加权众数与它的占比（同票取先出现的）。"""
    if not values:
        return None, 0.0
    weights = weights or [1.0] * len(values)
    tally: dict[str, list[Any]] = {}
    order: list[str] = []
    for value, weight in zip(values, weights):
        key = json.dumps(value, ensure_ascii=False, sort_keys=True)
        if key not in tally:
            tally[key] = [value, 0.0]
            order.append(key)
        tally[key][1] += weight
    best = max(order, key=lambda k: (tally[k][1], -order.index(k)))
    total = sum(weights) or 1.0
    return tally[best][0], round(tally[best][1] / total, 3)


_SUMMARY_PPR = ("line_spacing", "line_pt", "jc", "first_line_pt", "before_pt", "after_pt", "outline_level")
_SUMMARY_RPR = ("east_asia_font", "ascii_font", "size_pt", "bold")


def summarize_formats(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """一组段落格式条目（每条含 ppr/rpr/text_chars/bold_ratio）→ 各字段的众数与一致率。

    众数按**段落**计票（一段一票），只统计有文字的段落；全空时退回全部段落。
    """
    pool = [e for e in entries if e.get("text_chars")] or list(entries)
    out: dict[str, Any] = {"paragraphs": len(pool), "ppr": {}, "rpr": {}, "agreement": {}}
    for group, fields in (("ppr", _SUMMARY_PPR), ("rpr", _SUMMARY_RPR)):
        for field_name in fields:
            value, share = _mode([e[group].get(field_name) for e in pool])
            out[group][field_name] = value
            out["agreement"][f"{group}.{field_name}"] = share
    chars = sum(e.get("text_chars") or 0 for e in pool)
    out["bold_ratio"] = round(sum((e.get("bold_ratio") or 0) * (e.get("text_chars") or 0) for e in pool) / chars, 3) \
        if chars else 0.0
    return out


class _FormatResolver:
    """docDefaults → 表格样式 → 段落样式链 → 字符样式链 → 直接格式，逐层合并出有效格式。"""

    def __init__(self, sheet: dict[str, Any]):
        self.sheet = sheet
        self._base: dict[tuple[str | None, str | None], tuple[dict[str, Any], dict[str, Any]]] = {}
        self._char: dict[str | None, dict[str, Any]] = {}

    def base(self, table_style: str | None, para_style: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
        key = (table_style, para_style)
        if key not in self._base:
            ppr = dict(self.sheet["defaults"]["ppr"])
            rpr = dict(self.sheet["defaults"]["rpr"])
            if table_style:
                tp, tr = _chain_props(self.sheet, table_style)
                ppr, rpr = _merge_ppr(ppr, tp), _merge_rpr(rpr, tr)
            pp, pr = _chain_props(self.sheet, para_style)
            self._base[key] = (_merge_ppr(ppr, pp), _merge_rpr(rpr, pr))
        return self._base[key]

    def char_style(self, style_id: str | None) -> dict[str, Any]:
        if style_id not in self._char:
            self._char[style_id] = _chain_props(self.sheet, style_id)[1] if style_id else {}
        return self._char[style_id]

    def paragraph(self, paragraph: ET.Element, theme: dict[str, Any], table_style: str | None = None) -> dict[str, Any]:
        ppr_el = paragraph.find(W + "pPr")
        style_id = _attr(ppr_el.find(W + "pStyle") if ppr_el is not None else None, "val") \
            or self.sheet["default_ids"].get("paragraph")
        base_ppr, base_rpr = self.base(table_style, style_id)
        direct_ppr = _ppr_raw(ppr_el)
        ppr_raw = _merge_ppr(base_ppr, direct_ppr)
        values: dict[str, list[Any]] = {k: [] for k in _SUMMARY_RPR}
        weights: list[float] = []
        bold_chars = total = 0
        for run in _paragraph_runs(paragraph):
            length = _run_plain_length(run)
            if not length:
                continue
            rpr_el = run.find(W + "rPr")
            char_style = _attr(rpr_el.find(W + "rStyle") if rpr_el is not None else None, "val")
            view = _rpr_view(_merge_rpr(_merge_rpr(base_rpr, self.char_style(char_style)), _rpr_raw(rpr_el, theme)))
            for k in _SUMMARY_RPR:
                values[k].append(view[k])
            weights.append(length)
            total += length
            bold_chars += length if view["bold"] else 0
        if total:
            rpr = {k: _mode(values[k], weights)[0] for k in _SUMMARY_RPR}
        else:
            base_view = _rpr_view(base_rpr)
            rpr = {k: base_view[k] for k in _SUMMARY_RPR}
        ppr = _ppr_view(ppr_raw, float(rpr["size_pt"] or WORD_DEFAULT_SIZE_PT))
        return {
            "style": style_id,
            "text_chars": total,
            "ppr": {k: ppr[k] for k in _SUMMARY_PPR},
            "rpr": rpr,
            "bold_ratio": round(bold_chars / total, 3) if total else 0.0,
            "direct": sorted(direct_ppr),
        }


def _caption_info(text: str) -> dict[str, Any] | None:
    """题注识别（只认段首「图N / 表N」且短、不含句号）；返回编号与版式模板，不含题注文字。"""
    if not text or len(text) > _CAPTION_MAX_CHARS or "。" in text:
        return None
    match = _CAPTION_NUMBER.match(text)
    if not match:
        return None
    label = match.group("label")
    rest = text[match.end():]
    if not rest:
        return None
    space = " " if match.group("space") else ""
    if match.group("b"):
        template = f"{label}{{章}}{match.group('sep')}{{n}}{space}{{名称}}"
        number = [int(match.group("a")), int(match.group("b"))]
    else:
        template = f"{label}{{n}}{space}{{名称}}"
        number = int(match.group("a"))
    return {"kind": "figure" if label == "图" else "table", "number": number, "template": template}


def _numbering_scheme(numbers: list[Any]) -> dict[str, Any]:
    if not numbers:
        return {"scheme": None, "numbers": [], "gaps": []}
    if all(isinstance(n, int) for n in numbers):
        ordered = all(b >= a for a, b in zip(numbers, numbers[1:]))
        gaps = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers)) if ordered else []
        return {"scheme": "global" if ordered else "irregular", "numbers": numbers, "gaps": gaps}
    if all(isinstance(n, list) for n in numbers):
        return {"scheme": "per_chapter", "numbers": numbers, "gaps": []}
    return {"scheme": "irregular", "numbers": numbers, "gaps": []}


def paragraph_properties(path: Path | str) -> dict[str, Any]:
    """段落/样式级格式（形层）：pPr/rPr 按 docDefaults → 表格样式 → basedOn 链 → 字符样式 → 直接格式解析成有效值。

    返回（全部可 JSON 化，**不含正文文本**）：

    - ``theme_fonts``：主题 major/minor 字体与 themeFontLang（``minorEastAsia`` 等主题字体据此落成具体字体名）；
    - ``doc_defaults``：docDefaults 的有效 pPr/rPr；
    - ``styles``：每个样式的 name/type/basedOn/链、自有属性（``own``）与链解析后的有效值（``effective``）；
    - ``blocks``：正文段落按 ``parse_docx`` 的块号（``p-0001``…）给出样式、有效 pPr（行距/对齐/首行缩进/段前段后/
      大纲级别）、段内文字 run 的主字体/字号/粗体（按字数加权）、粗体占比、直接写了哪些 pPr 属性、是否题注；
    - ``tables``：每张表的样式、有效边框、表头行与表体的段落格式众数（表内行距在这里）；
    - ``table_cells``：全部表格的表头/表体段落格式众数；
    - ``captions``：图/表题注的段落格式众数、版式模板（如 ``图{n} {名称}``）、编号方案（global/per_chapter）、
      题注相对表格的位置计数；
    - ``by_style``：正文段落按样式分组的格式众数。

    块号分配与 ``parse_docx`` 完全一致（只数 w:body 直接子元素；无字无图的段落不占号；表格也占块序）。
    """
    source = Path(path).resolve()
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        document_xml = archive.read("word/document.xml")
        styles_xml = archive.read("word/styles.xml") if "word/styles.xml" in names else None
        settings_xml = archive.read("word/settings.xml") if "word/settings.xml" in names else None
        theme_names = sorted(n for n in names if re.fullmatch(r"word/theme/theme\d*\.xml", n))
        theme_xml = archive.read(theme_names[0]) if theme_names else None
    theme = _theme_fonts(theme_xml, settings_xml)
    sheet = _style_sheet(styles_xml, theme)
    resolver = _FormatResolver(sheet)
    body = ET.fromstring(document_xml).find(W + "body")
    if body is None:
        raise ValueError("DOCX 缺少 word/document.xml 的 w:body")

    blocks: dict[str, Any] = {}
    tables: dict[str, Any] = {}
    header_cells: list[dict[str, Any]] = []
    body_cells: list[dict[str, Any]] = []
    caption_entries: dict[str, list[dict[str, Any]]] = {"figure": [], "table": []}
    caption_numbers: dict[str, list[Any]] = {"figure": [], "table": []}
    caption_templates: dict[str, list[str]] = {"figure": [], "table": []}
    table_caption_position = {"above": 0, "below": 0, "none": 0}
    previous_caption: str | None = None   # 紧邻上一块是表题注
    pending_table: str | None = None      # 上一块是表格（看它后面是不是表题注）
    block_count = table_count = 0

    for element in body:
        if element.tag == W + "p":
            text = _text(element)
            images = [n for n in element.findall(f".//{A}blip") if n.get(R + "embed")]
            if not text and not images:
                continue
            block_count += 1
            block_id = f"p-{block_count:04d}"
            entry = resolver.paragraph(element, theme)
            entry["has_image"] = bool(images)
            caption = _caption_info(text)
            if caption:
                entry["caption"] = caption["kind"]
                caption_entries[caption["kind"]].append(entry)
                caption_numbers[caption["kind"]].append(caption["number"])
                caption_templates[caption["kind"]].append(caption["template"])
            if pending_table is not None:
                if caption and caption["kind"] == "table" and not tables[pending_table]["caption_above"]:
                    table_caption_position["below"] += 1
                    tables[pending_table]["caption_below"] = True
                pending_table = None
            previous_caption = caption["kind"] if caption else None
            blocks[block_id] = entry
        elif element.tag == W + "tbl":
            block_count += 1
            table_count += 1
            table_id = f"table-{table_count:03d}"
            tblpr = element.find(W + "tblPr")
            table_style = _attr(tblpr.find(W + "tblStyle") if tblpr is not None else None, "val") \
                or sheet["default_ids"].get("table")
            borders = _chain_borders(sheet, table_style)
            direct_borders = _borders_raw(tblpr.find(W + "tblBorders") if tblpr is not None else None)
            borders.update(direct_borders)
            rows = element.findall(W + "tr")
            head: list[dict[str, Any]] = []
            rest: list[dict[str, Any]] = []
            for index, row in enumerate(rows):
                for paragraph in row.iter(W + "p"):
                    (head if index == 0 else rest).append(resolver.paragraph(paragraph, theme, table_style))
            header_cells.extend(head)
            body_cells.extend(rest)
            above = previous_caption == "table"
            if above:
                table_caption_position["above"] += 1
            tables[table_id] = {
                "style": table_style,
                "borders": {side: borders.get(side) for side in _BORDER_SIDES},
                "borders_source": "direct" if direct_borders else ("style" if borders else None),
                "rows": len(rows),
                "caption_above": above,
                "caption_below": False,
                "header": summarize_formats(head),
                "body": summarize_formats(rest),
            }
            pending_table = table_id
            previous_caption = None
    for table in tables.values():
        if not table["caption_above"] and not table["caption_below"]:
            table_caption_position["none"] += 1

    by_style: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in blocks.values():
        by_style[entry["style"] or "(none)"].append(entry)

    def style_view(style_id: str) -> dict[str, Any]:
        style = sheet["styles"][style_id]
        view: dict[str, Any] = {
            "name": style["name"], "type": style["type"], "based_on": style["based_on"],
            "chain": _style_chain(sheet, style_id), "default": style["default"], "own": style["own"],
        }
        if style["type"] == "paragraph":
            ppr, rpr = resolver.base(None, style_id)
            rv = _rpr_view(rpr)
            view["effective"] = {"ppr": _ppr_view(ppr, rv["size_pt"]), "rpr": rv}
        elif style["type"] == "table":
            ppr, rpr = _chain_props(sheet, style_id)
            view["effective"] = {"ppr_raw": ppr, "rpr_raw": rpr, "borders": _chain_borders(sheet, style_id)}
        return view

    defaults_rpr = _rpr_view(sheet["defaults"]["rpr"])
    return {
        "schema_version": PPR_SCHEMA_VERSION,
        "units": {"size_pt": "磅", "first_line_pt": "磅（*Chars 按段落主字号折算）", "before_pt/after_pt": "磅",
                  "line_spacing": "倍数（lineRule=auto，line/240）", "line_pt": "磅（exact/atLeast）"},
        "theme_fonts": theme,
        "doc_defaults": {"ppr": _ppr_view(sheet["defaults"]["ppr"], defaults_rpr["size_pt"]), "rpr": defaults_rpr,
                         "raw": sheet["defaults"]},
        "default_styles": sheet["default_ids"],
        "styles": {sid: style_view(sid) for sid in sheet["styles"]},
        "blocks": blocks,
        "tables": tables,
        "table_cells": {"header": summarize_formats(header_cells), "body": summarize_formats(body_cells),
                        "all": summarize_formats(header_cells + body_cells)},
        "captions": {
            kind: {
                "count": len(caption_entries[kind]),
                "format": summarize_formats(caption_entries[kind]),
                "template": _mode(caption_templates[kind])[0],
                "numbering": _numbering_scheme(caption_numbers[kind]),
                **({"position": table_caption_position} if kind == "table" else {}),
            }
            for kind in ("figure", "table")
        },
        "by_style": {sid: summarize_formats(items) for sid, items in sorted(by_style.items())},
    }


# —— 旧口径纯文本（专利 examples 一次性切片口径；只给体裁插件用，**含正文**，不进 形.json） ——

def _plain_run_text(run: ET.Element) -> str:
    chunks: list[str] = []
    for node in run:
        if node.tag == W + "t" and node.text:
            chunks.append(node.text)
        elif node.tag in (W + "tab", W + "ptab"):
            chunks.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            chunks.append("\n")
        elif node.tag == W + "noBreakHyphen":
            chunks.append("-")
    return "".join(chunks)


def plain_paragraph_text(paragraph: ET.Element) -> str:
    """段落纯文本（旧口径）：只取直接子 w:r 与 w:hyperlink 里 w:r 的 w:t/tab/br（同 python-docx ``Paragraph.text``）；
    **段首**（首个 run 之前）的行内公式 m:oMath 取其 m:t 文本，段中行内公式与独立公式段 m:oMathPara 一律丢弃。

    这是对专利 harness ``assets/examples`` 一次性切片的逆向复现（2026-07-25，未留脚本）：七章正文逐行比对，
    唯一满足全部 438+193+… 行的规则就是上面这条（段首公式保留 2 处、段中公式丢弃 49 处、独立公式段丢弃 62 处）。
    """
    chunks: list[str] = []
    seen_run = False
    for child in paragraph:
        if child.tag == W + "r":
            seen_run = True
            chunks.append(_plain_run_text(child))
        elif child.tag == W + "hyperlink":
            seen_run = True
            chunks.extend(_plain_run_text(run) for run in child.findall(W + "r"))
        elif child.tag == M + "oMath" and not seen_run:
            chunks.append("".join(node.text or "" for node in child.iter(M + "t")))
    return "".join(chunks)


def plain_text_items(path: Path | str) -> list[dict[str, Any]]:
    """按 w:body 直接子元素顺序给出旧口径纯文本（段落一行；表格逐行、逐格、逐段落摊平，空行去掉）。

    每项：``{"index", "kind": "paragraph"|"table", "block_id", "lines", "images"}``；``block_id`` 与
    ``parse_docx`` 的块号一致（无字无图的段落为 None）。**含正文**：调用方按文本策略决定能否落盘。
    """
    source = Path(path).resolve()
    with zipfile.ZipFile(source) as archive:
        document_xml = archive.read("word/document.xml")
    body = ET.fromstring(document_xml).find(W + "body")
    if body is None:
        raise ValueError("DOCX 缺少 word/document.xml 的 w:body")
    items: list[dict[str, Any]] = []
    block_count = table_count = 0
    for index, element in enumerate(body):
        if element.tag == W + "p":
            images = [n for n in element.findall(f".//{A}blip") if n.get(R + "embed")]
            block_id = None
            if _text(element) or images:
                block_count += 1
                block_id = f"p-{block_count:04d}"
            line = plain_paragraph_text(element).strip()
            items.append({"index": index, "kind": "paragraph", "block_id": block_id,
                          "lines": [line] if line else [], "images": len(images)})
        elif element.tag == W + "tbl":
            block_count += 1
            table_count += 1
            lines = []
            for row in element.findall(W + "tr"):
                for cell in row.findall(W + "tc"):
                    for paragraph in cell.iter(W + "p"):
                        line = plain_paragraph_text(paragraph).strip()
                        if line:
                            lines.append(line)
            items.append({"index": index, "kind": "table", "block_id": f"table-{table_count:03d}",
                          "lines": lines, "images": 0})
    return items


# ——————————————————————————— 2026-10-01 追加：表格样式（形层）———————————————————————————
# 追加规则：本文件既有函数一个字节不改（K0 golden）；新能力只在文末追加。
def table_shading(path: "Path | str") -> dict[str, Any]:
    """每张表的样式摘要（按文档顺序编号 ``table-NNN``，与 ``parse_docx`` 的表 id 对齐）：
    表头底色（首行单元格 ``w:shd@w:fill`` 众数）、正文行底色、单元格段前/段后（twips→pt）、首行是否加粗、
    表级样式 id、表宽类型。只有格式，不含单元格文本。"""
    out: dict[str, Any] = {}
    with zipfile.ZipFile(path) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    body = root.find(f"{W}body")
    if body is None:
        return out
    for n, tbl in enumerate(body.iter(f"{W}tbl"), start=1):
        rows = tbl.findall(f"{W}tr")
        if not rows:
            continue

        def fills(tr: ET.Element) -> list[str]:
            vals = []
            for tc in tr.findall(f"{W}tc"):
                shd = tc.find(f"{W}tcPr/{W}shd")
                fill = _attr(shd, "fill") if shd is not None else None
                vals.append((fill or "none").upper() if fill not in (None, "auto") else "none")
            return vals

        def spacing(tr: ET.Element) -> tuple[list[int], list[int]]:
            before, after = [], []
            for p in tr.iter(f"{W}p"):
                sp = p.find(f"{W}pPr/{W}spacing")
                if sp is not None:
                    b, a = _attr(sp, "before"), _attr(sp, "after")
                    if b is not None and str(b).lstrip("-").isdigit():
                        before.append(int(b))
                    if a is not None and str(a).lstrip("-").isdigit():
                        after.append(int(a))
            return before, after

        def mode(vals: list[str]) -> str | None:
            return Counter(vals).most_common(1)[0][0] if vals else None

        head_fills = fills(rows[0])
        body_fills = [f for tr in rows[1:] for f in fills(tr)]
        hb, ha = spacing(rows[0])
        bb, ba = spacing(ET.Element("x")) if len(rows) < 2 else ([], [])
        for tr in rows[1:]:
            b2, a2 = spacing(tr)
            bb += b2
            ba += a2
        head_bold = [r.find(f"{W}rPr/{W}b") is not None for r in rows[0].iter(f"{W}r")]
        tbl_style = tbl.find(f"{W}tblPr/{W}tblStyle")
        tbl_w = tbl.find(f"{W}tblPr/{W}tblW")
        out[f"table-{n:03d}"] = {
            "header_fill": mode(head_fills), "header_fill_share": (round(sum(1 for f in head_fills if f != "none") / len(head_fills), 3)
                                                                   if head_fills else None),
            "body_fill": mode(body_fills), "header_bold_share": (round(sum(head_bold) / len(head_bold), 3) if head_bold else None),
            "header_before_pt": (round(statistics.median(hb) / 20, 1) if hb else None),
            "header_after_pt": (round(statistics.median(ha) / 20, 1) if ha else None),
            "cell_before_pt": (round(statistics.median(bb) / 20, 1) if bb else None),
            "cell_after_pt": (round(statistics.median(ba) / 20, 1) if ba else None),
            "style": _attr(tbl_style, "val") if tbl_style is not None else None,
            "width_type": _attr(tbl_w, "type") if tbl_w is not None else None,
            "rows": len(rows),
        }
    return out
