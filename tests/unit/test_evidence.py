"""小节事实分发（上下文模块）：冻结事实、按节分发、哈希稳定、事实输入不截断、续跑一致。不花钱。"""

import json

import pytest

from presales.config import load_config
from presales.domain.evidence import Evidence, Fact, compile_sections
from presales.domain.messages import FactInputTooLongError, compose
from presales.intake.models import Draft, Item, Param, ResourceRow
from presales.intake.normalize import build_evidence

TOPICS = {
    "11": "资源现状。空压站与循环冷却水的采集、人工记录与证据缺口",
    "12": "目标与路径。先验证公辅时段迁移，再决定正式平台",
    "21": "平台架构。只读采集、计划审批、执行登记",
    "22": "实施推进。点表核验、离线仿真、小范围试点",
    "31": "收益测算。迁移电量、价差与投资回收",
    "32": "参数与现金流。运营费与折旧",
    "41": "风险与边界。异常暂停与回退",
    "42": "建议与下一步。尽调清单",
}


def _facts():
    return Evidence(
        facts=(
            Fact(
                id="F001",
                kind="现状",
                text="空压站已有总表与分表，循环冷却水只有人工记录",
                sources=("S004",),
            ),
            Fact(
                id="F002", kind="边界", text="平台只读采集，不直接下发控制指令", sources=("S010",)
            ),
            Fact(
                id="F003",
                kind="测算",
                text="年迁移电量",
                value=480000,
                unit="kWh",
                sources=("S007",),
            ),
            Fact(
                id="F004", kind="资源", text="东站空压｜现场签认后核定｜总表记录", sources=("S012",)
            ),
            Fact(id="F005", kind="待确认事项", text="工期待尽调核定", confirmed_by_user=True),
            Fact(id="F006", kind="目标", text="毫无关联的表述", sources=("S001",)),
        )
    )


def test_financial_facts_only_reach_the_finance_chapter():
    routed = compile_sections(_facts(), TOPICS)
    holders = {k for k, r in routed.items() if "F003" in r.fact_ids}
    assert holders == {"31", "32"}


def test_shared_boundaries_reach_every_section_but_not_focus_lists():
    routed = compile_sections(_facts(), TOPICS)
    assert all("[F002]" in r.shared_text for r in routed.values()), "共享边界在本章全部事实里"
    assert all("F002" not in r.fact_ids for r in routed.values()), "主述清单不重复列共享边界"


def test_resources_go_to_current_state_and_unmatched_facts_fall_back_to_default():
    routed = compile_sections(_facts(), TOPICS)
    assert {k for k, r in routed.items() if "F004" in r.fact_ids} == {"11"}
    assert {k for k, r in routed.items() if "F006" in r.fact_ids} == {"12"}, "目标类默认归 12"


def test_every_fact_reaches_at_least_one_section():
    routed = compile_sections(_facts(), TOPICS)
    seen = {f for r in routed.values() for f in r.fact_ids}
    seen |= {f.id for f in _facts().facts for r in routed.values() if f"[{f.id}]" in r.shared_text}
    assert seen == {f.id for f in _facts().facts}


def test_finance_lines_keep_the_original_definition():
    fact = Fact(
        id="F009",
        kind="测算",
        text="年迁移电量",
        value=780000,
        unit="kWh",
        quote="年迁移电量 | 780000 | kWh | 试算基线，不代表保底电量",
    )
    assert "不代表保底电量" in fact.line(), "口径限定语跟着数值走"


def test_routing_is_deterministic_and_hashed():
    first, again = compile_sections(_facts(), TOPICS), compile_sections(_facts(), TOPICS)
    assert {k: r.sha256 for k, r in first.items()} == {k: r.sha256 for k, r in again.items()}
    shared = next(r.shared_text for r in first.values() if "[F005]" in r.shared_text)
    assert "用户确认" in shared, "用户确认的事实在上下文里标明"
    assert "480000 kWh" in first["31"].text and "S007" in first["31"].source_ids


