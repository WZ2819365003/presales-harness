#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事实安全闸回归。

设计上最要紧的是**误报率**：实测全稿 114 个带单位数值，最高频的是
`15 分钟`（28 次）、`5%`、`15 项`——都是作者自己定的设计参数，
把它们全报出来，闸第一天就会被绕过去。因此判据对准的是引用语气与专有名词，
不是数值本身。下面一半的用例在验"什么不该报"。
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
import check_fact_safety as S  # noqa: E402


def _cand(tmp_path, text: str):
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return S.candidates([p])


def _texts(tmp_path, text: str) -> set[str]:
    return {t for _, _, _, t in _cand(tmp_path, text)}


# ── 该报的 ────────────────────────────────────────────────────────────────
def test_org_name_detected(tmp_path):
    assert "南方能源大数据中心" in _texts(
        tmp_path, "## 节\n\n在设施层面，南方能源大数据中心已投入运行。\n")


def test_policy_doc_detected(tmp_path):
    assert "《某某实施方案》" in _texts(
        tmp_path, "## 节\n\n依据《某某实施方案》的部署，枢纽节点分批建设。\n")


@pytest.mark.parametrize("s", ["约 14.5 亿元", "已承载约 2000 架", "超过 95%"])
def test_quoted_data_detected(tmp_path, s):
    assert any(s in t for t in _texts(tmp_path, f"## 节\n\n该中心{s}，规模居前列。\n"))


# ── 不该报的（误报防护，占一半） ────────────────────────────────────────────
@pytest.mark.parametrize("s", ["取 20%", "设为 15 分钟", "共 15 项", "按 5% 计"])
def test_design_parameters_not_flagged(tmp_path, s):
    """作者写「取 20%」是设定，写「已达 20%」才是引用。判据是语气不是数值。"""
    assert not _texts(tmp_path, f"## 节\n\n本方案{s}，作为设计取值。\n")


@pytest.mark.parametrize("s", ["使单机柜功率密度由传统数据中心",
                               "供电保障边界是数据中心", "新能源场站", "户外场站"])
def test_generic_terms_not_flagged(tmp_path, s):
    """通称不是机构名。

    旧正则 `[一-龥]{2,12}(?:…数据中心|…)` 会贪心吞掉前面的正文——
    实测 45 个候选里 30 个是这么来的，闸直接变噪声源。
    """
    assert not _texts(tmp_path, f"## 节\n\n{s}的取值随工况变化。\n")


def test_candidate_count_is_small_on_real_draft():
    """真稿上候选数必须可控——超过二十项就说明判据又开始扫设计参数了。"""
    drafts = sorted(ROOT.glob("projects/20260806_*/草稿/0*.md"))
    if not drafts:
        pytest.skip("无草稿")
    n = len(S.candidates(drafts))
    assert n <= 20, f"候选 {n} 项，判据过宽（应对准引用语气与专有名词）"


# ── 登记表校验 ─────────────────────────────────────────────────────────────
# 这组用例原先 `next(ROOT.glob("projects/*/配置/数据来源.json"))` 抓**任意一个真实项目**
# 改坏再恢复，而闸读的是 `.current_project` 指向的那个——改坏的和读到的不是同一个，
# 于是"损坏输入应返 2"要么永远等不到 2、要么全凭当前项目是哪个碰运气。
# 现在改成：登记表来自 `as_current_project` 造的最小项目，改的和读的必然是同一份。
@pytest.fixture
def reg_file(as_current_project) -> Path:
    return as_current_project / "配置" / "数据来源.json"


def _run() -> int:
    return subprocess.run([sys.executable, str(SCRIPTS / "check_fact_safety.py")],
                          capture_output=True, text=True).returncode


def test_registry_without_evidence_returns_2(reg_file):
    """没有证据的登记等于把编造合法化。"""
    reg_file.write_text(json.dumps(
        {"登记": [{"id": "F-X", "规范文本": "某中心", "类别": "外部事实", "证据": {}}]},
        ensure_ascii=False), encoding="utf-8")
    assert _run() == 2


def test_registry_with_unknown_category_returns_2(reg_file):
    reg_file.write_text(json.dumps(
        {"登记": [{"id": "F-X", "规范文本": "某中心", "类别": "道听途说",
                   "证据": {"出处": "x"}}]}, ensure_ascii=False), encoding="utf-8")
    assert _run() == 2


def test_corrupt_registry_returns_2(reg_file):
    reg_file.write_text("{ 坏", encoding="utf-8")
    assert _run() == 2


def test_registered_draft_passes(as_current_project):
    """登记齐全的稿子必须返 0。

    原先这条断言的是"**当前**项目那 9 项事实都登记了"——那是项目状态，不是闸的行为：
    换个当前项目就红，红了也说不清是闸坏了还是那个项目没登全。
    现在对最小项目断言，验的是"登记齐全 → 放行"这条通路本身。
    """
    assert _run() == 0


def test_external_facts_have_provenance(reg_file):
    """外部事实的证据字段必须是「出处」，示意值必须是「标注句式」。"""
    reg = json.loads(reg_file.read_text(encoding="utf-8"))
    reg["登记"].append({
        "id": "F-T02", "规范文本": "某某中心", "类别": "外部事实",
        "证据": {"出处": "夹具虚构出处，仅用于校验证据字段的必备性"},
        "作用域": [], "失效时间": None, "豁免理由": None,
    })
    reg_file.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    for item in json.loads(reg_file.read_text(encoding="utf-8"))["登记"]:
        need = S.EVIDENCE[item["类别"]]
        assert item["证据"].get(need), f"{item['id']} 缺 {need}"
    assert _run() == 0, "证据齐全的登记不该被闸拦下"


def test_first_stage_is_warning_only(tmp_path):
    """第一阶段全部提示级——未登记不阻断出件，先跑一轮攒金标。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n某某电网公司已投运约 100 座变电站。\n", encoding="utf-8")
    r = subprocess.run([sys.executable, str(SCRIPTS / "check_fact_safety.py"), str(p)],
                       capture_output=True, text=True)
    assert r.returncode in (0, 1), "首轮不得阻断"
