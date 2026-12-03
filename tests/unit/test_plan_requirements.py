"""规划逐条分配资料里的具体要求：每条要么分给一个小节，要么写明不适用的理由。"""

from presales.domain import plan

KEYS = ["11", "21", "41"]
REQS = [
    {"id": "R1", "text": "储能舱防火间距不小于 12 米", "source": "招标技术要求"},
    {"id": "R2", "text": "平台须支持国产数据库", "source": "招标技术要求"},
    {"id": "R3", "text": "园区周四消防演练", "source": "往来邮件"},
]


def _errors(given):
    return plan._check_requirements({"要求": given} if given is not None else {}, KEYS,
                                    [r["id"] for r in REQS])  # fmt: skip


def test_every_requirement_must_be_assigned_or_explained():
    assert _errors({"R1": "21", "R2": "21", "R3": "不适用：现场安排，与方案无关"}) == []
    assert _errors(None) == ["缺少“要求”分配：R1, R2, R3 每条都要分给一个小节。"]
    errors = _errors({"R1": "21", "R2": "99", "R3": "不适用"})
    assert any("R2" in e and "不存在" in e for e in errors)
    assert any("R3" in e and "理由" in e for e in errors)
    assert any("R1" in e for e in _errors({"R2": "21", "R3": "11"}))


def test_no_requirements_means_no_check():
    assert plan._check_requirements({}, KEYS, []) == []


def test_prompt_lists_requirements_and_sections_get_only_their_own():
    budget = plan.UnitBudget(20000, {"11": 900}, __import__("presales.config", fromlist=["x"])
                             .load_config().length)  # fmt: skip
    prompt = plan.plan_prompt("交底", {"11": ("现状", "", 1, "写现状")}, budget, REQS)
    assert "R1（招标技术要求）：储能舱防火间距不小于 12 米" in prompt and '"要求"' in prompt
    assert "R1" not in plan.plan_prompt("交底", {"11": ("现状", "", 1, "写现状")}, budget)
    value = {"要求": {"R1": "21", "R2": "41", "R3": "不适用：无关"}}
    assert plan.assigned(value, "21", REQS) == ["R1 储能舱防火间距不小于 12 米"]
    assert plan.assigned(value, "11", REQS) == []


def test_requirements_switch_is_validated_per_run(tmp_path):
    import json

    import pytest
    from tests.integration.test_stages_replay import SCENARIO
    from tests.support.runs import Sink, make_deps

    from presales.domain.run_id import new_run_id
    from presales.pipeline import materials, stages

    deps = make_deps(tmp_path, Sink())
    base = json.loads(SCENARIO.read_text())

    def create(scenario, seed):
        run_id = new_run_id(stages._now(), seed * 10)
        return stages.create_run(deps, stages.NewRun(scenario, run_id), {})

    assert create({**base, "requirements": False}, b"r")["requirements"] is False
    assert create(base, b"s")["requirements"] is True, "默认开"
    with pytest.raises(materials.InvalidPayloadError):
        create({**base, "requirements": "是"}, b"t")
