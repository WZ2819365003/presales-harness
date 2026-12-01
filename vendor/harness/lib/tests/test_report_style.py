#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告体闸判据回归。

标题式样那 15 组正反例是 Codex 三轮审计争出来的，其中两组我方保留意见、
一组我方纠正了审计——全部实测过，改规则先改这里。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_report_style as R  # noqa: E402


def _hits(tmp_path, text: str, fig_min: int = 0):
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return R.analyze(p, {}, [], fig_min)


def _cats(tmp_path, text: str, fig_min: int = 0):
    return {c for c, _, _ in _hits(tmp_path, text, fig_min)}


# ── 标题式样：五条规则的全部正反例 ─────────────────────────────────────────
HIT = ["三个分量的计算", "时延分解与十五分钟指标达成", "合成方式", "优化问题的提法",
       "一种模型的训练方式", "多节点相关的专项验证", "十五分钟指标达成"]
PASS = ["三相负荷的计算方法", "三相负荷的计算", "研发中心与生产基地落地",
        "广东与广西项目落地", "云端与边缘端协同实现", "十五分钟负荷预测",
        "24小时供电保障", "三类负荷分级"]


@pytest.mark.parametrize("title", HIT)
def test_bad_title_hits(title):
    assert any(p.search(title) for p, _ in R.BAD_TITLE), f"「{title}」应命中却放行"


@pytest.mark.parametrize("title", PASS)
def test_good_title_passes(title):
    """这些是合法标题。

    「三相负荷的计算方法」「一种模型的训练方式」是 Codex 举的误伤例——
    前者实测不匹配（`的(计算|方式|方法)$` 要求紧贴结尾），审计的举例不成立；
    后者按用户铁律六「禁『方式』作中心词」确属违规，故不在放行清单里。
    """
    assert not any(p.search(title) for p, _ in R.BAD_TITLE), f"「{title}」被误伤"


def test_title_length_line(tmp_path):
    long = "供电保障边界的逐时刻动态计算与校验方法"     # 18 字
    assert "标题式样" in _cats(tmp_path, f"## {long}\n\n{'正文' * 60}\n")


# ── 引子段：三项独立判 ─────────────────────────────────────────────────────
def test_thin_lead_and_off_topic_both_reported(tmp_path):
    """薄且跑题要报两条。旧实现把相关性放在厚度的 else 分支，只会报一条。"""
    cats = _cats(tmp_path, "## 边界计算方法\n\n本段刻意写得又短又跑题，不提标题里的任何词。\n")
    assert "引子段偏薄·不足三行" in cats
    assert "引子段未引入标题" in cats


def test_short_lead_is_not_missing_lead(tmp_path):
    """30 字的引子是"薄"，不是"没有"——旧实现会判成完全缺失。"""
    cats = _cats(tmp_path, "## 边界计算方法\n\n边界计算方法只写了这么一句话。\n")
    assert "引子段偏薄·不足三行" in cats
    assert "标题接标题·缺引子段" not in cats


def test_missing_lead_detected(tmp_path):
    cats = _cats(tmp_path, "## 父节\n\n### 子节\n\n子节的正文不该被当作父节的引子。\n")
    assert "标题接标题·缺引子段" in cats


def test_lead_not_taken_from_child_section(tmp_path):
    """作用域：父节的引子不许从子节里找。"""
    hits = _hits(tmp_path, "## 父节\n\n### 子节\n\n" + "子节正文" * 40 + "\n")
    assert any(c == "标题接标题·缺引子段" for c, _, _ in hits)


# ── 总述判据 ───────────────────────────────────────────────────────────────
ENUM = ("一是电价分量。电价分量刻画当前时段用电的经济代价，取当期电价的分位数。\n\n"
        "二是出力分量。出力分量刻画当前可用的绿色电量占比，取实时出力与装机之比。\n\n"
        "三是可调分量。可调分量刻画当前可被调节的负荷占比，取可调功率之比。\n")


def test_enum_without_summary_reported(tmp_path):
    lead = "电算信号计算需要把若干信息压缩成一个标量，以下按顺序展开叙述，" \
           "这一段刻意不写数量词，用来验证判据不会被指路词骗过去。"
    assert "并列分述缺总述段" in _cats(tmp_path, f"## 电算信号计算\n\n{lead}\n\n{ENUM}")


def test_enum_with_summary_passes(tmp_path):
    lead = "电算信号计算须把价格、绿电与可调空间三方面的信息压缩成一个标量。" \
           "为此信号由三个分量构成，分别刻画用电的经济代价、绿电比重与调节余地。"
    assert "并列分述缺总述段" not in _cats(tmp_path, f"## 电算信号计算\n\n{lead}\n\n{ENUM}")


def test_lead_in_sentence_does_not_replace_summary(tmp_path):
    """总述段与分述之间夹一句引出句，仍应放行——契约允许图表前置到总述之后。

    旧实现用"上一个正文段"作判据，引出句会顶掉真总述而误报。
    """
    lead = "电算信号计算须把三方面信息压缩成一个标量，信号由三个分量构成，分别刻画其一。"
    text = f"## 电算信号计算\n\n{lead}\n\n各分量的定义如下表所示。\n\n{ENUM}"
    assert "并列分述缺总述段" not in _cats(tmp_path, text)


