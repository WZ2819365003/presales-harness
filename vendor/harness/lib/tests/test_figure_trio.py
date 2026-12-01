#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图文并茂三件套（B5）：密度基准 / 配图图谱 / 配图缺口闸。

三件套要一起测，因为它们是**一条链**：基准从认可稿抽数（①）→ 图谱按基准给缺省
预声明（②）→ 缺口闸按基准的 0.7 倍出密度提示、按"无图且无表"盘缺口（③）。
链上任何一环换了口径，另外两环的数就不对了。

**测试不碰 `.current_project`**：全部用显式路径调脚本（`--outline` / `--out` /
位置参数），临时项目建在 `tmp_path` 里。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
BASELINE = ROOT / "assets" / "图表密度基准.json"
CASE_LIB = ROOT / "assets" / "案例资源库"

sys.path.insert(0, str(SCRIPTS))
import build_figure_baseline  # noqa: E402
import figure_plan  # noqa: E402


def run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                          capture_output=True, text=True, cwd=str(ROOT))


# ── ① 密度基准 ──────────────────────────────────────────────────────────────
def test_baseline_covers_three_report_types():
    """三类锚点各归各档，不互相污染，也不掉进「未分类」。"""
    payload = build_figure_baseline.build(CASE_LIB)
    tb = payload["类型基准"]
    assert set(tb) >= {"决策型", "实施型", "简报型"}, f"归档缺档：{list(tb)}"
    assert "未分类" not in tb, ("有案例的 case_type 归不进三档——"
                                "补 build_figure_baseline._REPORT_TYPE_RULES 的关键词")
    for t in ("决策型", "实施型", "简报型"):
        assert tb[t]["样本数"] >= 1
        assert tb[t]["视觉密度_每千字_中位"] > 0


def test_baseline_briefing_anchor_matches_measured_values():
    """简报型锚点（某港区用户版）实测 23 图 / 0 表 / 6,695 字 = 3.44 图每千字、表 0。

    这两个数是 B5 的口径锚：图密度对得上说明分子分母都取对了；
    表为 0 是简报型「图唯一无表」文体特征的机器证据，不是样本噪声。
    """
    tb = build_figure_baseline.build(CASE_LIB)["类型基准"]["简报型"]
    assert tb["图_每千字_中位"] == pytest.approx(3.44, abs=0.1)
    assert tb["表_每千字_中位"] == 0
    assert tb["视觉密度_每千字_中位"] == pytest.approx(3.44, abs=0.1)


def test_baseline_file_on_disk_is_current():
    """落盘的 assets/图表密度基准.json 与现算结果一致——闸读的是盘上那份。"""
    assert BASELINE.exists(), "先跑 npm run 配图基准"
    on_disk = json.loads(BASELINE.read_text(encoding="utf-8"))
    fresh = build_figure_baseline.build(CASE_LIB)
    assert on_disk["类型基准"] == fresh["类型基准"], (
        "案例库变了但基准没重生成——跑 npm run 配图基准")


def test_baseline_print_only_does_not_write(tmp_path):
    out = tmp_path / "基准.json"
    r = run("build_figure_baseline.py", "--print-only", "--out", str(out))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not out.exists()


# ── ② 配图图谱 ──────────────────────────────────────────────────────────────
BRIEF_OUTLINE = """# 测试简报 · 大纲

## 一、项目背景

### 1.1 园区现状

### 1.2 用能需求

## 二、项目方案

### 2.1 总体方案

### 2.2 AI 智慧决策
"""

TABLE_OUTLINE = """# 测试决策稿 · 大纲

## 一、项目概述

| 节 | 写什么 | 图表 |
|---|---|---|
| 1.1 项目背景 | 背景 | |
| 1.2 建设内容 | 内容 | 图1-1 建设内容总览图；表1-1 建设内容表 |

## 二、总体方案

| 节 | 写什么 | 图表 |
|---|---|---|
| 2.1 总体架构 | 架构 | 图2-1 总体架构图 |
"""


