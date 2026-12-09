"""钉住上下文槽位拼装与规划校验。"""

import json
from pathlib import Path

import pytest

from materials import board, context

BRIEF = json.loads(Path("config/scenarios/cold-chain.json").read_text())["brief"]
KEYS = ["11", "12", "21", "22", "31", "32", "41", "42"]
NARRATIVE = ["11", "12", "21", "22", "41", "42"]


def test_compose_sends_once_slots_only_once():
    sent: set[str] = set()
    _, first = context.compose({"交底": "甲", "禁用词": "一步到位"}, sent)
    message, second = context.compose({"交底": "甲", "禁用词": "一步到位"}, sent)
    assert first["交底"] == 1
    assert second["交底"] == 0
    assert "不再重复" in message


def test_compose_truncates_over_budget_slot_and_records_it():
    _, ledger = context.compose({"契约": "x" * (context.BUDGET["契约"] + 10)}, set())
    assert ledger["契约·截断"] is True


def test_compose_refuses_to_cut_the_brief():
    with pytest.raises(ValueError, match="不能截断"):
        context.compose({"交底": "甲" * (context.BUDGET["交底"] + 1)}, set())


def test_compact_feedback_keeps_only_actionable_lines():
    problem = (
        "📄 logs/x.md\n  ❌ 第11行 「千瓦时」（单位写法）\n      ↳ 改为：kWh\n\n合计：阻断 1 处"
    )
    text = context.compact_feedback([problem], "")
    assert "第11行" in text
    assert "改为：kWh" in text
    assert "合计" not in text


def _plan(units_per_section: int = 4) -> dict:
    points = [
        {"id": f"K{i}", "内容": "暂停计划并由原控制系统保温", "主述": k, "指回": []}
        for i, k in enumerate(KEYS, 1)
    ]
    sections = {k: {"须展开": ["试点范围与通过判据", "责任方与产物"], "不写": []} for k in KEYS}
    units = {
        k: [{"标题": f"单元{j}", "覆盖": "覆盖范围"} for j in range(units_per_section)]
        for k in NARRATIVE
    }
    return {"要点": points, "各节": sections, "单元": units}


def test_normalize_maps_english_keys_and_strips_heading_marks():
    raw = {"units": {"11": [{"title": "### 1.2 甲站资源", "cover": "范围"}]}}
    assert board.normalize(raw) == {"单元": {"11": [{"标题": "甲站资源", "覆盖": "范围"}]}}


def test_balance_repairs_extra_closing_bracket():
    assert json.loads(board.balance('{"a":[1,2]]}')) == {"a": [1, 2]}


def test_validate_accepts_well_formed_plan():
    sizes = dict.fromkeys(NARRATIVE, 600)
    assert board.validate(_plan(4), BRIEF, KEYS, 20000, sizes) == []


def test_validate_rejects_numbers_not_in_brief():
    plan = _plan()
    plan["要点"][0]["内容"] = "稳定年可迁移电量 52 万 kWh"
    errors = board.validate(plan, BRIEF, KEYS)
    assert any("52 万 kWh" in e for e in errors)


def test_validate_gives_exact_unit_corrections_when_total_is_off():
    sizes = dict.fromkeys(NARRATIVE, 600)
    errors = board.validate(_plan(2), BRIEF, KEYS, 20000, sizes)
    assert errors
    assert errors[0].startswith("各叙述节单元合计")
    assert "改为" in errors[0]


def test_division_lists_own_points_and_others_as_pointers():
    titles = {k: f"标题{k}" for k in KEYS}
    text = board.division(_plan(), "12", titles)
    assert "本节主述" in text
    assert "K2" not in text and "《" not in text, "内部编号不进写作消息"
    assert "见“标题11”" in text
    assert "最多一句指回" in text
