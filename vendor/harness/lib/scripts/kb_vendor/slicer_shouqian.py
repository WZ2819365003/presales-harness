#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""售前方言切片器：把案例目录按节切成一段一个 md，存到 `<案例>/切片/`。

**原样迁入**自 `通用售前方案Harness/lib/scripts/slice_case.py`（sha256 前缀 17dc67ce406f，2026-10-01）。
输出逐字节锁定于 K0 golden；投标方言见 `slicer_toubiao.py`。原 CLI 已去掉。

（以下为原文档说明）


**为什么要切片**：写作子代理需要的"成品颗粒度标尺"是**整节成品**——这一节写了几段、
段落怎么起、表放在第几步、图插在哪两段之间。`写作画像.json` 里的四条正则计数给不了这些，
只有把整节原样吐出来才给得了。切片是 `fetch_reference.py` 的数据底座。

**切到几级**：由案例自身的结构决定，不看案例类型标签。
三级标题数 / 二级标题数 ≥ 0.5 判为"可交付内容切三级"的实施型稿（某市 49/40），
否则按二级切（某省 8/36）。二级节下没有三级节的，整节自成一片——
这就是"实施型二级无三级则按二级"。可用 `--depth` 手工覆盖。

**输入**：`结构.json` / `表格.json` / `图表.json`（已由 docx_case_ingest 入库）。不重解析 docx。

用法：
  python3 lib/scripts/slice_case.py                       # 切库里全部案例
  python3 lib/scripts/slice_case.py --case 某综合能源综合能源管理平台
  python3 lib/scripts/slice_case.py --case 某铝业分区电价预测 --depth 3
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SLICE_DIRNAME = "切片"

HAN = re.compile(r"[一-鿿]")
UNSAFE = re.compile(r'[\\/:*?"<>|\n\r\t　]+')
DEPTH3_RATIO = 0.5


def safe_name(text: str, limit: int = 36) -> str:
    return (UNSAFE.sub("", text).strip() or "段")[:limit]


def han_count(text: str) -> int:
    return len(HAN.findall(text))


def _escape_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", "<br>").strip()


def table_markdown(table: dict[str, Any]) -> str:
    rows = table.get("rows") or []
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    padded = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(_escape_cell(cell) for cell in padded[0]) + " |",
             "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines.extend("| " + " | ".join(_escape_cell(cell) for cell in row) + " |" for row in padded[1:])
    return "\n".join(lines)


def decide_depth(headings: list[dict[str, Any]]) -> int:
    """按案例自身的切分深度判该切到几级。"""
    level2 = sum(1 for h in headings if h["level"] == 2)
    level3 = sum(1 for h in headings if h["level"] == 3)
    if level2 and level3 / level2 >= DEPTH3_RATIO:
        return 3
    return 2


def build_units(structure: dict[str, Any], tables: dict[str, dict[str, Any]],
                figures_by_block: dict[str, list[dict[str, Any]]], depth: int) -> list[dict[str, Any]]:
    """按「层级 ≤ depth 的标题」切单元，单元内容到下一个同类标题为止。"""
    units: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    # 图题/表题在 Word 里本身也是一个段落。它们已经由 [TABLE:]/[IMAGE_ASSET:] 标记携带，
    # 再当正文段输出会重复一遍，还会把段数算多——这里按题名原样剔除。
    captions = {t.get("caption", "").strip() for t in tables.values() if t.get("caption")}
    captions |= {f.get("caption", "").strip() for figs in figures_by_block.values()
                 for f in figs if f.get("caption")}

    def new_unit(block: dict[str, Any]) -> dict[str, Any]:
        return {
            "level": block["heading_level"],
            "title": block["text"],
            "path": list(block["section_path"]),
            "lines": [],
            "paragraphs": 0,
            "figures": 0,
            "tables": 0,
            "chars": 0,
        }

    for block in structure["blocks"]:
        kind = block["type"]
        if kind == "heading" and block["heading_level"] <= depth:
            current = new_unit(block)
            units.append(current)
            continue
        if current is None:
            continue
        if kind == "heading":
            current["lines"].append("#" * block["heading_level"] + " " + block["text"])
            continue
        if kind == "table":
            table = tables.get(block.get("table_id", ""), {})
            caption = block.get("caption") or table.get("caption") or "表"
            current["lines"].append(f"[TABLE: {caption}]")
            markdown = table_markdown(table)
            if markdown:
                current["lines"].append(markdown)
            current["tables"] += 1
            continue
        text = block.get("text", "")
        if text and text.strip() in captions:
            text = ""
        if text:
            prefix = "- " if block.get("list") else ""
            current["lines"].append(prefix + text)
            current["paragraphs"] += 1
            current["chars"] += han_count(text)
        for figure in figures_by_block.get(block["id"], []):
            caption = figure.get("caption") or figure.get("filename", "")
            current["lines"].append(f"[IMAGE_ASSET: media/{figure['filename']} | {caption}]")
            current["figures"] += 1
    return units


