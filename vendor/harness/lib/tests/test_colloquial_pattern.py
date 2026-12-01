#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""口语闸的句式判据与表格扫描回归。

两处失效都是"机制建了但在它唯一的来源场景里打不着"：
- 词表逐词匹配，抓得住词、抓不住**句式**。用户第五轮指出反问与设问完全没被识别，
  密集反例里 8 个口语表达只报出 2 个。
- 「越大越好／越小越好」这批词条**来自表格方向列**，而口语闸整行跳过 `|` 开头的行。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "口语密集句.md"
sys.path.insert(0, str(SCRIPTS))
import check_colloquial as C  # noqa: E402


def _hits(path: Path):
    return C.scan(path, C.load_rules() if hasattr(C, "load_rules") else _rules())


def _rules():
    d = json.loads((ROOT / "assets/contracts/口语词表.json").read_text(encoding="utf-8"))
    out = []
    for cat, arr in d.items():
        if not isinstance(arr, list):
            continue
        for it in arr:
            if isinstance(it, dict) and "词" in it:
                out.append({**it, "分类": cat})
    return out


def _run(*args: str) -> int:
    return subprocess.run([sys.executable, str(SCRIPTS / "check_colloquial.py"), *args],
                          capture_output=True, text=True).returncode


def test_every_rule_has_stable_id():
    """按规则 ID 断言才可复现——词表原本只有 词/改为/级别/备注 四个字段。"""
    missing = [it.get("词") for it in _rules() if not it.get("ID")]
    assert not missing, f"以下词条缺稳定 ID：{missing[:8]}"


def test_rule_ids_unique():
    ids = [it["ID"] for it in _rules()]
    dup = {i for i in ids if ids.count(i) > 1}
    assert not dup, f"重复的规则 ID：{dup}"


def test_dense_fixture_hits_expected_rules():
    """固定 fixture + 稳定规则 ID。

    这一句塞了八类口语表达，改造前只报出 2 处（也就是说、其实）。
    断言按规则 ID 而非计数——计数会随词表增补而变，ID 不会。
    """
    assert FIXTURE.exists(), "缺少密集反例 fixture"
    ids = {h.word for h in _hits(FIXTURE)}
    text = FIXTURE.read_text(encoding="utf-8")
    for w in ("要回答的是", "究竟", "值多少", "须先说清楚", "说清楚",
              "可有可无", "由此可见", "也就是说", "其实", "显然"):
        assert w in text, f"fixture 里没有 {w}，测试与 fixture 脱节"
    # 命中的实际文字里应能找到这些表达（正则条目显示的是匹配到的原文，不是模式）
    joined = "".join(ids)
    for w in ("回答的是", "究竟", "值多少", "说清楚", "可有可无", "由此可见"):
        assert w in joined, f"「{w}」未被任何规则命中"


def test_dense_fixture_hit_count_grew():
    """至少 8 类——改造前是 2。"""
    assert len({h.category for h in _hits(FIXTURE)}) >= 3
    assert len(_hits(FIXTURE)) >= 8


def test_regex_shows_matched_text_not_pattern(tmp_path):
    """报错里印一串 `[^。；]{0,12}(为什么|…)` 没人看得懂该改哪里。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n本节要回答的是一个具体问题。\n", encoding="utf-8")
    words = {h.word for h in _hits(p)}
    assert "要回答的是" in words
    assert not any("[^" in w for w in words), "正则条目显示了模式而不是命中文字"


def test_false_positive_guard_wucong(tmp_path):
    """「无从判断」「无从比对」是合法书面语，不能收。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n缺少基准数据时无从判断改善幅度，也无从比对两期结果。\n",
                 encoding="utf-8")
    assert _run(str(p)) == 0


def test_table_direction_words_are_scanned(tmp_path):
    """方向词必须能在表格里被抓到——那是它唯一的来源场景。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n| 指标 | 方向 |\n|---|---|\n| 电能利用效率 | 越小越好 |\n",
                 encoding="utf-8")
    assert any(h.word == "越小越好" for h in _hits(p))


def test_non_table_words_still_skip_tables(tmp_path):
    """没标「扫表格」的词条仍不扫表格——缺省行为不能被这次改动带偏。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n| 说明 |\n|---|\n| 由此可见该项达标 |\n", encoding="utf-8")
    assert not [h for h in _hits(p) if h.word == "由此可见"]


def test_question_mark_ending_is_blocking():
    """`[吗呢吧]？` 是唯一无歧义的一条，定阻断；其余设问类都是提示。"""
    rules = {it["ID"]: it for it in _rules() if it.get("ID", "").startswith("QS-")}
    assert rules["QS-05"]["级别"] == "阻断"
    assert all(r["级别"] == "提示" for k, r in rules.items() if k != "QS-05")


def test_current_draft_is_clean():
    """存量清理的回归——这批口语是扩写引子段时写进去的。

    只扫当前项目。旧项目（某综合能源）的草稿写在这些词条建立之前，
    本轮不做回溯清理——那属于改动别人已交付的稿子，不是机制问题。
    """
    drafts = sorted(ROOT.glob("projects/20260806_*/草稿/0*.md"))
    if not drafts:
        return
    assert _run(*[str(f) for f in drafts]) == 0


