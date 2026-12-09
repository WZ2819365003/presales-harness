"""档位三项下限（重构计划第 5 版 3.2）：正文字、实际页数、有效图。

口径：
- 正文字：只数正文段落的汉字，不数标题、表格、图注表注（按样式或“图5-1 …”文字认）；
- 实际页数：LibreOffice 渲染成 PDF 后数页；渲染失败记为“页数未核实”，不当成内容不足；
- 有效图：宽或高 ≥ 3 cm 的图，同一张只算一次。

不达标时不自动降档：写作阶段先按缺口找原因、补写最薄的几节一次（见 pipeline.materials），
暂存 Word 再实测一遍；仍不够就照原档交付，把缺口和原因写进运行记录。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from presales.domain.text import HAN

MINIMUMS = {"简版": (2500, 5, 2), "中版": (10000, 12, 6), "详版": (25000, 40, 25)}
"""档位 → (正文字, 实际页数, 有效图)。"""
MARGIN = 1.05
"""写作阶段按 Word 下限多留 5%：Markdown 估算和 Word 实测有出入。"""
MIN_IMAGE_EMU = 1_080_000
"""3 cm（1 cm = 360000 EMU）。"""
RENDER_TIMEOUT = 240
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_SKIP_STYLES = re.compile(r"heading|title|caption|toc|标题|题注|目录", re.I)
_CAPTION = re.compile(r"^\s*[图表]\s*[\d一二三四五六七八九十]+(?:\s*[-—－.．]\s*\d+)?\s")
"""图注、表注（如“图5-1 稳定年收益与成本构成”）：生成器没给题注样式，按文字认。"""
CAPTION_MAX = 60
_MARKS = re.compile(r"^\s*(#|\||\[(TABLE|FIGURE|IMAGE_ASSET|FORMULA)|```)", re.I)
_SOFFICE = ("soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice")


@dataclass(frozen=True)
class Measure:
    """一份 Word 的三项实测。pages 为 None 表示渲染失败（页数未核实）。"""

    chars: int
    pages: int | None
    images: int
    render_error: str | None = None


def markdown_chars(body: str) -> int:
    """Markdown 正文的汉字数：去掉标题、表格、图表标记和公式块（写作阶段的估算）。"""
    kept, fenced = [], False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced and not _MARKS.match(line):
            kept.append(line)
    return len(HAN.findall("".join(kept)))


def shortfalls(measure: Measure, tier: str) -> list[dict[str, Any]]:
    """没达到的下限：[{项, 实测, 下限}]。页数未核实不算缺口。"""
    if tier not in MINIMUMS:
        return []
    chars, pages, images = MINIMUMS[tier]
    rows = [("正文字", measure.chars, chars), ("实际页数", measure.pages, pages),
            ("有效图", measure.images, images)]  # fmt: skip
    return [
        {"项": name, "实测": got, "下限": need}
        for name, got, need in rows
        if got is not None and got < need
    ]


def _body_chars(document: ElementTree.Element) -> int:
    body = document.find(f"{_W}body")
    if body is None:
        return 0
    total = 0
    for paragraph in body.findall(f"{_W}p"):  # 只看顶层段落：表格里的段落不算
        style = paragraph.find(f"{_W}pPr/{_W}pStyle")
        if style is not None and _SKIP_STYLES.search(style.get(f"{_W}val") or ""):
            continue
        text = "".join(t.text or "" for t in paragraph.iter(f"{_W}t"))
        if len(text) <= CAPTION_MAX and _CAPTION.match(text):
            continue
        total += len(HAN.findall(text))
    return total


def _images(archive: ZipFile, document: ElementTree.Element) -> int:
    rels = ElementTree.fromstring(archive.read("word/_rels/document.xml.rels"))  # noqa: S314
    targets = {r.get("Id"): r.get("Target") or "" for r in rels.iter(f"{_REL}Relationship")}
    seen = set()
    for drawing in document.iter(f"{_W}drawing"):
        extent = drawing.find(f".//{_WP}extent")
        blip = drawing.find(f".//{_A}blip")
        if extent is None or blip is None:
            continue
        if max(int(extent.get("cx") or 0), int(extent.get("cy") or 0)) < MIN_IMAGE_EMU:
            continue
        target = targets.get(blip.get(f"{_R}embed"), "")
        name = "word/" + target.removeprefix("/word/").removeprefix("./")
        try:
            seen.add(hashlib.sha256(archive.read(name)).hexdigest())
        except KeyError:
            seen.add(target)
    return len(seen)


def _pages(word: Path) -> tuple[int | None, str | None]:
    binary = next((b for b in (shutil.which(_SOFFICE[0]), _SOFFICE[1]) if b and Path(b).exists()),
                  None)  # fmt: skip
    if binary is None:
        return None, "本机没有 LibreOffice"
    with tempfile.TemporaryDirectory() as folder:
        try:
            subprocess.run(  # noqa: S603 - 固定程序和参数
                [binary, "--headless", "--convert-to", "pdf", "--outdir", folder, str(word)],
                check=True, capture_output=True, timeout=RENDER_TIMEOUT,
                env={"HOME": folder, "PATH": "/usr/bin:/bin"},
            )  # fmt: skip
        except (OSError, subprocess.SubprocessError) as error:
            return None, f"渲染失败：{type(error).__name__}"
        pdf = Path(folder) / (word.stem + ".pdf")
        if not pdf.is_file():
            return None, "渲染没有产出 PDF"
        count = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", pdf.read_bytes()))
        return (count or None), (None if count else "PDF 里数不到页")


def measure(word: Path) -> Measure:
    """实测一份 Word 的正文字、页数（LibreOffice）和有效图。"""
    try:
        with ZipFile(word) as archive:
            document = ElementTree.fromstring(archive.read("word/document.xml"))  # noqa: S314
            chars, images = _body_chars(document), _images(archive, document)
    except (OSError, BadZipFile, KeyError, ElementTree.ParseError) as error:
        return Measure(0, None, 0, f"Word 读不了：{type(error).__name__}")
    pages, error = _pages(word)
    return Measure(chars, pages, images, error)


def record(measure: Measure, tier: str) -> dict[str, Any]:
    """写进运行记录的实测结果。"""
    gaps = shortfalls(measure, tier)
    return {
        "档位": tier,
        "下限": dict(zip(("正文字", "实际页数", "有效图"), MINIMUMS.get(tier, ()), strict=False)),
        "实测": asdict(measure),
        "缺口": gaps,
        "页数未核实": measure.pages is None,
        "达标": not gaps,
    }


def summary(result: Mapping[str, Any]) -> str:
    """一句话结论（运行事件用）。"""
    got = result["实测"]
    pages = "页数未核实" if got["pages"] is None else f"{got['pages']} 页"
    text = f"{result['档位']}实测：正文约 {got['chars']} 字、{pages}、有效图 {got['images']} 张"
    if result["缺口"]:
        gaps = (f"{g['项']} {g['实测']}/{g['下限']}" for g in result["缺口"])
        text += "；未达下限：" + "、".join(gaps)
    return text
