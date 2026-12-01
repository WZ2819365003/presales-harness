"""① 提取：把文本栏、.md、Word、PPT、Excel 原样抽成文字块，每块记住出处。纯本地，不花钱。

旧格式（.doc / .ppt / .xls）先用 LibreOffice 转成新格式再提取；图片里的文字（扫描件）不处理。
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess  # noqa: S404 - 只调用本机 LibreOffice 做格式转换，参数固定
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
from pptx import Presentation
from pptx.shapes.autoshape import Shape
from pptx.shapes.graphfrm import GraphicFrame

from presales.intake.models import Block, BlockKind

MODERN = (".md", ".docx", ".pptx", ".xlsx")
LEGACY = {".doc": "docx", ".ppt": "pptx", ".xls": "xlsx"}
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_SHEET_ROWS = 200
_CONVERT_TIMEOUT = 120


class ExtractError(ValueError):
    """附件不能提取（格式不支持、文件损坏、超出限制）。"""


@dataclass(frozen=True)
class Limits:
    """输入限制（来自 config 的 intake）。"""

    max_files: int
    max_file_bytes: int
    max_text_chars: int


@dataclass(frozen=True)
class Raw:
    """一段还没编号的原文。"""

    file: str
    locator: str
    kind: BlockKind
    text: str


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if p.strip()]


def extract_text(text: str) -> Iterator[Raw]:
    """文本栏：按空行分段。"""
    for n, para in enumerate(_paragraphs(text), 1):
        yield Raw("文本栏", f"第 {n} 段", "text", para)


def extract_md(name: str, text: str) -> Iterator[Raw]:
    """Markdown：按标题切，标题下按空行分段；表格整块保留。"""
    heading, buffer, count = "（开头）", [], 0

    def flush() -> Iterator[Raw]:
        nonlocal count
        for para in _paragraphs("\n".join(buffer)):
            count += 1
            kind: BlockKind = "table" if para.lstrip().startswith("|") else "text"
            yield Raw(name, f"标题「{heading}」下第 {count} 段", kind, para)

    for line in text.replace("\r\n", "\n").split("\n"):
        match = _HEADING.match(line.strip())
        if match:
            yield from flush()
            buffer, count, heading = [], 0, match.group(2)
            yield Raw(name, f"标题「{heading}」", "heading", heading)
        else:
            buffer.append(line)
    yield from flush()


def _table_text(rows: list[list[str]]) -> str:
    return "\n".join(" | ".join(cell.strip() for cell in row) for row in rows if any(row))


def extract_docx(name: str, data: bytes) -> Iterator[Raw]:
    """Word：按正文顺序取段落和表格；位置写“标题「X」下第 n 段 / 第 n 张表”。

    Word 文件里没有页码（页码要排版后才有），所以用最近的标题定位。
    """
    document = Document(io.BytesIO(data))
    heading, para_no, table_no = "（开头）", 0, 0
    for child in document.iter_inner_content():
        if isinstance(child, Paragraph):
            text = child.text.strip()
            if not text:
                continue
            style = (child.style.name if child.style is not None else "") or ""
            if style.lower().startswith(("heading", "title")) or style.startswith("标题"):
                heading, para_no = text, 0
                yield Raw(name, f"标题「{heading}」", "heading", text)
                continue
            para_no += 1
            yield Raw(name, f"标题「{heading}」下第 {para_no} 段", "text", text)
        elif isinstance(child, Table):
            table_no += 1
            rows = [[cell.text for cell in row.cells] for row in child.rows]
            text = _table_text(rows)
            if text:
                yield Raw(name, f"第 {table_no} 张表（标题「{heading}」下）", "table", text)


def extract_pptx(name: str, data: bytes) -> Iterator[Raw]:
    """PPT：逐页取标题、正文、表格和备注。"""
    deck = Presentation(io.BytesIO(data))
    for page, slide in enumerate(deck.slides, 1):
        title_shape = slide.shapes.title
        for shape in slide.shapes:
            if isinstance(shape, GraphicFrame) and shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                yield Raw(name, f"第 {page} 页表格", "table", _table_text(rows))
            elif isinstance(shape, Shape) and shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if not text:
                    continue
                is_title = title_shape is not None and shape.shape_id == title_shape.shape_id
                kind: BlockKind = "heading" if is_title else "text"
                where = "标题" if is_title else "正文"
                yield Raw(name, f"第 {page} 页{where}", kind, text)
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            if notes is not None and notes.text.strip():
                yield Raw(name, f"第 {page} 页备注", "note", notes.text.strip())


def extract_xlsx(name: str, data: bytes) -> Iterator[Raw]:
    """Excel：每个工作表一块，每行前标行号；公式取上次计算的值。最多取前 200 行。"""
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    for sheet in book.worksheets:
        lines = []
        for row_no, row in enumerate(sheet.iter_rows(values_only=True), 1):
            if row_no > _SHEET_ROWS:
                lines.append(f"……（只取前 {_SHEET_ROWS} 行）")
                break
            cells = ["" if v is None else str(v) for v in row]
            if any(c.strip() for c in cells):
                lines.append(f"第{row_no}行: " + " | ".join(cells).rstrip(" |"))
        if lines:
            yield Raw(name, f"工作表「{sheet.title}」", "table", "\n".join(lines))
    book.close()


def convert_legacy(name: str, data: bytes) -> tuple[str, bytes]:
    """用 LibreOffice 把 .doc/.ppt/.xls 转成新格式。

    Raises:
        ExtractError: 本机没有 LibreOffice 或转换失败。
    """
    suffix = Path(name).suffix.lower()
    soffice = shutil.which("soffice")
    if soffice is None:
        raise ExtractError(f"{name} 是旧格式，需要先装 LibreOffice 转换，或另存为新格式再上传。")
    target = LEGACY[suffix]
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / f"input{suffix}"
        source.write_bytes(data)
        result = subprocess.run(  # noqa: S603
            [soffice, "--headless", "--convert-to", target, "--outdir", tmp, str(source)],
            capture_output=True, timeout=_CONVERT_TIMEOUT, check=False,
        )  # fmt: skip
        converted = Path(tmp) / f"input.{target}"
        if result.returncode != 0 or not converted.is_file():
            raise ExtractError(f"{name} 转换失败，请另存为 .{target} 再上传。")
        return f"{Path(name).stem}.{target}", converted.read_bytes()


def extract_file(name: str, data: bytes) -> list[Raw]:
    """按后缀提取一个附件。

    Raises:
        ExtractError: 格式不支持或文件损坏。
    """
    suffix = Path(name).suffix.lower()
    if suffix in LEGACY:
        _, data = convert_legacy(name, data)
        suffix = "." + LEGACY[suffix]
    try:
        if suffix == ".md":
            return list(extract_md(name, data.decode("utf-8-sig")))
        if suffix == ".docx":
            return list(extract_docx(name, data))
        if suffix == ".pptx":
            return list(extract_pptx(name, data))
        if suffix == ".xlsx":
            return list(extract_xlsx(name, data))
    except ExtractError:
        raise
    except Exception as error:  # noqa: BLE001 - 第三方解析库的错误五花八门，统一告诉用户文件坏了
        raise ExtractError(f"{name} 无法解析：{type(error).__name__}") from error
    raise ExtractError(f"{name}：只收 .md、.docx、.pptx、.xlsx（旧格式会自动转换）。")


def check_limits(text: str, files: list[tuple[str, bytes]], limits: Limits) -> None:
    """检查输入限制。

    Raises:
        ExtractError: 超出限制。
    """
    if len(text) > limits.max_text_chars:
        raise ExtractError(f"文本栏 {len(text)} 字，超过上限 {limits.max_text_chars} 字。")
    if len(files) > limits.max_files:
        raise ExtractError(f"一次最多 {limits.max_files} 个附件，收到 {len(files)} 个。")
    for name, data in files:
        if len(data) > limits.max_file_bytes:
            mb = limits.max_file_bytes // (1024 * 1024)
            raise ExtractError(f"{name} 超过单个附件上限 {mb} MB。")
        if Path(name).suffix.lower() not in (*MODERN, *LEGACY):
            raise ExtractError(f"{name}：只收 .md、.docx、.pptx、.xlsx（及旧格式）。")
    if not text.strip() and not files:
        raise ExtractError("请填写文本栏或上传至少一个附件。")


def extract_all(text: str, files: list[tuple[str, bytes]], limits: Limits) -> list[Block]:
    """提取全部输入并统一编号（S001 起）。

    Args:
        text: 文本栏内容。
        files: (文件名, 内容) 列表。
        limits: 输入限制。

    Returns:
        编好号的提取块。

    Raises:
        ExtractError: 超出限制或有附件不能提取。
    """
    check_limits(text, files, limits)
    raws = list(extract_text(text))
    for name, data in files:
        raws += extract_file(name, data)
    return [
        Block(id=f"S{n:03}", file=r.file, locator=r.locator, kind=r.kind, text=r.text)
        for n, r in enumerate(raws, 1)
    ]