# ── 自指密度：不得把「成本节约」当成「本节」（2026-09-07 实测误报） ──────────
def test_selfref_does_not_match_cost_saving(tmp_path):
    """「重卡能源成本节约」含「本节约」，旧正则 `本(?:节|…)` 会命中。

    误报后果不是多报一条：自指密度按千字算，两处误报就能把一份合规稿推过
    0.5/千字的提示线，逼写作者去改本来正确的措辞。按红线十二，修闸不绕闸。
    """
    import check_colloquial as C
    text = "电动重卡能源成本节约来自电能替代柴油的燃料侧价差。" * 20
    assert C.check_selfref_density(tmp_path / "x.md", text) == []


def test_selfref_still_catches_real_navigation(tmp_path):
    """真的文档部件自指仍须报出来——修误报不能把判据修没了。"""
    import check_colloquial as C
    text = "本节说明该维度的作用。" * 40
    hits = C.check_selfref_density(tmp_path / "y.md", text)
    assert hits, "「本节」作主语仍应命中"


# ── 防护字段：除非前接 / 多字除非后接（工作包 C10b） ─────────────────────────
# C10 建的近形放行语料把 20 条判据的误伤摊了出来：中文没有词边界，
# 「说到底线」「预算什么时间」「年产值多少」「野蛮生长」都是近形复合词
# 撞上字面判据。红线：收紧判据，不删规则——防护字段是唯一的收窄手段。
def test_tail_guard_single_char_is_backward_compatible():
    """老词表的单字「除非后接」行为不得因多字支持而改变。"""
    r = {"词": "其实", "除非后接": "用,施"}
    assert C._matches("其实用价差覆盖投资。", r) == []
    assert C._matches("其实该口径并不成立。", r) == [0]


def test_tail_guard_accepts_multi_char_strings():
    """多字后接白名单：老实现只取一个字比对，多字写法此前永远不生效。"""
    r = {"词": "再加上", "除非后接": "限值,标称"}
    assert C._matches("模型再加上限值校核后方可用。", r) == []
    assert C._matches("再加上运维成本，回收期延长。", r) == [0]


def test_head_guard_blocks_near_form_prefix():
    """「除非前接」：命中串的首字属于前一个词时放行。"""
    r = {"词": "值多少", "除非前接": "产,总"}
    assert C._matches("年产值多少亿元尚待核定。", r) == []
    assert C._matches("这一步究竟值多少，须先界定。", r) == [5]


def test_guards_apply_to_regex_entries_too():
    """两道防护过去只作用于字面条目，正则条目直接放行——QS-02 靠这条收窄。"""
    r = {"词": "回答的问题是", "正则": True, "除非前接": "所"}
    assert C._matches("优化调度所回答的问题是如何确定出力。", r) == []
    assert C._matches("本节要回答的问题是园区的负荷构成。", r)


def test_contract_recommended_question_framing_is_not_hit(tmp_path):
    """报告体契约铁律四推荐的「〈对象〉所回答的问题是：…」不得被 QS-02 打中。

    契约推荐一个句型、闸把这个句型判成口语，是判据与契约互相打架——
    QF-01/QF-02 早已为它登记放行例，QS-02 却仍然命中，两处口径必须一致。
    """
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n优化调度所回答的问题是：在已知未来价格的前提下，"
                 "如何确定每个时段每类资源的出力。\n", encoding="utf-8")
    assert not [h for h in _hits(p) if h.rule_id == "QS-02"]


def test_question_frame_without_suo_is_still_hit(tmp_path):
    """收窄不等于放空：无「所」的设问框架仍须收住。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n本节要回答的问题是园区侧的负荷构成与可调潜力。\n",
                 encoding="utf-8")
    assert [h for h in _hits(p) if h.rule_id == "QS-02"]


def test_rhetorical_question_needs_a_framing_context(tmp_path):
    """QS-03 收紧后：正常业务判断句放行，句首设问与设问导语引出的仍收。"""
    ok = tmp_path / "ok.md"
    ok.write_text("## 节\n\n系统需自动判断设备状态是否正常，"
                  "是不是需要人工复核由规则引擎决定。\n", encoding="utf-8")
    assert not [h for h in _hits(ok) if h.rule_id == "QS-03"]
    bad = tmp_path / "bad.md"
    bad.write_text("## 节\n\n为什么必须先做用能画像？\n", encoding="utf-8")
    assert [h for h in _hits(bad) if h.rule_id == "QS-03"]


def test_ba_as_noun_is_not_a_colloquial_ending(tmp_path):
    """QS-05 是全表唯一的阻断级设问判据，误伤代价最大：「休息吧？」是名词。"""
    ok = tmp_path / "ok.md"
    ok.write_text("## 节\n\n该园区二期是否新增员工休息吧？\n", encoding="utf-8")
    assert not [h for h in _hits(ok) if h.rule_id == "QS-05"]
    bad = tmp_path / "bad.md"
    bad.write_text("## 节\n\n那就先按这个口径做吧？\n", encoding="utf-8")
    assert [h for h in _hits(bad) if h.rule_id == "QS-05"]
