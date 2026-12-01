#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反例语料回归（工作包 C10）——每条字面/正则判据配一个必须放行的近形句。

问题清单 2.4：「重卡能源成本节约」被 `本节` 正则命中——中文没有词边界，
字面/正则判据天然有"字面子串撞上另一个合法复合词"的风险。这批测试不新建判据，
只把风险摊开：`lib/tests/fixtures/近形放行.json` 对词表 142 条 + 自指密度 +
`check_report_style` 的标题式样五条 + 公式引出句判据，逐条配了近形放行例。

fixture 每条的值有三种形状：
  1. `["句1", "句2", ...]`          —— 必须放行的近形句，测试断言不命中该判据。
  2. `{"_已知误伤": true, "句": [...], "说明": "..."}`
                                     —— 实测发现"确实误伤"的近形句：判据当前会命中，
                                        标 xfail（strict）留痕，不静默放过。
                                        **C10b（2026-09-07）把 C10 记下的 20 条全部治好**——
                                        逐条加 `除非前接`/`除非后接`/收紧正则，判据一条没删，
                                        20 条已知误伤全部转为正式放行例，本形状当前为空
                                        （`_fp_cases` 无用例 → pytest 报一条 skip，是预期状态，
                                        不是 fixture 坏了）。下次再发现误伤仍按本形状登记。
  3. `{"_无近形": "理由"}`           —— 想不出近形例的条目，跳过并计入统计。

三条硬判据：
  ① fixture 覆盖词表全部 142 条 ID（元断言，缺一条测试就红——
     这把"新判据必须同时加放行例"从规范变成机制）。
  ② 每条"有效放行例"必须真的不命中对应判据。
  ③ 每条"已知误伤"必须真的命中——如果哪天判据改好了，xfail 会变成 XPASS，
     提示我们把该条从已知误伤挪进有效放行例。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "近形放行.json"
WORDLIST = ROOT / "assets" / "contracts" / "口语词表.json"

sys.path.insert(0, str(SCRIPTS))
import check_colloquial as C          # noqa: E402
import check_report_style as R        # noqa: E402


# ── 装载 ─────────────────────────────────────────────────────────────────
def _fixture() -> dict:
    assert FIXTURE.exists(), f"缺少近形放行 fixture：{FIXTURE}"
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _wordlist_ids() -> set[str]:
    d = json.loads(WORDLIST.read_text(encoding="utf-8"))
    ids = set()
    for k, v in d.items():
        if not isinstance(v, list):
            continue
        for it in v:
            if isinstance(it, dict) and it.get("ID"):
                ids.add(it["ID"])
    return ids


REPORT_STYLE_KEYS = {"标题式样-1", "标题式样-2", "标题式样-3", "标题式样-4",
                     "标题式样-5", "FORMULA_REF", "SELFREF"}


def _colloquial_hit_ids(text: str, tmp_path: Path) -> set[str]:
    p = tmp_path / "probe.md"
    p.write_text("## 节\n\n" + text + "\n", encoding="utf-8")
    rules = C.load_wordlist()
    return {h.rule_id for h in C.scan(p, rules)}


def _hits_title_pattern(title: str) -> bool:
    return any(pat.search(title) for pat, _ in R.BAD_TITLE)


# ── 元断言：词表每条 ID 都在 fixture 里出现 ─────────────────────────────────
def test_fixture_covers_every_wordlist_rule():
    """问题清单 2.4 的强制机制：新判据不登记放行例，这条测试先红。"""
    fx = _fixture()
    ids = _wordlist_ids()
    missing = sorted(ids - set(fx))
    assert not missing, f"以下判据未在近形放行.json 登记：{missing}"


def test_fixture_covers_report_style_families():
    fx = _fixture()
    missing = sorted(REPORT_STYLE_KEYS - set(fx))
    assert not missing, f"report_style 判据未登记：{missing}"


def test_fixture_entries_are_well_formed():
    """每条要么是句子数组，要么是 `_已知误伤` 或 `_无近形` 的标记对象——不许留半成品。"""
    fx = _fixture()
    for key, val in fx.items():
        if isinstance(val, list):
            assert val, f"{key} 是空数组"
            assert all(isinstance(s, str) and s.strip() for s in val), f"{key} 含空句"
        elif isinstance(val, dict):
            assert ("_已知误伤" in val) or ("_无近形" in val), \
                f"{key} 既不是句子数组也不是已知误伤/无近形标记：{val}"
            if "_已知误伤" in val:
                assert val.get("句"), f"{key} 标了已知误伤但没给句子"
                assert val.get("说明"), f"{key} 标了已知误伤但没写理由"
            else:
                assert isinstance(val["_无近形"], str) and val["_无近形"].strip(), \
                    f"{key} 的无近形理由为空"
        else:
            raise AssertionError(f"{key} 的值类型不合法：{type(val)}")