def test_section_facts_are_never_truncated():
    context = load_config().context
    too_long = "事" * (context.budgets["小节事实"] + 1)
    with pytest.raises(FactInputTooLongError):
        compose({"_head": "写", "小节事实": too_long}, set(), context)
    message, ledger = compose({"_head": "写", "小节事实": "- [F001] 事实"}, set(), context)
    assert "本节主述的已核验事实" in message and ledger["小节事实"] > 0


def test_confirmed_draft_freezes_into_numbered_facts():
    draft = Draft(
        name="试点",
        customer="园区",
        sections={
            "现状": [Item(text="甲站有总表", sources=["S004"], status="ok")],
            "边界": [Item(text="只读采集", sources=["S010"], status="用户确认")],
        },
        financial={
            "年迁移电量": Param(value=480000, sources=["S007"], quote="48 万 kWh", status="ok")
        },
        resources=[ResourceRow(cells=["东站", "核定", "总表"], sources=["S012"], status="ok")],
    )
    evidence = build_evidence(draft)
    assert [f.id for f in evidence.facts] == ["F001", "F002", "F003", "F004"]
    assert [f.kind for f in evidence.facts] == ["现状", "边界", "测算", "资源"]
    finance = evidence.facts[2]
    assert (finance.value, finance.unit, finance.quote) == (480000, "kWh", "48 万 kWh")
    assert evidence.facts[1].confirmed_by_user and not evidence.facts[0].confirmed_by_user
    assert Evidence.model_validate(json.loads(evidence.model_dump_json())) == evidence


def test_every_section_sees_all_facts_of_its_chapter():
    from presales.domain.evidence import chapter_text

    routed = compile_sections(_facts(), TOPICS)
    for key, record in routed.items():
        for fact in _facts().facts:
            if fact.kind != "测算":
                assert f"[{fact.id}]" in record.shared_text, f"{key} 看不到 {fact.id}"
    assert routed["11"].shared_text == chapter_text(_facts(), finance=False)


def test_financial_values_only_in_chapter_three():
    from presales.domain.evidence import chapter_text

    assert "480000 kWh" in chapter_text(_facts(), finance=True)
    other = chapter_text(_facts(), finance=False)
    assert "年迁移电量" in other and "480000" not in other, "非测算章只列参数名"


def test_focus_and_shared_slots_are_hashed_separately():
    routed = compile_sections(_facts(), TOPICS)
    assert routed["11"].shared_sha256 == routed["12"].shared_sha256, "同章两节看到同一份全量事实"
    assert routed["11"].shared_sha256 != routed["31"].shared_sha256, "测算章的全量事实带数值"
    assert routed["11"].sha256 != routed["12"].sha256


ORIGINAL = "## 01-调研纪要.docx\n冷冻库预降温不得低于 -22℃，融霜间隔最长 8 小时。"


def test_brief_puts_customer_original_before_the_organized_facts():
    from presales.domain.evidence import brief_text

    text = brief_text(_facts(), ORIGINAL, finance=False)

    assert text.index("-22℃") < text.index("[F001]"), "原文在前，整理要点作索引"
    assert "以原文为准" in text
    assert "480000" not in text, "整理要点里测算数值仍只给第三章"


def test_brief_without_original_is_the_organized_facts_only():
    from presales.domain.evidence import brief_text, chapter_text

    assert brief_text(_facts(), finance=False) == chapter_text(_facts(), finance=False)


def test_section_manifest_records_the_original_it_was_given():
    with_original = compile_sections(_facts(), TOPICS, ORIGINAL)
    without = compile_sections(_facts(), TOPICS)

    assert "-22℃" in with_original["11"].shared_text
    assert with_original["11"].shared_sha256 != without["11"].shared_sha256
    assert with_original["11"].text == without["11"].text, "本节主述的清单不变"


def test_brief_slot_can_hold_everything_the_organizer_reads():
    from presales.config import AppConfig

    config = load_config()
    assert config.context.budgets["交底"] >= config.intake.max_context_chars
    data = config.model_dump()
    data["context"]["budgets"]["交底"] = config.intake.max_context_chars - 1
    with pytest.raises(ValueError, match="交底"):
        AppConfig.model_validate(data)
