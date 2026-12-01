"""标题层级解析的回归测试。

治的是 N2：某市 96 个标题曾被解析成 10 个 L2 + 86 个 L3，`1.2` 嵌在 `1.1` 之下，
无编号的章标题被判成二级——`section_density` 因此只剩一个桶，实施型的一切实测数据全部失效。
根因是 `_heading_level` 先拿 styleId 的末位数字判级（某市的 styleId "2" 其实是 heading 1），
样式优先级压过了编号。本文件把「编号优先、样式兜底」这条口径钉死。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = HARNESS_ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from kb_vendor.ooxml_doc import (  # noqa: E402 —— K4：解析器单一真源在知识库，这里测 vendored 副本
    W,
    _classify_heading,
    _numbered_level,
    build_quality_report,
    parse_docx,
)

CASE_ROOT = HARNESS_ROOT / "assets" / "案例资源库"
某市 = HARNESS_ROOT / "projects" / "20260805_某铝业分区电价预测" / "输入" / "tpyrced_某铝业分区电价预测实施方案（详细）V4.docx"   # 2026-10-02 认可稿原件移入项目目录
某省 = (HARNESS_ROOT / "projects" / "20260728_某综合能源综合能源" / "输出"
        / "某综合能源配售电有限公司综合能源管理平台建设解决方案V3.docx")


@pytest.fixture()
def mixed_docx(tmp_path: Path) -> Path:
    """造一份把 Word 标题样式用错的小 docx——这正是某市终稿的形态。

    `1.1项目背景` 编号后无空格、且被套上 Heading 1 样式；`系统总体方案` 无编号但套 Heading 1；
    `3.2.1 核心字段清单` 三级编号。正确解析应完全按编号，样式只管无编号的那一条。
    """
    docx = pytest.importorskip("docx")
    document = docx.Document()
    def head(text: str, level: int) -> None:
        document.add_paragraph(text, style=f"Heading {level}")

    head("一、项目概况", 1)
    head("1.1项目背景", 1)          # 样式用错：编号说二级，样式说一级
    document.add_paragraph("本项目面向园区侧的用能治理，先交代背景再展开难点。")
    head("1.2实施难点", 2)          # 与 1.1 必须是兄弟，不能嵌进 1.1
    document.add_paragraph("难点集中在数据可得性与口径一致性两处。")
    head("系统总体方案", 1)          # 无编号：只能靠样式判成一级
    head("2.1系统建设思路", 2)
    document.add_paragraph("建设思路按数据、模型、应用三段推进。")
    head("三、数据采集与处理", 1)
    head("3.2结构化数据采集", 2)
    head("3.2.1 核心字段清单", 3)
    document.add_paragraph("字段按业务用途分组登记。")
    path = tmp_path / "混合层级.docx"
    document.save(str(path))
    return path


def test_numbered_level_reads_the_number_not_the_style() -> None:
    assert _numbered_level("一、项目概况") == 1
    assert _numbered_level("第三章 数据采集") == 1
    assert _numbered_level("1.1项目背景") == 2
    assert _numbered_level("4.10特征版本管理与一致性保障") == 2
    assert _numbered_level("3.2.1 核心字段清单") == 3
    # 正文首句以年份起头，不能被当成一级标题
    assert _numbered_level("2015年新一轮电力体制改革启动，售电侧逐步放开。") is None


def test_mixed_docx_levels_and_section_path(mixed_docx: Path) -> None:
    doc = parse_docx(mixed_docx)
    levels = {h["text"]: h["level"] for h in doc["headings"]}
    assert levels["一、项目概况"] == 1
    assert levels["1.1项目背景"] == 2, "编号说二级就是二级，Heading 1 样式不算数"
    assert levels["1.2实施难点"] == 2
    assert levels["系统总体方案"] == 1, "无编号标题按 Word outlineLvl 判，不跟着上一个编号走"
    assert levels["2.1系统建设思路"] == 2
    assert levels["3.2.1 核心字段清单"] == 3

    paths = {b["text"]: b["section_path"] for b in doc["blocks"] if b["type"] == "heading"}
    assert paths["1.1项目背景"] == ["一、项目概况", "1.1项目背景"]
    assert paths["1.2实施难点"] == ["一、项目概况", "1.2实施难点"], "1.2 与 1.1 是兄弟，不是子节"
    assert paths["2.1系统建设思路"] == ["系统总体方案", "2.1系统建设思路"]
    assert paths["3.2.1 核心字段清单"] == ["三、数据采集与处理", "3.2结构化数据采集", "3.2.1 核心字段清单"]

    sources = doc["statistics"]["heading_level_sources"]
    assert sources["numbering"] == 7 and sources["style"] == 1
    assert doc["heading_level_warnings"] == []


def test_undecidable_heading_falls_back_and_warns() -> None:
    """样式是标题但判不出级数时，取上一个编号标题的同级，并且必须留下 WARN。"""
    paragraph = ET.fromstring(
        f'<w:p xmlns:w="{W[1:-1]}"><w:pPr><w:pStyle w:val="标题体"/></w:pPr></w:p>'
    )
    styles = {"paragraph_styles": {"标题体": {"name": "标题", "outline_level": None}}}
    assert _classify_heading(paragraph, "过渡说明", styles, 2) == (2, "inferred")

    document = {
        "headings": [],
        "tables": [],
        "figures": [],
        "blocks": [],
        "revisions": {},
        "heading_level_warnings": [{"text": "过渡说明", "level": 2, "style_id": "标题体", "source": "inferred"}],
    }
    report = build_quality_report(document, {"key_metrics": {}, "detected": False})
    assert any(issue["code"] == "unnumbered_heading_level_inferred" for issue in report["issues"])


@pytest.mark.skipif(not 某市.exists(), reason="某市认可稿原件不在库中")
def test_baotou_has_at_least_ten_level_two_buckets() -> None:
    doc = parse_docx(某市)
    stats = doc["statistics"]
    assert stats["heading_level_counts"] == {"1": 7, "2": 40, "3": 49}
    density = stats["section_density"]
    assert len(density) >= 10, "实施型锚点的逐节密度必须分得开，只有一个桶等于没有数据"
    totals = {key: sum(bucket[key] for bucket in density.values())
              for key in ("paragraphs", "tables", "figures")}
    assert totals == {"paragraphs": stats["body_paragraphs"],
                      "tables": stats["tables"], "figures": stats["figures"]}, \
        "每一段/表/图必须且只能落进一个桶，否则密度不可用"


@pytest.mark.skipif(not 某省.exists(), reason="某省认可稿原件不在库中")
def test_jiangxi_levels_unchanged() -> None:
    """某省原本就是对的，修 N2 不得动它。"""
    doc = parse_docx(某省)
    assert doc["statistics"]["heading_level_counts"] == {"1": 7, "2": 36, "3": 8}


@pytest.mark.skipif(not (CASE_ROOT / "某铝业分区电价预测" / "结构.json").exists(),
                    reason="案例资源库未入库")
def test_ingested_library_reflects_the_fix() -> None:
    """光修脚本不算数——库里落盘的 结构.json 也必须是修后的。"""
    for case, expected in (("某铝业分区电价预测", {"1": 7, "2": 40, "3": 49}),
                           ("某综合能源综合能源管理平台", {"1": 7, "2": 36, "3": 8})):
        stats = json.loads((CASE_ROOT / case / "结构.json").read_text(encoding="utf-8"))["statistics"]
        assert stats["heading_level_counts"] == expected
        assert len(stats["section_density"]) >= 10
