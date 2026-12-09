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


SECTIONS = {
    "11": ("现状与需求", "", 1, "写现状、计量和数据缺口"),
    "21": ("平台与安全", "", 1, "写平台分层、数据库与安全布置"),
    "41": ("投资与风险", "", 1, "写付款条件和风险"),
}
PLAN = {
    "要点": [{"id": "K1", "内容": "储能舱布置与消防", "主述": "21"},
             {"id": "K2", "内容": "分阶段付款", "主述": "41"}],
    "各节": {k: {"须展开": ["对象和判据", "责任方"]} for k in SECTIONS},
}  # fmt: skip


def test_plan_prompt_no_longer_carries_requirements_and_sections_get_their_own():
    budget = plan.UnitBudget(20000, {"11": 900}, __import__("presales.config", fromlist=["x"])
                             .load_config().length)  # fmt: skip
    prompt = plan.plan_prompt("交底", {"11": ("现状", "", 1, "写现状")}, budget, REQS)
    assert "R1" not in prompt and '"要求"' not in prompt, "规划只管分工，要求另一步分配"
    value = {"要求": {"R1": "21", "R2": "41", "R3": "不适用：无关"}}
    assert plan.assigned(value, "21", REQS) == ["储能舱防火间距不小于 12 米"]
    assert plan.assigned(value, "11", REQS) == []


def test_assignment_prompt_shows_the_finished_plan_and_the_requirements():
    prompt = plan.assignment_prompt(PLAN, SECTIONS, REQS)
    assert "21《平台与安全》" in prompt and "主述：储能舱布置与消防" in prompt
    assert "R2（招标技术要求）：平台须支持国产数据库" in prompt
    assert '{"R1":"小节编号"' in prompt


def test_parse_assignment_is_forgiving_about_wrapping():
    assert plan.parse_assignment('```json\n{"R1":"21","R2":41}\n```') == {"R1": "21", "R2": "41"}
    assert plan.parse_assignment('{"要求":{"R1":"21"}}') == {"R1": "21"}
    assert plan.parse_assignment("好的，分配如下") == {}
    assert plan.parse_assignment('{"R1":"21",') == {}


def test_fallback_assigns_by_word_overlap():
    assert plan.fallback_assignment(PLAN, SECTIONS, REQS[0]) == "21", "防火、储能舱 → 平台与安全"
    pay = {"id": "R9", "text": "首付款不超过合同额 30%", "source": "邮件"}
    assert plan.fallback_assignment(PLAN, SECTIONS, pay) == "41"


class _Sessions:
    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def ask(self, chapter, label, slots, *, agent):
        self.prompts.append((label, "\n".join(slots.values())))
        return self.replies.pop(0), {}


def _ctx(replies):
    from types import SimpleNamespace

    events = []
    ctx = SimpleNamespace(sessions=_Sessions(replies), event=lambda *a, **k: events.append(a))
    return ctx, events


def test_assignment_retries_only_what_is_missing_then_falls_back():
    from presales.agents import planner

    ctx, events = _ctx(['{"R1":"21"', '{"R1":"21","R2":"99"}', '{"R2":"也不对"}'])
    given = planner.assign_requirements(ctx, PLAN, SECTIONS, REQS)
    assert given["R1"] == "21", "第二次答对的保留"
    assert given["R2"] == "21", "三次都没分好，按字面相关度补分（数据库 → 平台与安全）"
    assert given["R3"] in SECTIONS
    labels = [label for label, _ in ctx.sessions.prompts]
    assert labels == ["要求分配-1", "要求分配-2", "要求分配-3"]
    assert "- R1（" not in ctx.sessions.prompts[2][1], "第三次只追问还没分好的"
    assert "- R2（" in ctx.sessions.prompts[2][1]
    assert "按字面相关度补分" in events[-1][1]


def test_assignment_succeeds_in_one_call_when_the_answer_is_good():
    from presales.agents import planner

    ctx, events = _ctx(['{"R1":"21","R2":"21","R3":"不适用：现场演练安排，与方案无关"}'])
    given = planner.assign_requirements(ctx, PLAN, SECTIONS, REQS)
    assert given == {"R1": "21", "R2": "21", "R3": "不适用：现场演练安排，与方案无关"}
    assert len(ctx.sessions.prompts) == 1
    assert "不适用 1 条" in events[-1][1]


def test_requirements_switch_is_validated_per_run(tmp_path):
    import json

    import pytest
    from tests.integration.test_stages_replay import SCENARIO
    from tests.support.runs import make_deps

    from presales.domain.run_id import new_run_id
    from presales.pipeline import materials, stages

    deps = make_deps(tmp_path)
    base = json.loads(SCENARIO.read_text())

    def create(scenario, seed):
        run_id = new_run_id(stages._now(), seed * 10)
        return stages.create_run(deps, stages.NewRun(scenario, run_id), {})

    assert create({**base, "requirements": False}, b"r")["requirements"] is False
    assert create(base, b"s")["requirements"] is True, "默认开"
    with pytest.raises(materials.InvalidPayloadError):
        create({**base, "requirements": "是"}, b"t")


def test_readable_swaps_section_keys_for_titles_but_keeps_numbers():
    heads = {"51": "测算依据", "21": "现状"}
    assert plan.readable("测算由51《测算依据》承接", heads) == "测算由“测算依据”承接"
    assert plan.readable("由 21 说明点表", heads) == "由“现状”说明点表"
    assert plan.readable("见 21 节", heads) == "见“现状”"
    assert plan.readable("由 51 个站点分摊 62 万 kWh", heads) == "由 51 个站点分摊 62 万 kWh"


def test_every_tier_asks_for_method_depth_at_its_own_grain():
    budget = plan.UnitBudget(20000, {"11": 900}, __import__("presales.config", fromlist=["x"])
                             .load_config().length)  # fmt: skip
    prompts = {t: plan.plan_prompt("交底", {"11": ("现状", "", 1, "写现状")}, budget, tier=t)
               for t in ("简版", "中版", "详版")}  # fmt: skip
    for tier, text in prompts.items():
        assert "方法层" in text, tier
        assert plan.DEPTH[tier] in text
    assert len({plan.DEPTH[t] for t in prompts}) == 3