def test_plan_one_entry_per_section_and_briefing_defaults(tmp_path):
    """图谱条数 = 大纲节数；简报型每叶缺省 1 图 0 表，图型按节名路由。"""
    outline = tmp_path / "大纲.md"
    outline.write_text(BRIEF_OUTLINE, encoding="utf-8")
    out = tmp_path / "配图图谱.json"
    r = run("figure_plan.py", "--outline", str(outline), "--out", str(out), "--type", "简报型")
    assert r.returncode == 0, r.stdout + r.stderr

    plan = figure_plan.planned(out)
    assert len(plan) == 4, [d["unit"] for d in plan]
    assert {d["unit"] for d in plan} == {"园区现状", "用能需求", "总体方案", "AI 智慧决策"}
    for d in plan:
        assert d["min_figures"] == 1, d
        assert d["min_tables"] == 0, d
        assert d["position"] == "段→段→图"
        assert d["types"], d
    byname = {d["unit"]: d for d in plan}
    assert byname["园区现状"]["types"] == [figure_plan.范式五]      # 布局/园区 → 场景鸟瞰
    assert byname["AI 智慧决策"]["types"] == [figure_plan.范式六]   # 预测/算法 → 过程结果
    assert byname["总体方案"]["types"] == [figure_plan.范式一]      # 架构/方案 → 架构分层


def test_plan_handwritten_declaration_wins(tmp_path):
    """表格式大纲的图表列以手写为准；留空按「作者声明不配图」记，且标出来源。"""
    outline = tmp_path / "大纲.md"
    outline.write_text(TABLE_OUTLINE, encoding="utf-8")
    out = tmp_path / "配图图谱.json"
    r = run("figure_plan.py", "--outline", str(outline), "--out", str(out), "--type", "决策型")
    assert r.returncode == 0, r.stdout + r.stderr

    byname = {d["unit"]: d for d in figure_plan.planned(out)}
    assert len(byname) == 3
    assert (byname["建设内容"]["min_figures"], byname["建设内容"]["min_tables"]) == (1, 1)
    assert byname["建设内容"]["来源"] == "大纲手写"
    assert (byname["项目背景"]["min_figures"], byname["项目背景"]["来源"]) == (0, "大纲留空")
    assert byname["总体架构"]["min_figures"] == 1


def test_plan_check_reports_shortfall_and_matches(tmp_path):
    """--check 逐节报「声明 N 图实配 M 图」，缺口列进差异，退出 1。"""
    outline = tmp_path / "大纲.md"
    outline.write_text(TABLE_OUTLINE, encoding="utf-8")
    out = tmp_path / "配图图谱.json"
    assert run("figure_plan.py", "--outline", str(outline), "--out", str(out),
               "--type", "决策型").returncode == 0

    draft = tmp_path / "01_项目概述.md"
    draft.write_text(
        "## 项目背景\n\n背景一段。\n\n"
        "## 建设内容\n\n内容一段，如下图所示。\n\n[IMAGE: 示意图 | 建设内容总览]\n",
        encoding="utf-8")
    r = run("figure_plan.py", "--check", str(draft), "--out", str(out), "--type", "决策型")
    assert r.returncode == 1, r.stdout
    assert "声明 1 图 1 表，实配 1 图 0 表" in r.stdout
    assert "建设内容：表 0<声明 1" in r.stdout
    assert "总体架构：声明了配图但草稿里没有这一节" in r.stdout


def test_plan_check_is_silent_without_plan(tmp_path):
    """没有图谱时对账恒 0——预声明是可选产物，缺它不该把流水线染红。"""
    draft = tmp_path / "01_x.md"
    draft.write_text("## 甲节\n\n一段话。\n", encoding="utf-8")
    r = run("figure_plan.py", "--check", str(draft), "--out", str(tmp_path / "无.json"))
    assert r.returncode == 0, r.stdout


# ── ③ 配图缺口闸 ────────────────────────────────────────────────────────────
GAP_DRAFT = """## 有图节

这一节有一张图，如下图所示。

[IMAGE: 示意图 | 甲图]

## 无图无表节

这一节什么都没配，缺口盘点应当报它。
"""


