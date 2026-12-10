"""修改单的校验、结构对照、必做项和改稿批次（纯逻辑）。"""

import json
from typing import Any

from presales.pipeline import revision
from presales.scenario import edits
from presales.scenario import outline as outlines

_REPLY = {
    "档位": "中版",
    "理由": "测试",
    "章": [
        {"标题": "现状", "节": [{"标题": "资源现状", "块型": "现状", "范围": "现状"}]},
        {"标题": "方案", "节": [{"标题": "总体架构", "块型": "架构", "范围": "分层"},
                               {"标题": "接口协同", "块型": "部署", "范围": "接口"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"标题": "投资建议", "块型": "建议", "范围": "建议"}]},
    ],
    "测算项": [{"项": "load_shift", "判断": "启用", "理由": "测试"}],
}  # fmt: skip


def _outline():
    value, errors = outlines.from_reply(_REPLY, "中版")
    assert value is not None, errors
    return value


def test_plain_edit_lists_sections_and_rejects_unknown_ones():
    plan, errors = edits.parse(
        {
            "改动": [
                {"节": "22", "动作": "定点修订", "要求": "改名称", "依赖": ["41", "99"]},
                {"节": "41", "动作": "重写本节", "要求": "重写建议"},
            ]
        },  # fmt: skip
        _outline(),
    )
    assert errors == [] and plan is not None
    assert [(i["节"], i["动作"], i["依赖"]) for i in plan["改动"]] == [
        ("22", "定点修订", ["41"]),
        ("41", "重写本节", []),
    ], "依赖只留要改的节"
    assert plan["结构"] is None and plan["删除"] == [] and not plan["建议重跑"]
    _, errors = edits.parse({"改动": [{"节": "77", "动作": "定点修订", "要求": "x"}]}, _outline())
    assert any("77" in e for e in errors)
    _, errors = edits.parse({"改动": [{"节": "21", "动作": "大改", "要求": "x"}]}, _outline())
    assert any("动作" in e for e in errors)


def test_calc_change_makes_finance_sections_required():
    plan, _ = edits.parse({"测算": "投资改为 100 万元", "改动": []}, _outline())
    assert plan is not None
    assert [(i["节"], i.get("必做")) for i in plan["改动"]] == [("31", True), ("32", True)]
    kept = edits.selected(plan, ["31", "32"])
    assert [i["节"] for i in kept] == ["31", "32"], "必做项取消不掉"


