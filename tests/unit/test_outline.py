"""AI 大纲：校验规则、测算章占位、图位归属、存取、提示词里的档位。"""

import json
from typing import Any

from presales.scenario import calc_catalog
from presales.scenario import outline as outlines


def _chapter(title, n, kind="架构"):
    return {"标题": title, "节": [{"标题": f"{title}{i}", "块型": kind, "范围": "写什么"}
                                  for i in range(n)]}  # fmt: skip


FINANCE = {"测算章": True}
SHIFT = [{"项": "load_shift", "判断": "启用", "理由": "有可迁移负荷"}]


def _reply(*chapters, tier="详版", calc=None):
    data = {"档位": tier, "理由": "要深入技术交流", "章": list(chapters)}
    if FINANCE in chapters:
        data["测算项"] = SHIFT if calc is None else calc
    return data


def test_finance_chapter_goes_where_the_ai_put_it():
    data = _reply(
        _chapter("项目背景", 1, "背景"),
        _chapter("总体方案", 3, "架构"),
        _chapter("实施计划", 2, "实施"),
        FINANCE,
        _chapter("运营模式", 2, "能力"),
    )
    value, errors = outlines.from_reply(data, "auto")
    assert errors == [] and value is not None
    assert value.tier == "详版" and value.source == "ai"
    titles = [t for t, _ in value.chapters]
    assert titles[3] == "成本与收益测算" and len(titles) == 5
    assert outlines.finance_number(value.chapters) == "4"
    assert value.sections()["11"][2] == 1  # 块型“背景”→ 01
    owners = outlines.figure_owners(value.chapters)
    # 现状图找不到现状块，落到背景节；架构图落到架构节；流程图落到实施节；测算图跟着第 4 章，
    # 敏感性图放测算章后面一章（没有建议块时取下一章第一节）
    assert owners == {"11": "11", "21": "21", "22": "31", "31": "41", "32": "42", "41": "51"}


def test_no_finance_chapter_means_no_calc_figures():
    data = _reply(_chapter("现状", 1, "现状"), _chapter("平台建设", 2, "架构"))
    value, errors = outlines.from_reply(data, "中版")
    assert errors == [] and value is not None
    assert outlines.finance_number(value.chapters) is None
    owners = outlines.figure_owners(value.chapters)
    assert set(owners) == {"11", "21", "22"} and owners["11"] == "11" and owners["21"] == "21"
    assert owners["22"] == "22"  # 没有流程类节：用还没放图的节


def test_template_outline_keeps_old_figure_places():
    value = outlines.template_outline()
    assert outlines.figure_owners(value.chapters) == {
        "11": "11", "21": "21", "22": "22", "31": "31", "32": "32", "41": "41"
    }  # fmt: skip


def test_user_choice_wins_over_ai_tier():
    data = _reply(_chapter("甲", 1), _chapter("乙", 2), FINANCE, tier="详版")
    value, _ = outlines.from_reply(data, "简版")
    assert value is not None and value.tier == "简版"


def test_rules_reject_bad_outlines():
    too_few, errors = outlines.from_reply(_reply(_chapter("甲", 1), FINANCE), "中版")
    assert too_few is None and any("2–8 章" in e for e in errors)
    empty, errors = outlines.from_reply(_reply(_chapter("甲", 0), _chapter("乙", 1)), "中版")
    assert empty is None and any("1–9 节" in e for e in errors)
    two, errors = outlines.from_reply(
        _reply(_chapter("甲", 1), FINANCE, _chapter("乙", 1), FINANCE), "中版"
    )
    assert two is None and any("最多放一个" in e for e in errors)
    bad_kind, errors = outlines.from_reply(
        _reply(_chapter("甲", 1, "随便"), _chapter("乙", 2), _chapter("丙", 1)), "中版"
    )
    assert bad_kind is None and any("块型" in e for e in errors)
    no_tier, errors = outlines.from_reply({"章": []}, "auto")
    assert no_tier is None and any("档位" in e for e in errors)


def test_titles_are_safe_for_file_names_and_round_trip(tmp_path):
    data = _reply(_chapter("现状/问题", 1), _chapter("方案", 2), FINANCE, _chapter("建议", 1))
    value, _ = outlines.from_reply(data, "中版")
    assert value is not None and value.chapters[0][0] == "现状问题"
    outlines.save(tmp_path, value)
    assert outlines.load(tmp_path) == value


def test_prompt_mentions_skeletons_and_auto():
    auto = outlines.prompt("交底", "auto", ["要有储能"])
    assert all(name in auto for name in outlines.GRADES) and "要有储能" in auto
    fixed = outlines.prompt("交底", "简版", [])
    assert "档位已定为简版" in fixed


