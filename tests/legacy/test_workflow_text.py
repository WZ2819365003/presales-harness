"""钉住旧写作流程里的文本处理：清洗、单元切分、定点修订定位、篇幅建议。"""

from materials import workflow as w

TITLES = ["甲站只读接入", "乙站离线仿真"]
RAW = (
    "## 平台分层\n\n引子段。\n\n"
    "### 1.1.1 甲站只读接入\n\n甲站段落一。\n\n甲站段落二。\n\n"
    "### 二、乙站仿真\n\n乙站段落。"
)


def test_clean_strips_numbering_and_uses_planned_titles():
    body = w.clean(RAW, "平台分层", TITLES)
    assert [name for name, _ in w.blocks(body)] == ["lead", *TITLES]
    assert "1.1.1" not in body
    assert "二、" not in body


def test_clean_adds_missing_heading():
    assert w.clean("正文一段。", "资源现状").startswith("## 资源现状\n\n")


def test_clean_removes_determiner_self_reference():
    body = w.clean("## X\n\n本节的现金流判断。因此本节锁定口径。", "X")
    assert "本节" not in body
    assert "因此锁定口径" in body


def test_clean_normalizes_units():
    body = w.clean("## X\n\n价差 0.68 元每千瓦时，电量 48 万千瓦时。", "X")
    assert "0.68 元/kWh" in body
    assert "48 万 kWh" in body


def test_clean_keeps_wellformed_figure_marker_and_drops_broken_one():
    raw = "## X\n\n如下图所示。\n\n[图：审批流转 ｜ 横向流程]\n\n[FIGURE: 残缺标记]\n\n段落。"
    body = w.clean(raw, "X")
    assert w.FIGURE_MARK.findall(body) == [("审批流转", "横向流程")]
    assert "残缺标记" not in body


def test_blocks_and_join_roundtrip():
    body = w.clean(RAW, "平台分层", TITLES)
    assert w.join(w.blocks(body)).strip() == body.strip()


def test_locate_maps_line_numbers_to_units():
    body = w.clean(RAW, "平台分层", TITLES)
    lines = body.splitlines()
    unit2_line = lines.index("乙站段落。") + 1
    assert w.locate([f"❌ 第{unit2_line}行 x"], body, TITLES, None) == ["乙站离线仿真"]


def test_locate_returns_missing_units_when_titles_mismatch():
    body = "## 平台分层\n\n引子段。\n\n### 甲站只读接入\n\n段落。"
    assert w.locate(["开篇必须……"], body, TITLES, None) == ["乙站离线仿真"]


def test_locate_picks_enough_units_to_cover_length_gap():
    body = w.clean(RAW, "平台分层", TITLES)
    advice = "篇幅建议：约 20 字，目标约 1400 字，差约 1380 字；每单元约 630 字。"
    assert set(w.locate([advice], body, TITLES, None)) == set(TITLES)


def test_locate_picks_bare_unit_for_missing_figure():
    body = w.clean(RAW, "平台分层", TITLES)
    need = "需要插图：本小节至少插入 1 张示意图，现有 0 张。"
    assert len(w.locate([need], body, TITLES, None)) == 1


def test_length_advice_only_below_threshold():
    units = [{"标题": t} for t in TITLES]
    long_body = "## X\n\n" + "字" * 900
    short_body = "## X\n\n" + "字" * 100
    assert w.length_advice(long_body, 1000, units) is None
    advice = w.length_advice(short_body, 1000, units)
    assert advice is not None
    assert "差约 900 字" in advice
    assert w.length_advice(short_body, None, units) is None


def test_prose_han_ignores_tables():
    assert w.prose_han("中文\n| 表格 | 内容 |\n其余") == 4