def render_unit(case_id: str, seq: int, unit: dict[str, Any]) -> str:
    crumb = " > ".join(unit["path"]) or unit["title"]
    head = (f"<!-- 案例:{case_id} | 序号:{seq:04d} | 层级:H{unit['level']} | "
            f"字数:{unit['chars']} | 段:{unit['paragraphs']} | 图:{unit['figures']} | 表:{unit['tables']} -->")
    body = "\n\n".join(line for line in unit["lines"] if line.strip())
    return f"{head}\n# 路径：{crumb}\n\n{body}\n".replace("\n\n\n", "\n\n")


def slice_case(case_dir: Path, depth: int | None = None) -> dict[str, Any]:
    case_id = case_dir.name
    structure = json.loads((case_dir / "结构.json").read_text(encoding="utf-8"))
    tables = {t["id"]: t for t in json.loads((case_dir / "表格.json").read_text(encoding="utf-8"))}
    figures_by_block: dict[str, list[dict[str, Any]]] = {}
    for figure in json.loads((case_dir / "图表.json").read_text(encoding="utf-8")):
        figures_by_block.setdefault(figure["block_id"], []).append(figure)

    used_depth = depth or decide_depth(structure["headings"])
    units = build_units(structure, tables, figures_by_block, used_depth)

    out = case_dir / SLICE_DIRNAME
    if out.exists():
        for old in out.glob("*.md"):
            old.unlink()
    out.mkdir(parents=True, exist_ok=True)

    rows = []
    for seq, unit in enumerate(units, start=1):
        filename = f"{seq:04d}_{safe_name(unit['title'])}.md"
        (out / filename).write_text(render_unit(case_id, seq, unit), encoding="utf-8")
        rows.append((seq, unit, filename))

    index = [f"# {case_id} · 切片索引（共 {len(rows)} 片，按 H{used_depth} 及以上切）", "",
             "> `fetch_reference.py --case <案例> --unit <标题或序号>` 按本索引取整片全文。", "",
             "| 序号 | 层级 | 路径 | 字数 | 段 | 图 | 表 | 文件 |",
             "|---|---|---|---|---|---|---|---|"]
    for seq, unit, filename in rows:
        crumb = " > ".join(unit["path"])
        index.append(f"| {seq:04d} | H{unit['level']} | {crumb} | {unit['chars']} | "
                     f"{unit['paragraphs']} | {unit['figures']} | {unit['tables']} | {filename} |")
    (out / "_索引.md").write_text("\n".join(index) + "\n", encoding="utf-8")

    return {"case_id": case_id, "depth": used_depth, "slices": len(rows),
            "chars": sum(u["chars"] for _, u, _ in rows),
            "figures": sum(u["figures"] for _, u, _ in rows),
            "tables": sum(u["tables"] for _, u, _ in rows)}
