"""档位三项下限：正文字只数正文段落，图按 3 cm 和去重数，渲染失败记“页数未核实”。"""

from docx import Document
from docx.shared import Cm

from presales.gates import minimums


def test_markdown_estimate_skips_headings_tables_marks_and_formulas():
    body = "\n".join([
        "## 标题不算", "正文五个字", "| 表格 | 不算 |", "[TABLE: 表题不算]",
        "[IMAGE_ASSET: a.png | 图题不算]", "```formula", "公式不算", "```", "再三个",
    ])  # fmt: skip
    assert minimums.markdown_chars(body) == 8


def test_word_measure_counts_body_and_distinct_large_images(tmp_path):
    from PIL import Image

    picture = tmp_path / "a.png"
    Image.new("RGB", (40, 40), "blue").save(picture)
    other = tmp_path / "b.png"
    Image.new("RGB", (40, 40), "red").save(other)
    doc = Document()
    doc.add_heading("标题不算", level=1)
    doc.add_paragraph("正文一共九个汉字吧")
    doc.add_paragraph("图5-1 稳定年收益与成本构成")  # 无题注样式的图注：按文字认出来，不算
    doc.add_paragraph("表3 关键参数")
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "表格里的字不算"
    doc.add_picture(str(picture), width=Cm(5))
    doc.add_picture(str(picture), width=Cm(5))  # 同一张图只算一次
    doc.add_picture(str(other), width=Cm(2))  # 太小不算
    word = tmp_path / "x.docx"
    doc.save(word)
    measured = minimums.measure(word)
    assert measured.chars == 9 and measured.images == 1
    assert measured.pages is None or measured.pages >= 1


def test_render_failure_is_unverified_not_a_shortfall():
    measured = minimums.Measure(chars=12000, pages=None, images=8, render_error="渲染失败")
    result = minimums.record(measured, "中版")
    assert result["页数未核实"] is True and result["达标"] is True
    short = minimums.record(minimums.Measure(3000, 6, 1), "中版")
    assert {g["项"] for g in short["缺口"]} == {"正文字", "实际页数", "有效图"}
    assert minimums.record(minimums.Measure(3000, 6, 2), "简版")["达标"] is True