# ── 统计（供回报引用，不是断言，只是打印一份摘要） ───────────────────────────
def test_print_coverage_summary(capsys):
    fx = _fixture()
    n_pass = sum(1 for v in fx.values() if isinstance(v, list))
    n_fp = sum(1 for v in fx.values() if isinstance(v, dict) and "_已知误伤" in v)
    n_none = sum(1 for v in fx.values() if isinstance(v, dict) and "_无近形" in v)
    with capsys.disabled():
        print(f"\n[近形放行覆盖统计] 有效放行 {n_pass} / 已知误伤 {n_fp} "
              f"/ 无近形 {n_none} / 合计 {len(fx)}")
    assert n_pass + n_fp + n_none == len(fx)


# ── ① 有效放行例：真的不命中 ─────────────────────────────────────────────
def _pass_cases():
    fx = _fixture()
    out = []
    for key, val in fx.items():
        if not isinstance(val, list):
            continue
        for i, s in enumerate(val):
            out.append(pytest.param(key, s, id=f"{key}-{i}"))
    return out


@pytest.mark.parametrize("rule_id,sentence", _pass_cases())
def test_near_miss_is_allowed(rule_id, sentence, tmp_path):
    if rule_id in REPORT_STYLE_KEYS:
        if rule_id.startswith("标题式样"):
            assert not _hits_title_pattern(sentence), \
                f"{rule_id} 的近形放行句被标题判据误伤：「{sentence}」"
        elif rule_id == "FORMULA_REF":
            assert R.FORMULA_REF.search(sentence), \
                f"FORMULA_REF 应识别的近形句（格式变体）未被识别：「{sentence}」"
        elif rule_id == "SELFREF":
            hits = C.check_selfref_density(tmp_path / "x.md", sentence * 20)
            assert hits == [], f"SELFREF 的近形放行句被误伤：「{sentence}」"
        return
    ids = _colloquial_hit_ids(sentence, tmp_path)
    assert rule_id not in ids, f"{rule_id} 的近形放行句仍被命中：「{sentence}」→ {ids}"


# ── ② 已知误伤：断言"应有的放行"，当前判据下会失败 → xfail。
#     判据哪天被理顺、近形句不再被误伤，断言转为通过 → strict xfail 报 XPASS，
#     提醒把这条从"已知误伤"挪进"有效放行例"，而不是让它悄悄一直绿下去。
def _fp_cases():
    fx = _fixture()
    out = []
    for key, val in fx.items():
        if isinstance(val, dict) and "_已知误伤" in val:
            for i, s in enumerate(val["句"]):
                out.append(pytest.param(key, s, val["说明"], id=f"{key}-{i}"))
    return out


@pytest.mark.parametrize("rule_id,sentence,reason", _fp_cases())
@pytest.mark.xfail(strict=True, reason="C10 实测发现的已知误伤，见 说明 字段；不改判据")
def test_known_false_positive_should_eventually_be_allowed(rule_id, sentence, reason, tmp_path):
    if rule_id in REPORT_STYLE_KEYS:
        assert not _hits_title_pattern(sentence), f"{reason}"
        return
    ids = _colloquial_hit_ids(sentence, tmp_path)
    assert rule_id not in ids, f"{reason}"


# ── ③ 无近形：跳过并计数（已在 test_print_coverage_summary 里统计） ─────────
def _no_near_form_cases():
    fx = _fixture()
    return [pytest.param(k, id=k) for k, v in fx.items()
            if isinstance(v, dict) and "_无近形" in v]


@pytest.mark.parametrize("rule_id", _no_near_form_cases())
def test_no_near_form_documented(rule_id):
    """不是留白——理由必须写清楚，供以后有人想到近形例时能替换掉这一条。"""
    fx = _fixture()
    reason = fx[rule_id]["_无近形"]
    assert len(reason) >= 6, f"{rule_id} 的无近形理由过于简单：{reason}"
