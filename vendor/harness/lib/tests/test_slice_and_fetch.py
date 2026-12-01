"""切片 → 取参 → 按块型召回，三段链路的回归测试。

治的是 N3：子代理拿到的「写法参照」曾经只是四条 trivial 正则挑出来的三四百字。
标尺必须是整节成品，且取料要有确定的、可复现的入口。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = HARNESS_ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import fetch_reference  # noqa: E402
import retrieve_format_reference as rfr  # noqa: E402
from kb_vendor import slicer_shouqian as slice_case  # noqa: E402 —— K4：切片器单一真源在知识库（vendored 副本）

CASE_ROOT = HARNESS_ROOT / "assets" / "案例资源库"
SAMPLE_ROOT = HARNESS_ROOT / "assets" / "写法样板库"
某省 = "某综合能源综合能源管理平台"
某市 = "某铝业分区电价预测"


def _build_fake_case(root: Path) -> Path:
    """造一个两章的小案例：一章有三级节、一章没有，用来验「二级无三级则按二级」。"""
    case = root / "样例案例"
    case.mkdir(parents=True)
    blocks = [
        {"id": "p-0001", "type": "heading", "heading_level": 1, "text": "一、总体",
         "section_path": ["一、总体"], "list": False},
        {"id": "p-0002", "type": "paragraph", "text": "本章交代总体安排。",
         "section_path": ["一、总体"], "list": False},
        {"id": "p-0003", "type": "heading", "heading_level": 2, "text": "1.1 建设思路",
         "section_path": ["一、总体", "1.1 建设思路"], "list": False},
        {"id": "p-0004", "type": "paragraph", "text": "思路按三段推进，先数据后模型。",
         "section_path": ["一、总体", "1.1 建设思路"], "list": False},
        {"id": "table-001", "type": "table", "table_id": "table-001", "caption": "表1-1 分工",
         "section_path": ["一、总体", "1.1 建设思路"]},
        {"id": "p-0005", "type": "paragraph", "text": "表1-1 分工",
         "section_path": ["一、总体", "1.1 建设思路"], "list": False},
        {"id": "p-0006", "type": "heading", "heading_level": 1, "text": "二、采集",
         "section_path": ["二、采集"], "list": False},
        {"id": "p-0007", "type": "heading", "heading_level": 2, "text": "2.1 结构化采集",
         "section_path": ["二、采集", "2.1 结构化采集"], "list": False},
        {"id": "p-0008", "type": "paragraph", "text": "二级节自己的引子段。",
         "section_path": ["二、采集", "2.1 结构化采集"], "list": False},
        {"id": "p-0009", "type": "heading", "heading_level": 3, "text": "2.1.1 字段清单",
         "section_path": ["二、采集", "2.1 结构化采集", "2.1.1 字段清单"], "list": False},
        {"id": "p-0010", "type": "paragraph", "text": "字段逐项登记业务用途。",
         "section_path": ["二、采集", "2.1 结构化采集", "2.1.1 字段清单"], "list": False},
    ]
    headings = [{"id": b["id"], "level": b["heading_level"], "text": b["text"]}
                for b in blocks if b["type"] == "heading"]
    # 三级 1 个 / 二级 2 个 → 比值 0.5，自动判为切三级
    (case / "结构.json").write_text(json.dumps(
        {"blocks": blocks, "headings": headings, "outline": [], "statistics": {}},
        ensure_ascii=False), encoding="utf-8")
    (case / "表格.json").write_text(json.dumps(
        [{"id": "table-001", "caption": "表1-1 分工", "rows": [["角色", "职责"], ["甲", "牵头"]]}],
        ensure_ascii=False), encoding="utf-8")
    (case / "图表.json").write_text(json.dumps(
        [{"block_id": "p-0004", "filename": "image1.png", "caption": "图1-1 总体框架"}],
        ensure_ascii=False), encoding="utf-8")
    return case


def test_slice_cuts_at_third_level_and_keeps_tables_and_figures(tmp_path: Path) -> None:
    case = _build_fake_case(tmp_path)
    result = slice_case.slice_case(case)

    assert result["depth"] == 3, "三级/二级 ≥ 0.5 应判为实施型切法"
    names = sorted(p.name for p in (case / "切片").glob("[0-9]*.md"))
    assert names == ["0001_一、总体.md", "0002_1.1 建设思路.md", "0003_二、采集.md",
                     "0004_2.1 结构化采集.md", "0005_2.1.1 字段清单.md"]

    body = (case / "切片" / "0002_1.1 建设思路.md").read_text(encoding="utf-8")
    assert "# 路径：一、总体 > 1.1 建设思路" in body
    assert "[IMAGE_ASSET: media/image1.png | 图1-1 总体框架]" in body
    assert "[TABLE: 表1-1 分工]" in body
    assert "| 角色 | 职责 |" in body
    assert body.count("表1-1 分工") == 1, "表题已由 [TABLE:] 携带，不应再作正文段重复一遍"
    assert "字数:" in body.splitlines()[0] and "段:" in body.splitlines()[0]

    # 二级节下有三级节时，二级片只留自己的引子段
    parent = (case / "切片" / "0004_2.1 结构化采集.md").read_text(encoding="utf-8")
    assert "二级节自己的引子段。" in parent and "字段逐项登记业务用途" not in parent
    assert (case / "切片" / "_索引.md").exists()


def test_slice_falls_back_to_second_level_for_flat_cases(tmp_path: Path) -> None:
    case = _build_fake_case(tmp_path)
    structure = json.loads((case / "结构.json").read_text(encoding="utf-8"))
    structure["headings"] = [h for h in structure["headings"] if h["level"] != 3]
    (case / "结构.json").write_text(json.dumps(structure, ensure_ascii=False), encoding="utf-8")

    result = slice_case.slice_case(case)
    assert result["depth"] == 2
    parent = (case / "切片" / "0004_2.1 结构化采集.md").read_text(encoding="utf-8")
    assert "字段逐项登记业务用途" in parent, "二级无三级时整节自成一片"


def test_fetch_reference_matches_by_title_and_lists_ambiguity(tmp_path: Path, capsys) -> None:
    case = _build_fake_case(tmp_path)
    slice_case.slice_case(case)

    assert fetch_reference.main(["--case", "样例案例", "--unit", "字段清单",
                                 "--case-root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "2.1.1 字段清单" in out and "字段逐项登记业务用途" in out
    assert "事实防火墙" in out, "取参输出必须自带红线，不能靠使用者记得"

    # 多命中不猜，列出来让人选
    assert fetch_reference.main(["--case", "样例案例", "--unit", "采集",
                                 "--case-root", str(tmp_path)]) == 3
    assert "命中 2 片" in capsys.readouterr().out

    assert fetch_reference.main(["--case", "样例案例", "--unit", "不存在的节",
                                 "--case-root", str(tmp_path)]) == 1


@pytest.mark.skipif(not (CASE_ROOT / 某省 / "切片").exists(), reason="案例切片未生成")
def test_fetch_reference_returns_whole_section_from_real_case(capsys) -> None:
    assert fetch_reference.main(["--case", 某省, "--unit", "资源聚合"]) == 0
    out = capsys.readouterr().out
    assert "5.2 资源聚合" in out
    assert "五、解决方案设计 > 5.2 资源聚合" in out
    assert "[TABLE: 表5-3 四类资源的接入方式与调节特性]" in out
    assert "[IMAGE_ASSET:" in out
    assert "数据采集体系按三级组织" in out, "必须是整节，不是片段"
    assert "5.3 可调容量计算" not in out, "不得串到下一节"


@pytest.mark.skipif(not SAMPLE_ROOT.exists(), reason="写法样板库未建立")
def test_sample_library_covers_every_block_type() -> None:
    dirs = sorted(d for d in SAMPLE_ROOT.iterdir() if d.is_dir())
    assert len(dirs) == 12, "12 个块型每型一目录"
    for d in dirs:
        approved = [p for p in d.glob("*.md") if not p.name.startswith("_")
                    and "sample_status: approved" in p.read_text(encoding="utf-8")]
        missing = d / "缺样.md"
        assert len(approved) >= 2 or missing.exists(), f"{d.name} 既没有 ≥2 个样板也没有缺样说明"
        for path in approved:
            sample = rfr.parse_sample(path)
            assert sample is not None
            assert len(sample.borrow) >= 4, f"{path.name} 的「可借」要覆盖段落节奏/总分/表格/图位"
            assert sample.forbid, f"{path.name} 缺「不可借」红线"
            assert sample.meta.get("来源案例") and sample.meta.get("来源节")


@pytest.mark.skipif(not SAMPLE_ROOT.exists(), reason="写法样板库未建立")
def test_retrieve_is_deterministic_and_writes_retrieval_log(tmp_path: Path) -> None:
    samples = rfr.collect_samples()
    first = rfr.rank("数据采集 字段清单 业务用途", samples, "块型05", want_table=True)
    second = rfr.rank("数据采集 字段清单 业务用途", samples, "块型05", want_table=True)
    assert [r.sample.path for r in first] == [r.sample.path for r in second], "排序必须确定"
    assert len(first) <= 3
    assert "核心字段清单" in first[0].sample.title
    assert first[0].reasons, "每条召回都要能说清为什么被召回"

    assert rfr.main(["实施阶段 进度 里程碑", "--block-type", "块型10", "--with-table",
                     "--task-id", "5.8", "--write", "--project-root", str(tmp_path)]) == 0
    card = (tmp_path / "中间件" / "retrieval_log" / "5.8.md").read_text(encoding="utf-8")
    assert "写法提炼卡" in card
    assert "段落节奏" in card and "表放在第几步" in card and "图插在哪" in card
    assert "5.8实施阶段与时间节点" in card
    assert "样板原文" in card and "第一阶段为现场详勘与方案确认" in card
    assert "事实防火墙" in card
