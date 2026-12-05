"""方案正文里不能点名历史案例里的其他客户（陷阱工况发现：写作引用了别家客户的名字）。"""

import json

from presales.agents import prompts
from presales.gates import sections


def test_customer_names_come_from_case_file_names():
    names = sections.case_customer_names(
        ["06-历史案例-澜川电子厂.docx", "案例_星河科技有限公司.pdf"]
    )
    assert names == ["澜川电子厂", "澜川", "星河科技有限公司", "星河科技"]
    assert sections.case_customer_names(["历史案例-A厂.docx"]) == ["A厂"], (
        "太短的简称不收，免得误伤"
    )


def test_section_naming_another_customer_is_returned(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / sections.OTHER_CUSTOMERS).write_text(
        json.dumps(["澜川电子厂", "澜川"], ensure_ascii=False)
    )
    body = "## 空压站优化\n澜川电子厂案例证明，群控结合检漏能够形成节电效果。"
    problems = sections._other_customer_problems(tmp_path, body)
    assert problems and "澜川电子厂、澜川" in problems[0] and "不提出处" in problems[0]
    assert sections._other_customer_problems(tmp_path, "## 空压站优化\n先治理泄漏再上群控。") == []


def test_no_case_files_means_no_check(tmp_path):
    assert sections._other_customer_problems(tmp_path, "澜川电子厂") == []


def test_writer_rule_says_cases_are_only_for_style():
    assert "历史案例只作写法参考：不写其客户名称，不引用其数字" in prompts._COMMON


def test_internal_traces_in_a_section_are_returned():
    from presales.gates import sections as gate

    body = (
        "## 用电基线\n空压站年用电 438 万 kWh [S021]，调研阶段的 520 万初估已修正，不进入现金流。"
    )
    problems = gate._trace_problems(body)
    assert problems
    for term in ("初估", "已修正", "不进入现金流", "[S021]"):
        assert term in problems[0]
    clean = (
        "## 用电基线\n空压站年用电约 438 万 kWh，是节能测算的基础。"
        "尚需与贵方在详细设计阶段共同确认计量口径。"
    )
    assert gate._trace_problems(clean) == []


def test_block_id_lists_are_caught():
    from presales.gates import sections as gate

    assert gate._trace_problems("峰段电价 1.08 元/kWh [S002, S017]。")


def test_business_wording_about_verification_is_allowed():
    body = "对时间戳不一致的数据，应先标识为待核验数据，并纳入设备资料库统一管理。"
    assert sections._trace_problems(body) == [], "数据治理里的正当说法不退稿"


def test_scrub_removes_only_sentences_that_must_not_reach_the_customer(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / sections.OTHER_CUSTOMERS).write_text(json.dumps(["澜川电子厂", "澜川"]))
    (tmp_path / sections.SUPERSEDED).write_text(json.dumps(
        {"rows": [{"对象": "空压站年用电量", "旧值": "520万kWh", "新值": "438万kWh"}]},
        ensure_ascii=False))  # fmt: skip
    body = (
        "## 触发复核条件\n\n"
        "群控与检漏结合可以形成稳定节电效果。澜川案例证明了这一点。"
        "空压站年用电 438 万 kWh [S012]。\n\n"
        "与 520 万 kWh 的初估相比差异较大。后续按月复核。\n\n"
        "| 条件 | 处理 |\n|---|---|\n| 压差低于 10Pa | 暂停 |\n| 参照澜川做法 | 复核 |\n"
    )
    cleaned, removed = sections.scrub(tmp_path, body)
    assert "澜川" not in cleaned and "520" not in cleaned and "[S012]" not in cleaned
    assert "群控与检漏结合可以形成稳定节电效果。" in cleaned and "后续按月复核。" in cleaned
    assert "| 压差低于 10Pa | 暂停 |" in cleaned and "| 条件 | 处理 |" in cleaned
    assert len(removed) == 3


def test_mixed_feedback_rewrites_every_affected_unit(tmp_path, monkeypatch):
    from presales.config import default_config
    from presales.domain import text
    from presales.domain.section import SectionSpec

    names = ["设备", "收益", "决策", "其他"]
    spec = SectionSpec("41", "建议", 1, "", units=[{"标题": n} for n in names], target=600)
    (tmp_path / "logs").mkdir()
    (tmp_path / sections.OTHER_CUSTOMERS).write_text(json.dumps(["澜川"]))
    (tmp_path / sections.SUPERSEDED).write_text(
        json.dumps({"rows": [{"旧值": "520万kWh", "新值": "438万kWh"}]})
    )
    body = (
        "## 建议\n客户交底给出边界。\n### 设备\n澜川的案例。\n\n\n"
        "### 收益\n原为 520 万 kWh [S012]。\n### 决策\n"
        + "说明实施安排。" * 25
        + "\n### 其他\n正常内容。"
    )
    monkeypatch.setattr(sections, "_harness_problems", lambda *_: [])
    problems = sections.check_section(tmp_path, spec, body, default_config().writing)
    assert len(problems) == 4  # 仍退回缺表、别家名称、内部标记和旧数字
    assert set(text.locate(problems, body, names)) == {text.LEAD, "设备", "收益", "决策"}
    assert text.locate([*problems, "缺少位置信息的问题"], body, names) == []
