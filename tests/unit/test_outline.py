"""AI 大纲：校验规则、固定插入测算章、存取、提示词里的档位。"""

from presales.scenario import outline as outlines


def _chapter(title, n, kind="架构"):
    return {"标题": title, "节": [{"标题": f"{title}{i}", "块型": kind, "范围": "写什么"}
                                  for i in range(n)]}  # fmt: skip


def _reply(*chapters, tier="详版"):
    return {"档位": tier, "理由": "要深入技术交流", "章": list(chapters)}


def test_valid_reply_gets_finance_chapter_as_third():
    data = _reply(_chapter("项目背景", 1, "背景"), _chapter("总体方案", 3, "架构"),
                  _chapter("实施计划", 2, "实施"), _chapter("运营模式", 2, "能力"))  # fmt: skip
    value, errors = outlines.from_reply(data, "auto")
    assert errors == [] and value is not None
    assert value.tier == "详版" and value.source == "ai"
    titles = [t for t, _ in value.chapters]
    assert titles[2] == "成本与收益测算" and len(titles) == 5
    assert list(value.sections())[:5] == ["11", "21", "22", "23", "31"]
    assert value.sections()["11"][2] == 1  # 块型“背景”→ 01


def test_user_choice_wins_over_ai_tier():
    data = _reply(_chapter("甲", 1), _chapter("乙", 2), _chapter("丙", 1), tier="详版")
    value, _ = outlines.from_reply(data, "简版")
    assert value is not None and value.tier == "简版"


def test_rules_reject_bad_outlines():
    too_few, errors = outlines.from_reply(_reply(_chapter("甲", 1), _chapter("乙", 2)), "中版")
    assert too_few is None and any("3–8 章" in e for e in errors)
    thin, errors = outlines.from_reply(
        _reply(_chapter("甲", 1), _chapter("乙", 1), _chapter("丙", 1)), "中版"
    )
    assert thin is None and any("2–9 节" in e for e in errors)
    bad_kind, errors = outlines.from_reply(
        _reply(_chapter("甲", 1, "随便"), _chapter("乙", 2), _chapter("丙", 1)), "中版"
    )
    assert bad_kind is None and any("块型" in e for e in errors)
    no_tier, errors = outlines.from_reply({"章": []}, "auto")
    assert no_tier is None and any("档位" in e for e in errors)


def test_titles_are_safe_for_file_names_and_round_trip(tmp_path):
    data = _reply(_chapter("现状/问题", 1), _chapter("方案", 2), _chapter("建议", 1))
    value, _ = outlines.from_reply(data, "中版")
    assert value is not None and value.chapters[0][0] == "现状问题"
    outlines.save(tmp_path, value)
    assert outlines.load(tmp_path) == value


def test_prompt_mentions_skeletons_and_auto():
    auto = outlines.prompt("交底", "auto", ["要有储能"])
    assert all(name in auto for name in outlines.GRADES) and "要有储能" in auto
    fixed = outlines.prompt("交底", "简版", [])
    assert "档位已定为简版" in fixed
