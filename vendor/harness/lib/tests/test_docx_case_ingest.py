from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from kb_vendor.ooxml_doc import (  # noqa: E402 —— K4：解析器单一真源在知识库，这里测 vendored 副本
    build_case_resources,
    build_quality_report,
    compare_baseline,
    extract_cost_benefit_structure,
    parse_docx,
)


DOCUMENT_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
 xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math">
 <w:body>
  <w:p><w:pPr><w:pStyle w:val="1"/></w:pPr><w:r><w:t>六、成本与收益测算</w:t></w:r></w:p>
  <w:p><w:pPr><w:pStyle w:val="2"/></w:pPr><w:r><w:t>6.1 测算口径与依据</w:t></w:r></w:p>
  <w:p><w:r><w:t>据此，新增建设投资估算2,735万元。本项目先明确边界，再列示参数与计算过程。</w:t></w:r></w:p>
  <w:p><w:del><w:r><w:delText>已删除表述</w:delText></w:r></w:del><w:ins><w:r><w:t>修订后表述</w:t></w:r></w:ins></w:p>
  <w:p><w:r><w:t>表6-1 建设投资明细</w:t></w:r></w:p>
  <w:tbl>
   <w:tr><w:tc><w:p><w:r><w:t>预算项目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>金额/万元</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>综合能源管理平台开发</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>420.00</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>增量收益口径投资合计</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2,774.99</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>总收益口径投资合计</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>11,183.79</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
  <w:p><w:pPr><w:pStyle w:val="2"/></w:pPr><w:r><w:t>6.4 收益测算</w:t></w:r></w:p>
  <w:p><w:r><w:t>表6-2 收益测算工程系数</w:t></w:r></w:p>
  <w:tbl>
   <w:tr><w:tc><w:p><w:r><w:t>归类</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>参数</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>取值</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>取值来源</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>储能</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>效率</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>0.88</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>工程取值</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
  <w:tbl>
   <w:tr><w:tc><w:p><m:oMath><m:r><m:t>R=Q×δ</m:t></m:r></m:oMath></w:p></w:tc><w:tc><w:p><w:r><w:t>式（6-1）</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>R——代理售电优化年收益（万元）</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
  <w:p><w:r><w:drawing><wp:inline><a:graphic><a:graphicData><a:blip r:embed="rId1"/></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>
  <w:p><w:r><w:t>图6-1 投资与收益构成</w:t></w:r></w:p>
  <w:p><w:pPr><w:pStyle w:val="2"/></w:pPr><w:r><w:t>6.6 现金流与投资回收</w:t></w:r></w:p>
  <w:p><w:r><w:t>测算显示，增量收益口径静态投资回收期3.33年。按8%折现率计算的净现值为正3,620.20万元。总收益口径静态投资回收期4.98年，净现值为正7,640.85万元。</w:t></w:r></w:p>
  <w:p><w:r><w:t>表6-3 稳定运营期年净收益汇总</w:t></w:r></w:p>
  <w:tbl>
   <w:tr><w:tc><w:p><w:r><w:t>项目</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>总收益口径</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>增量收益口径</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>年收益合计</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2,752.12</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>1,100.80</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>减：年运营支出合计</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>229.24</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>103.11</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>年净收益</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>2,522.88</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>997.69</w:t></w:r></w:p></w:tc></w:tr>
   <w:tr><w:tc><w:p><w:r><w:t>投资回报率</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>4.98年</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>3.33年</w:t></w:r></w:p></w:tc></w:tr>
  </w:tbl>
  <w:p><w:r><w:t>增量收益口径净现值正3,620万元，总收益口径净现值正7,641万元。</w:t></w:r></w:p>
  <w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>
 </w:body>
</w:document>
"""

STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
 <w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:eastAsia="宋体"/><w:sz w:val="21"/></w:rPr></w:rPrDefault></w:docDefaults>
 <w:style w:type="paragraph" w:styleId="1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>
 <w:style w:type="paragraph" w:styleId="2"><w:name w:val="heading 2"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr><w:rPr><w:b/><w:sz w:val="28"/></w:rPr></w:style>
</w:styles>
"""

RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/figure.png"/>
</Relationships>
"""


@pytest.fixture()
def sample_docx(tmp_path: Path) -> Path:
    path = tmp_path / "终稿.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", DOCUMENT_XML)
        zf.writestr("word/styles.xml", STYLES_XML)
        zf.writestr("word/_rels/document.xml.rels", RELS_XML)
        zf.writestr("word/media/figure.png", b"\x89PNG\r\n\x1a\n")
    return path


def test_parse_docx_preserves_reading_order_and_structure(sample_docx: Path) -> None:
    doc = parse_docx(sample_docx)

    assert [h["text"] for h in doc["headings"]] == [
        "六、成本与收益测算",
        "6.1 测算口径与依据",
        "6.4 收益测算",
        "6.6 现金流与投资回收",
    ]
    assert doc["tables"][0]["caption"] == "表6-1 建设投资明细"
    assert doc["tables"][2]["kind"] == "formula"
    assert doc["figures"][0]["caption"] == "图6-1 投资与收益构成"
    assert doc["page_setup"]["width_twips"] == 11906
    assert doc["styles"]["defaults"]["east_asia_font"] == "宋体"
    assert doc["revisions"] == {"insertions": 1, "deletions": 1, "moves_from": 0, "moves_to": 0}
    assert any(block.get("text") == "修订后表述" for block in doc["blocks"])
    assert not any("已删除表述" in block.get("text", "") for block in doc["blocks"])


def test_build_case_resources_writes_markdown_media_and_profiles(sample_docx: Path, tmp_path: Path) -> None:
    doc = parse_docx(sample_docx)
    (tmp_path / "index.json").write_text(
        json.dumps({"version": 1, "cases": [], "pending_cases": [{"case_id": "测试案例"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    baseline = tmp_path / "草稿.md"
    baseline.write_text(
        "## 测算口径与依据\n\n综合能源管理平台开发投资380.00万元。\n\n"
        "## 现金流与投资回收\n\n静态投资回收期3.29年。\n",
        encoding="utf-8",
    )

    result = build_case_resources(
        doc,
        tmp_path / "案例",
        case_id="测试案例",
        case_type="综合能源管理平台",
        baseline=baseline,
    )

    markdown = (tmp_path / "案例" / "原文.md").read_text(encoding="utf-8")
    assert "# 六、成本与收益测算" in markdown
    assert "| 综合能源管理平台开发 | 420.00 |" in markdown
    assert "![图6-1 投资与收益构成](media/figure.png)" in markdown
    assert (tmp_path / "案例" / "media" / "figure.png").exists()
    assert (tmp_path / "案例" / "专项结构.json").exists()
    assert (tmp_path / "案例" / "差异报告.md").exists()
    manifest = json.loads((tmp_path / "案例" / "manifest.json").read_text(encoding="utf-8"))
    assert "原文.md" in manifest["artifacts"]
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index["pending_cases"] == []
    assert result["case_id"] == "测试案例"


def test_cost_structure_diff_and_quality_keep_final_values(sample_docx: Path, tmp_path: Path) -> None:
    doc = parse_docx(sample_docx)
    cost = extract_cost_benefit_structure(doc)
    baseline = tmp_path / "草稿.md"
    baseline.write_text("平台开发投资380.00万元，静态投资回收期3.29年。", encoding="utf-8")
    diff = compare_baseline(doc, baseline)
    quality = build_quality_report(doc, cost)

    assert cost["detected"] is True
    assert cost["roles"]["investment_tables"][0]["caption"] == "表6-1 建设投资明细"
    assert cost["roles"]["parameter_tables"][0]["caption"] == "表6-2 收益测算工程系数"
    assert cost["key_metrics"]["incremental_investment"]["value"] == 2774.99
    assert cost["key_metrics"]["payback_period"]["value"] == 3.33
    assert cost["scope_metrics"]["total"]["investment"]["value"] == 11183.79
    assert cost["scope_metrics"]["total"]["annual_net_income"]["value"] == 2522.88
    assert cost["scope_metrics"]["incremental"]["npv"]["value"] == 3620.20
    assert cost["formula_pairs"][0]["equation_no"] == "6-1"
    assert any(change["before"] == "3.29" and change["after"] == "3.33" for change in diff["numeric_changes"])
    assert any(issue["code"] == "investment_value_conflict" for issue in quality["issues"])
    assert any(issue["code"] == "metric_term_unit_mismatch" for issue in quality["issues"])
    assert any(issue["code"] == "tracked_changes_present" for issue in quality["issues"])
    assert not any(issue["code"] == "heading_number_spacing" for issue in quality["issues"])


def test_directory_baseline_uses_precise_latest_draft_metrics(sample_docx: Path, tmp_path: Path) -> None:
    doc = parse_docx(sample_docx)
    baseline = tmp_path / "草稿"
    baseline.mkdir()
    (baseline / "00_摘要.md").write_text("总投资约11,144万元，回收期约5年。", encoding="utf-8")
    (baseline / "05_成本与收益测算.md").write_text(
        "# 五、成本与收益测算\n| 增量收益口径投资合计 | 2,316.00 |",
        encoding="utf-8",
    )
    (baseline / "06_成本与收益测算.md").write_text(
        "# 六、成本与收益测算\n"
        "| 综合能源管理平台开发 | 380.00 |\n"
        "| 增量收益口径投资合计 | 2,734.99 |\n"
        "| 总收益口径投资合计 | 11,143.79 |\n"
        "增量收益口径静态投资回收期 **3.29 年**，净现值为正 **3,660.20 万元**。"
        "总收益口径静态投资回收期 **4.96 年**，净现值为正 **7,680.85 万元**。",
        encoding="utf-8",
    )

    diff = compare_baseline(doc, baseline)

    changes = {item["field"]: item for item in diff["numeric_changes"]}
    assert not any(path.endswith("05_成本与收益测算.md") for path in diff["baseline_files"])
    assert any(path.endswith("06_成本与收益测算.md") for path in diff["baseline_files"])
    assert changes["platform_capex"]["before"] == "380.00"
    assert changes["incremental_investment"]["before"] == "2734.99"
    assert changes["total_investment"]["before"] == "11143.79"
    assert changes["payback_period"]["before"] == "3.29"
    assert changes["npv"]["before"] == "3660.20"


def test_case_output_refuses_implicit_overwrite(sample_docx: Path, tmp_path: Path) -> None:
    doc = parse_docx(sample_docx)
    output = tmp_path / "案例"
    build_case_resources(doc, output, case_id="测试案例", case_type="测试")

    with pytest.raises(FileExistsError):
        build_case_resources(doc, output, case_id="测试案例", case_type="测试")


def test_force_only_rebuilds_matching_generated_case(sample_docx: Path, tmp_path: Path) -> None:
    doc = parse_docx(sample_docx)
    output = tmp_path / "案例"
    build_case_resources(doc, output, case_id="测试案例", case_type="测试")
    build_case_resources(doc, output, case_id="测试案例", case_type="测试", force=True)
    assert json.loads((output / "manifest.json").read_text(encoding="utf-8"))["case_id"] == "测试案例"

    ordinary = tmp_path / "普通目录"
    ordinary.mkdir()
    (ordinary / "用户文件.txt").write_text("不得删除", encoding="utf-8")
    with pytest.raises(ValueError, match="拒绝覆盖非案例目录"):
        build_case_resources(doc, ordinary, case_id="测试案例", case_type="测试", force=True)
    assert (ordinary / "用户文件.txt").read_text(encoding="utf-8") == "不得删除"
