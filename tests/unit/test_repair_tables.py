"""Word 装配前修表格：列数和表头不一致的行（模型多写了“]”）会让装配崩溃。"""

from presales.publish.assemble import repair_tables


def test_stray_bracket_after_last_cell_is_dropped():
    body = "\n".join([
        "| 偏差情形 | 责任岗位 |",
        "|---|---|",
        "| 时间不一致 | 设备主管 |",
        "| 采集不一致 | 设备主管、供应商 |]",
        "",
        "后文。",
    ])  # fmt: skip
    fixed = repair_tables(body)
    assert "| 采集不一致 | 设备主管、供应商 |" in fixed and "|]" not in fixed
    assert "| 时间不一致 | 设备主管 |" in fixed, "列数对的行原样保留"
    assert fixed.endswith("后文。")


def test_extra_cells_with_content_are_merged_and_short_rows_padded():
    body = "| 甲 | 乙 |\n|---|---|\n| 1 | 2 | 3 |\n| 4 |"
    rows = repair_tables(body).split("\n")
    assert rows[2] == "| 1 | 2；3 |", "多出的内容并进最后一格，不丢字"
    assert rows[3] == "| 4 |  |"


def test_text_without_tables_is_unchanged():
    body = "正文第一段。\n\n[IMAGE_ASSET: 素材库/AI生图/fig11.png | 图]\n\n第二段。"
    assert repair_tables(body) == body