def test_coverage_reports_gap_and_exemption_clears_it(tmp_path):
    draft = tmp_path / "01_测试章.md"
    draft.write_text(GAP_DRAFT, encoding="utf-8")

    r = run("check_figure_coverage.py", str(draft), "--type", "决策型")
    assert r.returncode == 1, r.stdout
    assert "配图缺口（1 节无图无表）" in r.stdout
    assert "无图无表节" in r.stdout

    draft.write_text(GAP_DRAFT.replace("## 无图无表节",
                                       "<!-- 配图豁免：本节是收束段，图会重复上一节 -->\n"
                                       "## 无图无表节"), encoding="utf-8")
    r2 = run("check_figure_coverage.py", str(draft), "--type", "决策型")
    assert r2.returncode == 0, r2.stdout
    assert "无配图缺口" in r2.stdout
    assert "本节是收束段" in r2.stdout


def test_coverage_gap_counts_table_as_coverage(tmp_path):
    """缺口口径是「无图**且**无表」——只有表也算配了，这是与 check_report_style
    ⑦「整节无配图」（字多无图，有表照报）的分工线，两者不许合并成一条。"""
    draft = tmp_path / "01_测试章.md"
    draft.write_text("## 只有表的节\n\n一段话，如下表所示。\n\n[TABLE: 甲表]\n\n"
                     "| 列一 | 列二 |\n|---|---|\n| 甲 | 乙 |\n", encoding="utf-8")
    r = run("check_figure_coverage.py", str(draft), "--type", "决策型")
    assert "无配图缺口" in r.stdout, r.stdout


def test_coverage_strict_escalates_gap_to_blocking(tmp_path):
    draft = tmp_path / "01_测试章.md"
    draft.write_text(GAP_DRAFT, encoding="utf-8")
    assert run("check_figure_coverage.py", str(draft), "--type", "决策型").returncode == 1
    r = run("check_figure_coverage.py", str(draft), "--type", "决策型", "--strict")
    assert r.returncode == 2, r.stdout


def test_coverage_density_hint_uses_baseline_ratio(tmp_path):
    """密度提示线 = 该类型建议线 × 0.7，且提示串把三个数都写出来（可核对）。"""
    draft = tmp_path / "01_测试章.md"
    body = "本段是用来把正文汉字数堆高的测试文字，其唯一作用是让全文视觉密度落到提示线以下。" * 20
    draft.write_text(f"## 甲节\n\n{body}\n\n[TABLE: 甲表]\n", encoding="utf-8")
    r = run("check_figure_coverage.py", str(draft), "--type", "决策型")
    assert r.returncode == 1, r.stdout
    assert "视觉密度偏低" in r.stdout
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    ref = base["类型基准"]["决策型"]["视觉密度_每千字_中位"]
    assert f"提示线 {round(ref * base['提示线系数'], 3)}" in r.stdout


def test_coverage_briefing_walks_third_level(tmp_path):
    """简报型逐三级盘：带三级子节的二级节由子节顶替，不按父节合成一格。"""
    draft = tmp_path / "01_项目方案.md"
    draft.write_text(
        "## 软件能力\n\n引子一段。\n\n"
        "### 虚拟电厂\n\n一段话，如下图所示。\n\n[IMAGE: 示意图 | 虚拟电厂]\n\n"
        "### AI 智慧决策\n\n这一项没有配图。\n", encoding="utf-8")
    r = run("check_figure_coverage.py", str(draft), "--type", "简报型")
    assert r.returncode == 1, r.stdout
    assert "AI 智慧决策" in r.stdout
    assert "配图缺口（1 节无图无表）" in r.stdout
    # 同一份草稿按决策型（逐二级）盘：父节整体有图，不报缺口——粒度差异是真实的。
    r2 = run("check_figure_coverage.py", str(draft), "--type", "决策型")
    assert "无配图缺口" in r2.stdout, r2.stdout


# ── ④ 对真实成稿实跑 ────────────────────────────────────────────────────────
REAL = ROOT / "projects" / "20260907_某临港园区物流园区能源项目" / "草稿"


