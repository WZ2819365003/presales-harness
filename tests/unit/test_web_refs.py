"""大纲后的补充检索：来源要对得上，公开参考不能当客户规模。"""

from __future__ import annotations

import json
from types import SimpleNamespace

from presales.agents import web_refs
from presales.domain import calc_rules
from presales.scenario.outline import Outline

_URL = "https://www.caxa.com/new/2025109610.html"


def _answer(rows, urls=(_URL,), ideas=()):
    body = {"参考": rows, "建议测算项": list(ideas)}
    return {"text": "说明\n" + json.dumps(body, ensure_ascii=False), "urls": list(urls)}


def _row(**extra):
    return {"指标": "关键机床停机损失", "数值": "1000", "单位": "元/小时",
            "适用条件": "国内机加工车间，只计直接产能损失", "来源": "https://caxa.com/",
            "原文": "一台关键机床每小时停机损失1000元", **extra}  # fmt: skip


def test_rows_keep_only_sources_the_search_actually_cited():
    rows, _ = web_refs._rows(_answer([_row(), _row(来源="https://made-up.example/x")]), "收益")
    assert [r["来源"] for r in rows] == [_URL], "编出来的链接对不上实际引用，不采用"


def test_rows_without_a_number_are_dropped():
    rows, _ = web_refs._rows(_answer([_row(数值="视情况而定")]), "收益")
    assert rows == []


def test_reference_line_carries_source_and_condition():
    line = web_refs.text({"参考": [web_refs._rows(_answer([_row()]), "收益")[0][0]]})
    assert line.startswith("P1 关键机床停机损失：1000元/小时（公开参考，来源：caxa.com；")
    assert "适用条件：国内机加工车间" in line


def test_search_saves_and_reuses(tmp_path):
    (tmp_path / "logs").mkdir()
    events = []
    ctx = SimpleNamespace(work=tmp_path, event=lambda *a, **k: events.append(a))
    row = {"项": "维修费用节约", "判断": "缺参数", "理由": "缺维修费", "新增": True, "类": "收益"}
    outline = Outline(tier="中版", reason="", chapters=(), source="ai", calc=(row,))
    asked = []

    def ask(prompt):
        asked.append(prompt)
        if "建设投资" in prompt:
            raise RuntimeError("超时")
        return _answer(
            [_row()], ideas=[{"项": "备件库存优化", "测算方法": "库存×比例", "依据": "x"}]
        )

    saved = web_refs.search(ctx, outline, "华溪精密机械", ["按行业公开资料估算"], ask)
    assert len(asked) == 3 and "维修费用节约" in asked[0]
    assert len(saved["参考"]) == 2 and saved["建议测算项"][0]["项"] == "备件库存优化"
    assert "投资" in saved["检索"] and isinstance(saved["检索"]["投资"], str), "失败只记一笔"
    again = web_refs.search(ctx, outline, "x", [], None)
    assert again == saved and len(asked) == 3, "续跑复用，不重复检索"


_SOURCE = "公司有两个车间，约 60 台数控机床。"
_REF = "P1 单台机床监测改造费用：12000元/台（公开参考，来源：a.com；适用条件：三轴机床）"


def _check(answer, layer="L3"):
    param = {"参数ID": "capex", "标签": "建设投资", "单位": "元", "来源层": layer}
    return calc_rules.check_scale([param], {"capex": answer}, _SOURCE, _REF)


def test_public_reference_cannot_stand_in_for_customer_scale():
    taken, missing = _check({"取值": 12000, "出处": _REF})
    assert not taken and missing, "公开参考的数不能直接当客户规模"


def test_customer_scale_times_public_unit_price_is_marked_public():
    taken, _ = _check({"取值": 720000, "出处": "推导", "原文": [_SOURCE, _REF],
                       "推导": "60 × 12000"})  # fmt: skip
    assert taken["capex"]["出处"].startswith("公开参考：")


def test_derivation_from_public_numbers_only_is_refused():
    taken, _ = _check({"取值": 144000, "出处": "推导", "原文": [_SOURCE, _REF],
                       "推导": "12000 × 12"})  # fmt: skip
    assert not taken, "推导里要用到客户资料里的数"


def test_l2_from_public_reference_is_labelled():
    taken, _ = _check({"取值": 12000, "出处": _REF}, layer="L2")
    assert taken["capex"]["出处"].startswith("公开参考：")


def test_board_web_card_shows_post_plan_search(tmp_path):
    from presales import flow_projection
    from presales.flowtree import core
    from presales.probe.business import BusinessView

    (tmp_path / "input").mkdir()
    (tmp_path / "input/intake.json").write_text(
        json.dumps({"status": "confirmed", "parameter_search": "offline"})
    )
    (tmp_path / "status.json").write_text(json.dumps({"writer": "doubao"}))
    view = BusinessView(tmp_path)
    raw, _ = core.apply(core.empty(), flow_projection.baseline())
    snapshot = {"seq": raw["version"], "event": {"type": "STATE_SNAPSHOT", "snapshot": raw}}
    before = view.render(snapshot)["event"]["snapshot"]["nodes"]["web"]
    assert before["status"] == "skipped"
    assert before["meta"]["outlineSearch"].startswith("待检索")

    (tmp_path / "workspace/logs").mkdir(parents=True)
    (tmp_path / "workspace/logs/web-refs.json").write_text(
        json.dumps({"参考": [{}, {}], "建议测算项": [{}]}, ensure_ascii=False)
    )
    after = view.render(snapshot)["event"]["snapshot"]["nodes"]["web"]
    assert after == {
        **before,
        "meta": {**before["meta"], "outlineSearch": "已检索 · 采用公开参考 2 条 · 建议测算项 1 个"},
    }


def test_one_broken_row_does_not_lose_the_others():
    good = json.dumps(_row(), ensure_ascii=False)
    bad = '{"指标": "坏的", "数值": "5", "原文": "他说"好"的"}'
    answer = {"text": f'{{"参考": [{good}, {bad}, {good}]}}', "urls": [_URL]}
    rows, _ = web_refs._rows(answer, "投资")
    assert len(rows) == 2
