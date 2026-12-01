#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""有效厚度：表里的字也是内容（问题清单 4.3）。

**这组用例守的是一个具体的返工**：某港区「投资匡算」在大纲阶段标了重点档，
写完才发现内容主体在投资表里，正文按健康目标量必然逼出注水，只好回头降档。
根子是判据量错了对象——闸问的是"正文敲了多少字"，该问的是"这一节交代清楚了没有"。

四条断言各自对应一处失效方式：
- 内容在表里的节按纯正文量 → 误判薄（本组的正题）；
- 反过来，塞一张大表就自动过关 → 段数下限必须一步不让，否则治好了误判、放走了注水；
- 二级节含大表却一段正文都没有 → 那不是"内容在表里"，是把论点整个省了，不许降档；
- 连续多段之间没有图表 → 节奏偏枯，出情报行但**默认不参与退出码**（阈值未标定）。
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

BASE = json.loads((ROOT / "assets/contracts/颗粒度基准.json").read_text(encoding="utf-8"))
CASES = ROOT / "assets" / "案例资源库"


# ── 造稿的小工具 ────────────────────────────────────────────────────────────
def para(n: int, seed: str = "测") -> str:
    """n 个汉字的一段。≥MIN_PARA_ZH 才算实质段。"""
    return seed * n


def table(rows: int, zh_per_row: int) -> str:
    """rows 行（含表头）的 markdown 表；表头不计入表格文字量，数据行每行 zh_per_row 汉字。"""
    out = ["| 甲 | 乙 |", "|---|---|"]
    for _ in range(rows - 1):
        out.append(f"| {'项' * (zh_per_row // 2)} | {'值' * (zh_per_row - zh_per_row // 2)} |")
    return "\n".join(out)


@pytest.fixture(autouse=True)
def no_tiers(monkeypatch):
    """分量表清空——本组验的是厚度判据，不该受"当前项目恰好给某个标题标了档"的影响。

    不清的话 `_tiers()` 会去读 `.current_project` 指向的真实项目，
    用例的红绿就取决于别人正在写哪个项目。
    """
    monkeypatch.setattr(G, "_tiers", lambda: {})


def analyze(tmp_path: Path, body: str, rtype: str = "决策型", name: str = "t.md") -> dict:
    f = tmp_path / name
    f.write_text(body, encoding="utf-8")
    return G.analyze(f, rtype)


def thin_titles(r: dict) -> set[str]:
    return {lf["title"] for lf in r["薄"]}


# ── 阈值来自真源 ────────────────────────────────────────────────────────────
def test_new_thresholds_come_from_source():
    """新阈值一律进 颗粒度基准.json——代码里再出现一个手写数字就又是两份真源。"""
    g = BASE["颗粒度"]
    assert G.TBL_COEF == g["表格文字折算系数"]["值"]
    assert G.DRY_STREAK == g["节奏无图表段数"]["值"]
    assert G.DRY_STREAK_EXITS is bool(g["节奏提示进退出码"]["值"])


def test_new_thresholds_declare_calibration_state():
    """三条都还没在认可稿上标定，必须自己说出来——未标定的阈值不该被当成判决。"""
    g = BASE["颗粒度"]
    for k in ("表格文字折算系数", "节奏无图表段数", "节奏提示进退出码"):
        assert g[k]["已标定"] is False, f"{k} 若已标定，请补上标定样本与分位数取法"


# ── ① 表格文字量计入内容总量 ────────────────────────────────────────────────
def test_big_table_section_passes_but_would_be_thin_on_prose_alone(tmp_path):
    """正文 2 段 200 字 + 12 行大表：旧口径（只数正文）判薄，新口径过。

    这就是某港区「投资匡算」的形状——决策型二级下限 2 段 / 350 字，正文只有 200 字。
    """
    tbl = table(12, 30)
    r = analyze(tmp_path, f"## 投资匡算\n\n{para(100)}\n\n{para(100)}\n\n"
                          f"投资构成如下表所示。\n\n{tbl}\n")
    assert "投资匡算" not in thin_titles(r), "内容在表里的节不该被判薄"

    # 同样的正文、把表拿掉 → 仍是薄。证明放行来自表里的内容，不是判据整体放水。
    bare = analyze(tmp_path, f"## 投资匡算\n\n{para(100)}\n\n{para(100)}\n",
                   name="bare.md")
    assert "投资匡算" in thin_titles(bare), "没有表、正文又只有 200 字，就是真薄"