@pytest.mark.skipif(not REAL.is_dir(), reason="某港区完整版项目不在本机")
def test_coverage_on_real_full_report(tmp_path):
    """对某港区完整版草稿实跑：能逐节盘出结论、能算出密度并与建议线比。

    草稿是活文件（会被继续改），所以只断言**闸对它有判断**与解析覆盖面，
    不把某一天的缺口条数钉进测试——那样测的是稿子不是闸。
    """
    work = tmp_path / "草稿"
    shutil.copytree(REAL, work)
    drafts = sorted(str(p) for p in work.glob("*.md"))
    r = run("check_figure_coverage.py", *drafts, "--type", "决策型")
    assert r.returncode in (0, 1), r.stdout + r.stderr
    assert "视觉密度" in r.stdout and "决策型建议线" in r.stdout
    assert ("配图缺口" in r.stdout) or ("无配图缺口" in r.stdout)
    units = figure_plan.collect_units([Path(d) for d in drafts], leaf_depth=2)
    assert len(units) >= 15, f"二级节只解析出 {len(units)} 个，解析口径可能坏了"
    assert sum(u["figures"] for u in units) > 0


# ── ④ 2026-09-12 某县暴露的两处解析/对账缺陷 ────────────────────────────────
def test_table_name_with_dunhao_counts_as_one_table():
    """图表**名称里本来就有顿号**，不能按顿号切片再逐片计数。

    实测反例：第十章声明「表10-1 政府协助事项、责任部门与时限表」，
    被切成「表10-1 政府协助事项」与「责任部门与时限表」两片、数成 2 张表，
    于是草稿里那唯一一张表永远对不上账，凭空一条「表 1<声明 2」的假差异。
    """
    figs, tbls, _, _ = figure_plan.parse_declaration(
        "表10-1 政府协助事项、责任部门与时限表")
    assert (figs, tbls) == (0, 1)


def test_numbered_declaration_counts_by_number_not_separator():
    figs, tbls, _, names = figure_plan.parse_declaration(
        "图4-4 虚拟电厂聚合流程图；图4-5 平台功能架构图；表4-2 软件功能、清单表")
    assert (figs, tbls) == (2, 1)
    assert len(names) == 2


def test_unnumbered_declaration_still_works():
    """老写法（无编号）不能被新分支改坏。"""
    assert figure_plan.parse_declaration("1 图 1 表")[:2] == (1, 1)
    assert figure_plan.parse_declaration("配图：范式五 场景鸟瞰图 ×1")[0] == 1
    assert figure_plan.parse_declaration("—")[:2] == (0, 0)


def test_level3_declarations_roll_up_into_parent():
    """大纲写到三级、实配按二级叶层切——三级声明必须并进父节，否则条条假差异。

    某县把 5.3 拆成五个三级节后，五条「声明了配图但草稿里没有这一节」当场全冒出来：
    草稿里当然有这些内容，只是它们被算在二级父节名下。
    """
    plan = [
        {"unit": "聚合调控平台", "number": "5.3", "min_figures": 0, "min_tables": 1},
        {"unit": "负荷预测", "number": "5.3.1", "min_figures": 1, "min_tables": 0},
        {"unit": "电价预测", "number": "5.3.2", "min_figures": 1, "min_tables": 0},
        {"unit": "市场化交易", "number": "5.4", "min_figures": 1, "min_tables": 0},
    ]
    actual = [{"unit": "聚合调控平台", "module": "五章", "figures": 2, "tables": 1},
              {"unit": "市场化交易", "module": "五章", "figures": 1, "tables": 0}]
    _, diffs = figure_plan.reconcile(plan, actual)
    assert diffs == [], f"三级声明未并入父节：{diffs}"


def test_rollup_still_reports_a_genuine_shortfall():
    """并入父节不等于放水：父子加起来仍然不够，照报。"""
    plan = [
        {"unit": "聚合调控平台", "number": "5.3", "min_figures": 1, "min_tables": 0},
        {"unit": "负荷预测", "number": "5.3.1", "min_figures": 2, "min_tables": 0},
    ]
    actual = [{"unit": "聚合调控平台", "module": "五章", "figures": 1, "tables": 0}]
    _, diffs = figure_plan.reconcile(plan, actual)
    assert diffs and "图 1<声明 3" in diffs[0]