def test_structure_maps_old_sections_to_new_numbers():
    reply = {"结构": {"章": [
        {"测算章": True},
        {"标题": "方案", "节": [{"原": "22", "标题": "接口与协同"},
                               {"标题": "安全防护", "块型": "部署", "范围": "等保"}]},
        {"标题": "现状", "节": [{"原": "11"}]},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}, "改动": [{"节": "41", "动作": "定点修订", "要求": "补安全", "依赖": ["22"]}]}  # fmt: skip
    plan, errors = edits.parse(reply, _outline())
    assert errors == [] and plan is not None
    assert plan["对照"] == {"11": "31", "12": "32", "21": "22", "22": None, "31": "11", "41": "41"}
    assert plan["删除"] == ["21"]
    assert [(i["节"], i["动作"]) for i in plan["改动"]] == [("22", "新写"), ("41", "定点修订")]
    new = outlines.from_json(plan["结构"])
    assert new.sections()["21"][0] == "接口与协同" and outlines.finance_number(new.chapters) == "1"


def test_structure_errors_go_back_to_the_ai():
    def errors(chapters):
        return edits.parse({"结构": {"章": chapters}}, _outline())[1]

    keep = [{"标题": "现状", "节": [{"原": "11"}]}, {"标题": "建议", "节": [{"原": "41"}]}]
    assert any("测算章" in e for e in errors(keep)), "测算章不能丢"
    twice = [*keep, {"测算章": True}, {"标题": "方案", "节": [{"原": "11"}]}]
    assert any("用了两次" in e for e in errors(twice))
    finance = [*keep, {"标题": "方案", "节": [{"原": "31"}]}, {"测算章": True}]
    assert any("测算章" in e for e in errors(finance))


def test_edit_waves_follow_dependencies_and_keep_one_section_per_chapter():
    keys = ["11", "21", "22", "23", "31", "41"]
    items = [
        {"节": "41", "依赖": ["23"]},
        {"节": "21", "依赖": []},
        {"节": "22", "依赖": []},
        {"节": "23", "依赖": []},
    ]
    waves = edits.edit_waves(keys, items)
    assert waves[0] == ["11", "31"], "不改的节先复用"
    order = {k: n for n, ks in waves.items() for k in ks}
    assert order["21"] < order["22"] < order["23"] < order["41"]
    cyclic = edits.edit_waves(
        ["11", "21"], [{"节": "11", "依赖": ["21"]}, {"节": "21", "依赖": ["11"]}]
    )
    assert sorted(k for n, ks in cyclic.items() for k in ks) == ["11", "21"], "依赖成环也能排完"


def _parent(tmp_path):
    """上一版的工作目录（正文齐全）和这一轮复制出来的副本。"""
    parent = tmp_path / "parent/workspace"
    (parent / "logs").mkdir(parents=True)
    (parent / "project/草稿").mkdir(parents=True)
    outlines.save(parent, _outline())
    for key in ("11", "21", "22", "31", "32", "41"):
        (parent / f"logs/section-{key}.json").write_text(
            json.dumps({"body": f"## 标题{key}\n\n正文{key}"}, ensure_ascii=False)
        )
    (parent / "project/草稿/02_方案.md").write_text("## 旧章稿")
    work = tmp_path / "child/workspace"
    revision.copy_parent(parent.parent, work.parent)
    return parent, work


def test_apply_reads_the_parent_and_is_safe_to_redo(tmp_path):
    parent, work = _parent(tmp_path)
    reply = {"结构": {"章": [
        {"标题": "现状", "节": [{"原": "11"}]},
        {"标题": "方案", "节": [{"原": "22", "标题": "接口与协同"}, {"原": "21"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}, "改动": [{"节": "41", "动作": "定点修订", "要求": "改", "依赖": []}]}  # fmt: skip
    plan, _ = edits.parse(reply, _outline())
    assert plan is not None
    items = revision.apply(work, parent, plan, [])
    assert [i["节"] for i in items] == ["41"]

    def body(key):
        return json.loads((work / f"logs/section-{key}.json").read_text())["body"]

    assert body("21") == "## 接口与协同\n\n正文22" and body("22") == "## 总体架构\n\n正文21"
    assert (
        json.loads((work / "logs/section-41.base.json").read_text())["body"]
        == "## 投资建议\n\n正文41"
    )
    assert not list((work / "project/草稿").glob("*.md")), "旧章名的章稿清掉，免得发布回扫误判"
    assert revision.apply(work, parent, plan, []) == items, "做完后续跑直接返回"
    (work / revision.APPLIED).unlink()  # 模拟落盘做到一半崩溃：再做一遍结果不变（不会把两节换回去）
    revision.apply(work, parent, plan, [])
    assert body("21") == "## 接口与协同\n\n正文22" and body("22") == "## 总体架构\n\n正文21"
    assert (
        json.loads((parent / "logs/section-22.json").read_text())["body"] == "## 标题22\n\n正文22"
    )


def test_claim_is_serialized_and_first_confirmation_wins(tmp_path):
    import threading

    parent = tmp_path / "parent"
    parent.mkdir()
    never = lambda run: False  # noqa: E731
    results: dict[str, object] = {}

    def go(run, released=never):
        try:
            results[run] = revision.claim(parent, run, [], released)
        except ValueError as error:
            results[run] = str(error)

    def race(runs, released=never):
        results.clear()
        threads = [threading.Thread(target=go, args=(r, released)) for r in runs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return [r for r, v in results.items() if v == []]

    winners = race([f"R{n}" for n in range(8)])
    assert len(winners) == 1, results
    winner = winners[0]
    assert revision.claim(parent, winner, ["22"], never) == [], "重复确认以第一次为准"
    failed = lambda run: run == winner  # noqa: E731
    takers = race([f"T{n}" for n in range(8)], failed)
    assert len(takers) == 1, "占位那轮失败了：并发接手也只有一个成功"
    assert revision.holder(parent) == takers[0]


def test_pure_structure_change_and_title_cleaning():
    reply = {"结构": {"章": [
        {"标题": "现状", "节": [{"原": "11", "标题": "部署/运维"}]},
        {"标题": "方案", "节": [{"原": "21"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}}  # fmt: skip
    plan, errors = edits.parse(reply, _outline())
    assert errors == [] and plan is not None, "只删一节也是改动"
    assert plan["删除"] == ["22"] and plan["改动"] == []
    assert "/" not in outlines.from_json(plan["结构"]).sections()["11"][0]
    same = {"结构": {"章": [
        {"标题": "现状", "节": [{"原": "11"}]},
        {"标题": "方案", "节": [{"原": "21"}, {"原": "22"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}}  # fmt: skip
    _, errors = edits.parse(same, _outline())
    assert errors, "原样交回结构、又没有改动：不算修改单"


def test_calc_without_finance_chapter_goes_back():
    reply = dict(_REPLY, 章=[c for c in _REPLY["章"] if not c.get("测算章")], 测算项=[])
    outline, errors = outlines.from_reply(reply, "中版")
    assert outline is not None, errors
    _, errors = edits.parse({"测算": "投资改为 100 万"}, outline)
    assert any("没有测算章" in e for e in errors)


def test_dependencies_stay_consistent():
    rows = [
        {"节": "11", "动作": "重写本节", "要求": "a", "依赖": ["21"]},
        {"节": "21", "动作": "重写本节", "要求": "b", "依赖": ["11"]},
    ]
    _, errors = edits.parse({"改动": rows}, _outline())
    assert any("成环" in e for e in errors), "成环先退回 AI，不静默拆环"
    plan, errors = edits.parse({"改动": rows}, _outline(), last_try=True)
    assert plan is not None, errors  # 最后一次还成环：程序拆开，不让整轮改稿失败
    deps = {i["节"]: i["依赖"] for i in plan["改动"]}
    assert deps == {"11": [], "21": ["11"]}, "靠前的节先改，靠后的节仍等它"

    rows = [
        {"节": "21", "动作": "重写本节", "要求": "改架构"},
        {"节": "22", "动作": "定点修订", "要求": "跟着架构改", "依赖": ["21"]},
        {"节": "41", "动作": "定点修订", "要求": "引用新接口", "依赖": ["22"]},
        {"节": "31", "动作": "定点修订", "要求": "补一句架构说明", "依赖": ["11"]},
        {"节": "11", "动作": "定点修订", "要求": "改现状"},
    ]
    plan, errors = edits.parse({"测算": "投资改为 100 万元", "改动": rows}, _outline())
    assert errors == [] and plan is not None
    by = {i["节"]: i for i in plan["改动"]}
    assert (
        by["31"]["必做"] and "补一句架构说明" in by["31"]["要求"] and by["31"]["依赖"] == ["11"]
    ), "必做测算节保留 AI 原要求和依赖"
    assert by["11"].get("必做"), "必做项要等的节也必做"
    kept = [i["节"] for i in edits.selected(plan, ["21", "11"])]
    assert kept == ["11", "31", "32"], "取消 21：依赖它的 22、41 也跟着取消；11 必做取消不掉"


def test_calc_notes_carry_over_and_all_count_as_sources():
    from presales.agents import calc_planner

    v2 = {"edit": {"calc_notes": ["投资改为 100 万元"]}}
    v3 = {"edit": {"calc_notes": calc_planner.calc_notes(v2)}}
    assert calc_planner.calc_notes(v3) == ["投资改为 100 万元"], (
        "只调结构的一版也继承上一版的测算意见"
    )
    v4 = {"edit": {"calc_notes": [*calc_planner.calc_notes(v3), "折现率改为 6%"]}}
    source = calc_planner.with_notes("客户资料", v4)
    assert source.index("100 万元") < source.index("折现率改为 6%"), "从早到晚，后面的覆盖前面"


def test_edit_run_reuses_saved_sections_without_rechecking(tmp_path, monkeypatch):
    """改稿轮：已存的节原样复用，不按新口径重查（重查会把没勾选的节重写掉）。"""
    from types import SimpleNamespace

    from presales.agents import writer

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs/section-21.json").write_text(json.dumps({"body": "## 旧标题\n\n短"}))
    monkeypatch.setattr(writer, "check_section", lambda *a: ["太短"])
    spec = SimpleNamespace(key="21")
    plain = SimpleNamespace(
        work=tmp_path, logs=tmp_path / "logs", job={}, config=SimpleNamespace(writing=None)
    )
    assert writer._cached_body(plain, spec) == (None, ["太短"])  # type: ignore[arg-type]
    edit = SimpleNamespace(**{**vars(plain), "job": {"edit": {"feedback": "x"}}})
    assert writer._cached_body(edit, spec) == ("## 旧标题\n\n短", [])  # type: ignore[arg-type]


def test_finance_rewrite_carries_values_and_the_users_calc_note():
    """改了投资：测算摘要写明取值（旧引文里的 115 万不作数），测算章重写要求带上用户原话。"""
    from presales.scenario import calc_model

    plan, _ = edits.parse({"测算": "系统建设投资改为 100 万元"}, _outline())
    assert plan is not None and "系统建设投资改为 100 万元" in plan["改动"][0]["要求"]
    record = {
        "计入": [], "未计入": [], "待补": [], "完整": True,
        "参数": [{"标签": "系统建设投资", "取值": 1000000.0, "单位": "元",
                  "出处": "“系统总投资 115 万元、固定年运营费 9.6 万元”"}],
    }  # fmt: skip
    text = calc_model.summary(record)
    assert "系统建设投资 = 1000000 元" in text and "其他数字不作数" in text


def test_structure_change_keeps_the_previous_division_of_work():
    """调结构不重新规划：保留的节沿用原分工，删掉的节的要点去掉、要求记为不适用，新节按修改单写。"""
    board = {"plan": {
        "要点": [{"id": "K1", "内容": "现状要点", "主述": "11", "指回": ["22"]},
                 {"id": "K2", "内容": "接口要点", "主述": "22", "指回": ["11"]},
                 {"id": "K3", "内容": "架构要点", "主述": "21", "指回": []}],
        "各节": {
            k: {"须展开": ["甲甲甲甲", "乙乙乙乙"], "不写": []} for k in ("11", "21", "22", "41")
        },
        "单元": {k: [{"标题": f"单元{k}", "覆盖": "x"}] for k in ("11", "21", "22", "41")},
        "要求": {"R1": "21", "R2": "22", "R3": "不适用：与本项目无关"},
    }, "cards": {"11": {}}, "target": 100, "sizes": {}}  # fmt: skip
    reply = {"结构": {"章": [
        {"标题": "现状", "节": [{"原": "11"}]},
        {"标题": "方案", "节": [{"原": "22", "标题": "接口与协同"},
                               {"标题": "安全防护", "块型": "部署", "范围": "等保与访问控制"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}}  # fmt: skip
    plan, errors = edits.parse(reply, _outline())
    assert plan is not None, errors
    new = revision.remap_board(board, plan)["plan"]
    assert [(p["id"], p["主述"], p["指回"]) for p in new["要点"]] == [
        ("K1", "11", ["21"]),
        ("K2", "21", ["11"]),
    ], "删掉的 21 主述的要点去掉；节号跟着挪"
    assert new["要求"]["R2"] == "21" and new["要求"]["R1"].startswith("不适用：用户改稿时删去")
    assert new["要求"]["R3"] == "不适用：与本项目无关"
    assert set(new["各节"]) == set(outlines.from_json(plan["结构"]).sections())
    assert len(new["各节"]["22"]["须展开"]) == 2 and new["单元"]["22"]


def test_tier_words_and_calc_feedback_check():
    from presales.agents import calc_planner, outliner

    assert not outliner._mentions_tier("只改归档流程那一段")
    assert outliner._mentions_tier("换成详版") and outliner._mentions_tier("篇幅短一点")
    record = {"参数": [{"标签": "系统建设投资", "出处": "原文：“投资改成 100 万元”"},
                       {"标签": "电价", "出处": "资料：“峰谷价差 0.7 元”"}]}  # fmt: skip
    assert calc_planner.cited(record, "第五章里投资改成 100 万元，其余不变") == ["系统建设投资"]
    assert calc_planner.cited(record, "折现率改成 6%") == []


def test_planner_reuses_the_remapped_division(tmp_path):
    """调结构后挪好的分工，规划阶段原样沿用（不重新规划、不按篇幅目标退回）。"""
    from presales.agents import planner

    (tmp_path / "logs").mkdir()
    plan = {"要点": [], "各节": {"11": {}, "21": {}}, "单元": {}, "要求": {}}
    board = {"plan": plan, "remapped": True, "target": 1}
    (tmp_path / "logs/state-board.json").write_text(json.dumps(board))
    budget: Any = type("B", (), {"target": 999})()
    assert planner._reuse_saved(tmp_path, "", ["11", "21"], budget) == plan
    assert planner._reuse_saved(tmp_path, "", ["11", "22"], budget) is None, "节号对不上就重新规划"


def test_calc_note_clauses_quote_only_the_number_part():
    """一条意见同时改测算和改别的节：出处能只摘含数字的那一句。"""
    from presales.agents import calc_planner

    job = {"edit": {"calc_notes": ["投资按 80 万元计入测算；4.2 节补充阈值设定方法。"]}}
    source = calc_planner.with_notes("客户资料", job)
    assert "\n投资按 80 万元计入测算；\n4.2 节补充阈值设定方法。" in source
