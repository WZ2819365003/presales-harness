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