def test_small_table_text_counts_by_coefficient(tmp_path):
    """折算系数本身要验：表小到不触发清单型时，字数下限走的就是有效内容量。

    4 行表（< BIG_TABLE_ROWS）不会降档，所以这条只可能是折算系数在起作用。
    """
    floor_zh = G.FLOORS["决策型"][2][1]
    need = int((floor_zh - 200) / G.TBL_COEF) + 20        # 折算后刚好越过下限
    rich = analyze(tmp_path, f"## 口径说明\n\n{para(100)}\n\n{para(100)}\n\n"
                             f"口径如下表所示。\n\n{table(4, need // 3 + 1)}\n")
    assert "口径说明" not in thin_titles(rich)
    lf = next(x for x in rich["叶子"] if x["title"] == "口径说明")
    assert lf["eff"] >= floor_zh > lf["zh"], "有效内容量必须严格大于正文字数"

    poor = analyze(tmp_path, f"## 口径说明\n\n{para(100)}\n\n{para(100)}\n\n"
                             f"口径如下表所示。\n\n{table(4, 6)}\n", name="poor.md")
    assert "口径说明" in thin_titles(poor), "小表撑不起下限时仍要判薄"


# ── ② 含大表自动按清单型判，但段数下限一步不让 ──────────────────────────────
def test_downgraded_leaf_is_labeled_as_list(tmp_path):
    """降档要看得见：不标出来的话，一个本该按论证型量的节悄悄改按清单型放行。"""
    r = analyze(tmp_path, f"## 投资匡算\n\n{para(100)}\n\n{para(100)}\n\n"
                          f"投资构成如下表所示。\n\n{table(12, 30)}\n")
    lf = next(x for x in r["叶子"] if x["title"] == "投资匡算")
    assert lf["kind"] == "LIST" and lf["降档"] is True
    assert "按清单型判" in lf["floor"]


def test_table_cannot_replace_paragraphs(tmp_path):
    """一段正文 + 一张大表 → 仍判薄。表不能顶段，否则治好了误判、放走了注水。"""
    r = analyze(tmp_path, f"## 投资匡算\n\n{para(500)}\n\n"
                          f"投资构成如下表所示。\n\n{table(20, 40)}\n")
    assert "投资匡算" in thin_titles(r)
    lf = next(x for x in r["薄"] if x["title"] == "投资匡算")
    assert f"≥{G.FLOORS['决策型'][2][0]}段" in lf["floor"]


def test_bare_table_section_is_not_downgraded(tmp_path):
    """二级节只有表、一段正文都没有 → 不是"内容在表里"，是把论点整个省了。"""
    r = analyze(tmp_path, f"## 投资匡算\n\n如下表所示。\n\n{table(20, 40)}\n")
    lf = next(x for x in r["叶子"] if x["title"] == "投资匡算")
    assert lf["降档"] is False and lf["kind"] == "L2"
    assert "投资匡算" in thin_titles(r)


def test_third_level_list_rule_unchanged(tmp_path):
    """三级清单型的老口径不动——某市那 7 个"表在、正文只有引出句"的节仍应放行。"""
    r = analyze(tmp_path, f"## 父节\n\n### 时间特征清单\n\n如下表所示。\n\n{table(20, 40)}\n",
                rtype="实施型")
    lf = next(x for x in r["叶子"] if x["title"] == "时间特征清单")
    assert lf["kind"] == "LIST" and lf["降档"] is False
    assert "时间特征清单" not in thin_titles(r)


# ── ③ 图文节奏（情报行）─────────────────────────────────────────────────────
def test_dry_streak_reported(tmp_path):
    """连续 5 个实质段之间没有图表 → 报节奏。"""
    body = "## 机制说明\n\n" + "\n\n".join(para(90) for _ in range(5)) + "\n"
    r = analyze(tmp_path, body)
    hit = next((x for x in r["节奏"] if x["标题"] == "机制说明"), None)
    assert hit is not None and hit["连续段"] >= 5


@pytest.mark.parametrize("breaker", ["[TABLE: 甲表]", "[IMAGE_ASSET: a.png | 甲图]",
                                     "| 甲 | 乙 |\n|---|---|\n| 一 | 二 |"])