def test_revision_shows_finance_chapter_as_placeholder(tmp_path):
    data = _reply(_chapter("现状", 1, "现状"), FINANCE, _chapter("建议", 1, "建议"))
    value, _ = outlines.from_reply(data, "中版")
    assert value is not None
    outlines.save(tmp_path, value)
    (tmp_path / outlines.SAVED).rename(tmp_path / outlines.PREVIOUS)
    text = outlines.revision(tmp_path, "加一章运营模式")
    assert text is not None and '{"测算章": true}' in text and "测算边界" not in text
    again, errors = outlines.from_reply(outlines._as_reply(value), "中版")
    assert errors == [] and again == value


KNOWN = calc_catalog.exclusions(calc_catalog.load())


def test_calc_plan_is_checked_against_catalog():
    chapters = (_chapter("甲", 1), _chapter("乙", 2), FINANCE)
    plan = [
        {"项": "load_shift", "判断": "启用", "理由": "有移峰"},
        {"项": "system_opex", "判断": "缺参数", "理由": "没给运维费"},
        {"新增": "蒸汽余热/回收", "类": "收益", "判断": "启用", "理由": "资料提到余热"},
    ]
    value, errors = outlines.from_reply(_reply(*chapters, calc=plan), "中版", KNOWN)
    assert errors == [] and value is not None
    assert value.enabled() == ["load_shift"]
    assert value.added() == [
        {"项": "蒸汽余热回收", "判断": "启用", "理由": "资料提到余热", "新增": True, "类": "收益"}
    ]
    again, errors = outlines.from_reply(outlines._as_reply(value), "中版", KNOWN)
    assert errors == [] and again == value


def test_calc_plan_rejects_unknown_clashing_or_empty():
    chapters = (_chapter("甲", 1), _chapter("乙", 2), FINANCE)
    unknown = [{"项": "magic", "判断": "启用", "理由": "x"}]
    _, errors = outlines.from_reply(_reply(*chapters, calc=unknown), "中版", KNOWN)
    assert any("不在建议项里" in e for e in errors)
    clash = [{"项": i, "判断": "启用", "理由": "x"} for i in ("demand_response", "dr_agent_share")]
    _, errors = outlines.from_reply(_reply(*chapters, calc=clash), "中版", KNOWN)
    assert any("互斥" in e for e in errors)
    none_on = [{"项": "load_shift", "判断": "不启用", "理由": "医院没有可移峰负荷"}]
    _, errors = outlines.from_reply(_reply(*chapters, calc=none_on), "中版", KNOWN)
    assert any("至少启用一个" in e for e in errors)
    missing = {"档位": "中版", "理由": "x", "章": list(chapters)}
    _, errors = outlines.from_reply(missing, "中版", KNOWN)
    assert any("测算项" in e for e in errors)


def test_no_finance_chapter_ignores_calc_plan():
    data = {**_reply(_chapter("甲", 1), _chapter("乙", 1)), "测算项": SHIFT}
    value, errors = outlines.from_reply(data, "中版", KNOWN)
    assert errors == [] and value is not None and value.calc == ()


def test_prompt_lists_catalog():
    text = outlines.prompt("交底", "auto", [], calc_catalog.summary(calc_catalog.load()))
    assert "load_shift" in text and "测算项" in text


class _Sessions:
    """假会话：记下收到的提示词，按顺序回放给定回复。"""

    def __init__(self, *replies):
        self.replies, self.heads = list(replies), []

    def ask(self, _session, _label, slots, agent):  # noqa: ARG002
        self.heads.append(next(iter(slots.values())))
        return json.dumps(self.replies.pop(0), ensure_ascii=False), None


def _ctx(tmp_path, sessions, **job) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(work=tmp_path, sessions=sessions, job={"tier": "详版", **job},
                           event=lambda *a, **k: None)  # fmt: skip


def test_feedback_keeps_the_chosen_tier_and_failed_revision_keeps_previous(tmp_path):
    from presales.agents import outliner

    chapters = (_chapter("背景", 1, "背景"), _chapter("方案", 2), _chapter("实施", 2, "实施"))
    first, _ = outlines.from_reply(_reply(*chapters, tier="详版"), "详版")
    assert first is not None
    outlines.save(tmp_path, first)
    (tmp_path / outlines.SAVED).replace(tmp_path / outlines.PREVIOUS)
    sessions = _Sessions(_reply(*chapters, tier="中版"), {"坏": 1}, {"坏": 2})
    value = outliner.make_outline(_ctx(tmp_path, sessions, outline_feedback="第二章多写实施"),
                                  "交底", [])  # fmt: skip
    assert value.tier == "详版", "意见没提档位：保持上一版的详版"
    assert "详版" in sessions.heads[0]
    (tmp_path / outlines.SAVED).unlink()
    value = outliner.make_outline(_ctx(tmp_path, sessions, outline_feedback="再加一章"), "交底", [])
    assert value == first, "改大纲两次不合格：沿用上一版，不回落模板"
