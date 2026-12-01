"""评分核对事实的标准：附件输入的运行用整理前的客户原文，不用整理后的交底。"""

from presales.agents.scorer import customer_reference

JOB = {"brief": "整理后的交底：冷冻库预降温不得低于温度下限。"}


def test_uses_customer_original_when_the_run_came_from_attachments(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "input/客户原文.md").write_text("冷冻库预降温不得低于 -22℃。")

    line = customer_reference(tmp_path, JOB)

    assert line.startswith("客户原始材料")
    assert "-22℃" in line
    assert "温度下限" not in line


def test_falls_back_to_the_brief_for_scenario_runs(tmp_path):
    assert customer_reference(tmp_path, JOB) == "客户原交底 " + JOB["brief"]
