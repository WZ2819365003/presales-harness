"""规划校验：漏掉小节只提示、要点略超不退回，避免三次重试在凑数上打转。"""

from presales.domain import plan

KEYS = ["11", "12", "21", "22", "31", "32", "41", "42"]


def _point(i: int, owner: str) -> dict:
    return {"id": f"K{i}", "内容": f"要点 K{i} 的内容描述", "主述": owner, "指回": []}


def _plan(owners: list[str]) -> dict:
    expand = {"须展开": ["对象和判据写清楚", "责任方和产物写清楚"]}
    return {
        "要点": [_point(i, o) for i, o in enumerate(owners)],
        "各节": {k: dict(expand) for k in KEYS},
    }


def test_section_without_own_point_is_not_an_error():
    # 真实失败的形状：16 个要点用满，测算小节 32 一个都没有。
    owners = ["11"] * 5 + ["12", "21", "21", "22", "22", "31", "31", "41", "42", "42", "12"]
    value = _plan(owners)

    assert plan.validate(value, "", KEYS) == []
    assert plan.orphans(value, KEYS) == ["32"]


def test_slightly_over_sixteen_points_passes_but_far_over_does_not():
    assert plan.validate(_plan((KEYS * 3)[:18]), "", KEYS) == []
    errors = plan.validate(_plan((KEYS * 3)[:21]), "", KEYS)
    assert any("这一版有 21 个" in e for e in errors)


def test_division_for_section_without_own_point_points_to_expand_items():
    value = _plan(["11"] * 8)
    text = plan.division(value, "32", dict.fromkeys(KEYS, "标题"))
    assert text.startswith("本节没有单独主述的要点")
    assert "对象和判据写清楚" in text


def test_planner_plans_from_customer_original_when_present(tmp_path):
    from types import SimpleNamespace

    import pytest

    from presales.agents import planner
    from presales.config import load_config

    (tmp_path / "logs").mkdir()
    prompts = []

    class Sessions:
        def ask(self, chapter, label, slots, *, agent):
            prompts.append("\n".join(slots.values()))
            return "不是 JSON", {}

    ctx = SimpleNamespace(
        job={"brief": "整理后：预降温不得低于温度下限。"},
        customer_text="原文：冷冻库预降温不得低于 -22℃。",
        work=tmp_path,
        sessions=Sessions(),
        event=lambda *args, **kwargs: None,
    )
    sections = {k: (f"标题{k}", "0001", 2, "分工范围") for k in KEYS}
    budget = plan.UnitBudget(20000, dict.fromkeys(KEYS, 1500), load_config().length)
    with pytest.raises(planner.PlanningFailedError):
        planner.make_plan(ctx, sections, budget)  # type: ignore[arg-type]
    assert "-22℃" in prompts[0] and "温度下限" not in prompts[0]


def test_doubled_field_name_is_repaired_before_parsing():
    # 真实运行里出现过两次的损坏形状
    one = '{"要点":[{"id":"K11","content":"内容":"数据本地存放","主述":"22"}]}'
    two = '{"要点":[{"id":"K14","content":"":"内容":"采购须三方比价","主述":"41"}]}'
    assert plan.load_json(one)["要点"][0] == {"id": "K11", "内容": "数据本地存放", "主述": "22"}
    assert plan.load_json(two)["要点"][0]["内容"] == "采购须三方比价"
    normal = '{"要点":[{"id":"K1","content":"正常的英文字段名","主述":"11"}]}'
    assert plan.load_json(normal)["要点"][0]["content"] == "正常的英文字段名", "正常写法不动"
