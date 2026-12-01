#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分量分档与颗粒度闸的回归。

四组断言各自对应一个实测过的失效：
- 重点档只写进契约、代码没实施（与常规档同走 FLOORS）；
- 从简档"免下限"被理解成"无下限"，短段/大表可以无限堆；
- 空叶子在 para/zh/rows 全零时被跳过，"薄小节=阻断"因此有旁路；
- 分量表损坏静默退回"全部常规"，分档机制整体失效而无人知道。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_granularity as G  # noqa: E402


def _run(*args: str) -> int:
    return subprocess.run([sys.executable, str(SCRIPTS / "check_granularity.py"), *args],
                          capture_output=True, text=True).returncode


# ── 阈值来自真源，不是硬编码 ────────────────────────────────────────────────
def test_thresholds_come_from_source():
    base = json.loads((ROOT / "assets/contracts/颗粒度基准.json").read_text(encoding="utf-8"))
    assert G.FLOORS["实施型"][2] == tuple(base["颗粒度"]["FLOORS"]["实施型"]["2"])
    assert G.HEALTH["决策型"][2] == tuple(base["颗粒度"]["HEALTH"]["决策型"]["2"])
    assert G.CEIL["正文汉字"] == base["颗粒度"]["从简档上限"]["正文汉字"]["值"]


def test_ceiling_is_five_dimensional():
    """五维独立比较，不做量纲合成——汉字数、表行、公式块、图表数不能相加。"""
    assert set(G.CEIL) >= {"实质段数", "正文汉字", "表格文字量", "公式块数", "图表数", "最少实质段"}


# ── 标题归一：三种编号形态 ─────────────────────────────────────────────────
@pytest.mark.parametrize("raw", ["4.2.2 边界计算方法", "四、边界计算方法",
                                 "（一）边界计算方法", "  边界计算方法  "])
def test_norm_handles_all_numbering(raw):
    """只剥阿拉伯编号的话，中文与括号编号在分量表里永远匹配不上，且闸不会报错。"""
    assert G._norm(raw) == "边界计算方法"


# ── 从简档：上限 + 最低完整性 ──────────────────────────────────────────────
def test_simple_tier_still_needs_one_paragraph():
    """免下限 ≠ 无下限。"""
    assert G.CEIL["最少实质段"] >= 1


# ── 分量表校验：四条都返 2 ─────────────────────────────────────────────────
# 分量表原先取自 `next(ROOT.glob("projects/*/配置/分量表.json"))`——**任意一个**真实项目，
# 而 `check_granularity.py` 读的是 `.current_project` 指向的那个。两者不是同一份时，
# "分量表损坏 → 返 2"这类断言验的其实是别人的分量表有没有坏。
# 现在统一到 `as_current_project` 造的最小项目上，改的和读的必然是同一份。
@pytest.fixture
def tier_file(as_current_project) -> Path:
    return as_current_project / "配置" / "分量表.json"


def test_corrupt_tier_table_returns_2(tier_file):
    tier_file.write_text("{ 坏", encoding="utf-8")
    assert _run() == 2


def test_simple_tier_without_source_id_returns_2(tier_file):
    """降档必须有据——撰写者自行猜档比不设档更坏。"""
    tier_file.write_text(json.dumps({"从简": ["某小节"]}, ensure_ascii=False), encoding="utf-8")
    assert _run() == 2


def test_simple_tier_with_unknown_source_id_returns_2(tier_file):
    """外键必须真校验：只验非空的话，填个 R9-99 就绕过去了。"""
    tier_file.write_text(json.dumps(
        {"从简": [{"标题": "某小节", "来源意见ID": "R9-99"}]}, ensure_ascii=False),
        encoding="utf-8")
    assert _run() == 2


def test_cross_tier_duplicate_returns_2(tier_file):
    """同一标题跨档重复时，加载顺序决定谁生效，等于看运气。"""
    tier_file.write_text(json.dumps(
        {"重点": ["甲节"], "从简": [{"标题": "甲节", "来源意见ID": "R1-01"}]},
        ensure_ascii=False), encoding="utf-8")
    assert _run() == 2


def test_valid_tier_table_passes(tier_file):
    ids = {x["id"] for x in json.loads(
        (ROOT / "assets/contracts/意见台账.json").read_text(encoding="utf-8"))["意见"]}
    tier_file.write_text(json.dumps(
        {"重点": ["甲节"],          # 最小项目里真实存在的小节，走一遍重点档的路径
         "从简": [{"标题": "某个不存在的小节", "来源意见ID": sorted(ids)[0]}]},
        ensure_ascii=False), encoding="utf-8")
    assert _run() in (0, 1)          # 0 全达标 / 1 有提示级；总之不是执行错误


# ── 空叶子旁路 ─────────────────────────────────────────────────────────────
def test_empty_leaf_with_text_is_thin_not_skipped(tmp_path):
    """有文字但不足实质段 → 是真薄，不是"结构性空节"。

    旧判据 `para==0 and zh==0 and rows==0` 会把它跳过，
    于是"常规档薄小节=阻断"存在假通过路径。
    """
    f = tmp_path / "x.md"
    f.write_text("# 章\n\n## 甲节\n\n短句。\n\n## 乙节\n\n" + "正文" * 200 + "\n",
                 encoding="utf-8")
    r = G.analyze(f, "实施型")
    assert any(lf["title"] == "甲节" for lf in r["薄"]), "有文字的空壳节应判薄"


def test_structural_empty_parent_still_skipped(tmp_path):
    """真正的结构性父节（一个字都没有）仍不判——否则章题会报 0段/0字 的假薄。"""
    f = tmp_path / "y.md"
    f.write_text("# 章\n\n## 父节\n\n### 子节\n\n" + "正文" * 200 + "\n", encoding="utf-8")
    r = G.analyze(f, "实施型")
    assert not any(lf["title"] == "父节" for lf in r["薄"])