def test_figure_or_table_breaks_the_streak(tmp_path, breaker):
    """图、表标记与**原生 markdown 表格**都断串。

    只认 `[TABLE:` 标记的话，认可稿与 docx 回流稿（出来的是裸表格）会被整篇判成枯段——
    信号就只在源码方言里成立，量不了成品。
    """
    body = ("## 机制说明\n\n" + "\n\n".join(para(90) for _ in range(3))
            + f"\n\n{breaker}\n\n" + "\n\n".join(para(90) for _ in range(3)) + "\n")
    r = analyze(tmp_path, body)
    assert not [x for x in r["节奏"] if x["标题"] == "机制说明"]


def test_dry_streak_covers_parent_sections(tmp_path):
    """父节的引子段连排同样是枯段——只看叶子会把这一整类漏掉。"""
    body = ("## 父节\n\n" + "\n\n".join(para(90) for _ in range(5))
            + "\n\n### 子节\n\n" + para(300) + "\n")
    r = analyze(tmp_path, body)
    assert any(x["标题"] == "父节" for x in r["节奏"])


def test_dry_streak_alone_does_not_change_exit_code(tmp_path):
    """节奏是情报不是判决：阈值未标定期间，只有节奏命中的稿子仍返 0。

    实测两份认可稿的最长无图表段串是 8 与 22，锚点稿 8——初值 4 在真稿上普遍命中。
    此时让它参与退出码，等于每份稿子恒返 1，提示就没人看了。
    标定后把 `颗粒度基准.json` 的「节奏提示进退出码」置 true 即成提示级。
    """
    f = tmp_path / "dry.md"
    f.write_text("## 机制说明\n\n" + "\n\n".join(para(120) for _ in range(5)) + "\n",
                 encoding="utf-8")
    proc = subprocess.run([sys.executable, str(SCRIPTS / "check_granularity.py"),
                           str(f), "--type=决策型"], capture_output=True, text=True)
    assert G.DRY_STREAK_EXITS is False, "标定并置 true 后，本用例的期望要跟着改"
    assert proc.returncode == 0, proc.stdout
    assert "图文节奏" in proc.stdout


# ── ④ 认可稿回归：阻断级不许多出一条 ────────────────────────────────────────
# 改判据的头号风险是"治了误判、顺手放宽了别人"。锚在认可稿上：
# 本次升级只做减法（有效内容量 ≥ 正文字数、降档只放宽不收紧），
# 所以阻断级命中只应减少或持平，**一条都不该新增**。
# 升级前实测：某省 2 条（3.1 技术选型说明 / 6.3 建设投资明细，两条都是"内容在表里"），
# 某市 7 条（全部无表，正文只有一段——真薄，不在本次治理范围内）。
_BEFORE = {
    "某综合能源综合能源管理平台": {"3.1 技术选型说明", "6.3 建设投资明细"},
    "某铝业分区电价预测": {
        "3.1总体设计", "3.2.3采集容灾备灾", "4.2.3实施方式", "4.3.3实施方式",
        "4.4.4实施方式", "4.5.3实施方式", "4.8.3实施方式"},
}


def _case_type(case_id: str) -> str:
    """报告类型取自 颗粒度基准.json 的标定样本，不在测试里再写一份。"""
    return BASE["标定样本"][case_id].replace("终稿", "")


@pytest.mark.parametrize("case_id", sorted(_BEFORE))
def test_no_new_blocking_hits_on_approved_drafts(case_id):
    f = CASES / case_id / "原文.md"
    if not f.exists():
        pytest.skip(f"认可稿不在：{f}")
    now = thin_titles(G.analyze(f, _case_type(case_id)))
    assert now <= _BEFORE[case_id], (
        f"{case_id} 新增阻断级命中：{sorted(now - _BEFORE[case_id])}——"
        "闸把认可稿判成不合格就没人信了，先重跑标定再改判据")


def test_table_content_clears_the_two_known_false_positives():
    """某省那两条是这次要治的正题：内容在表里，不是薄。"""
    f = CASES / "某综合能源综合能源管理平台" / "原文.md"
    if not f.exists():
        pytest.skip(f"认可稿不在：{f}")
    assert not thin_titles(G.analyze(f, "决策型")), "某省认可稿应当零阻断命中"