def test_paragraph_internal_enum_detected(tmp_path):
    """`1.` / `1、` 格式与列表项的并列也要认。"""
    lead = "本节说明若干要点，此处刻意不写数量词，用于验证列表形态的并列也能被识别到。"
    text = (f"## 要点说明\n\n{lead}\n\n"
            "1. 第一个要点的说明文字，写得足够长以免被当成短句处理。\n"
            "2. 第二个要点的说明文字，写得足够长以免被当成短句处理。\n"
            "3. 第三个要点的说明文字，写得足够长以免被当成短句处理。\n")
    assert "并列分述缺总述段" in _cats(tmp_path, text)


# ── 非法语法与硬换行 ───────────────────────────────────────────────────────
def test_illegal_image_syntax_is_blocking(tmp_path):
    cats = _cats(tmp_path, "## 节\n\n" + "正文" * 60 + "\n\n![图](x.png)\n")
    assert "非法图表语法" in cats
    assert R._level("非法图表语法") == "阻断"


def test_legal_image_syntaxes_pass(tmp_path):
    cats = _cats(tmp_path, "## 节\n\n" + "节的正文" * 30 + "\n\n[IMAGE: 描述 | 图名]\n")
    assert "非法图表语法" not in cats


def test_hard_wrap_reported(tmp_path):
    cats = _cats(tmp_path, "## 节\n\n" + "节的正文" * 30 + "，\n续行文字。\n")
    assert "正文硬换行" in cats


# ── 图表连排：标记行与表体是一张表 ─────────────────────────────────────────
def test_table_marker_and_body_not_counted_as_adjacent(tmp_path):
    text = ("## 节\n\n" + "节的正文" * 30 + "，各项如下表所示。\n\n"
            "[TABLE: 某某清单]\n\n| 甲 | 乙 |\n|---|---|\n| 1 | 2 |\n")
    assert "图表连排" not in _cats(tmp_path, text)


# ── 级别表与命中键 ─────────────────────────────────────────────────────────
def _manifest_rows():
    """闸清单里属于本闸的行——**含 `闸清单.pending/` 里尚未合并的批次**。

    合并前的登记也算登记：批次代理不得直接改 `闸清单.json`（并行改同一棵树会撞车），
    新判据的条目先落在 pending，由验收人统一并入。不认 pending 的话，
    「闸发了清单没登记的类别」会在合并前误红，逼着人要么提前合并、要么关掉这条断言——
    而这条断言恰恰是本文件最要紧的一条。pending 合并后目录变空，行为完全不变。
    """
    import json
    root = Path(__file__).resolve().parents[2]
    rows = json.loads((root / "assets/contracts/闸清单.json").read_text(encoding="utf-8"))["检查项"]
    for f in sorted((root / "assets/contracts/闸清单.pending").glob("*.json")):
        # pending 各包的外层形状不统一：有的是 {"检查项": [...]}，有的直接是行数组。
        # 合并时统一成前者，这里两种都认——不然一个批次的写法会把别的批次测红。
        d = json.loads(f.read_text(encoding="utf-8"))
        rows += d if isinstance(d, list) else d.get("检查项", [])
    return [r for r in rows if r["程序"] == "check_report_style"]


def test_manifest_keys_match_emitted_categories():
    """清单的 `命中键` 必须与闸实际 hits.append 的字符串逐字相同。

    **这是本轮最要紧的一条断言**：两份手写字符串必然漂移。实测漂移后果——
    清单写 `标题接标题·完全无引子段`、闸发 `标题接标题·缺引子段`，
    该项声称进钩子却被 `--hook` 静默过滤掉，机制看着挂上了、其实没跑。
    同一个病此前在"契约阈值 vs 代码阈值"上犯过一次。
    """
    import re as _re
    src = (Path(__file__).resolve().parents[1] / "scripts/check_report_style.py"
           ).read_text(encoding="utf-8")
    emitted = set(_re.findall(r'hits\.append\(\(\s*"([^"]+)"', src))
    keys = {r["命中键"] for r in _manifest_rows() if not r["命中键"].startswith("（")}
    assert keys <= emitted, f"清单里有闸不发的命中键：{sorted(keys - emitted)}"
    assert emitted <= keys, f"闸发了清单没登记的类别：{sorted(emitted - keys)}"


def test_blocking_set_matches_manifest():
    """闸内的 BLOCKING 与清单的级别必须一致——两处各写一份同样会漂移。"""
    want = {r["命中键"] for r in _manifest_rows()
            if r["级别"] == "阻断" and not r["命中键"].startswith("（")}
    assert R.BLOCKING == want, (f"闸内 BLOCKING 与清单不符：\n"
                               f"  闸内多出 {sorted(R.BLOCKING - want)}\n"
                               f"  清单多出 {sorted(want - R.BLOCKING)}")


def test_hook_filter_keeps_declared_items(tmp_path):
    """标了 进hook 的项，--hook 模式下必须真的还在——不能被过滤器吃掉。"""
    p = tmp_path / "t.md"
    p.write_text("## 父节\n\n### 子节\n\n" + "子节正文" * 40 + "\n", encoding="utf-8")
    hits = {c for c, _, _ in R.analyze(p, {}, [])}
    hook_keys = {r["命中键"] for r in _manifest_rows() if r.get("进hook")}
    assert "标题接标题·缺引子段" in hits
    assert "标题接标题·缺引子段" in hook_keys, "该项标了进hook，命中键却对不上"
