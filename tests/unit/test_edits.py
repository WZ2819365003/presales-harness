"""修改单的校验、结构对照、必做项和改稿批次（纯逻辑）。"""

import json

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


def test_apply_moves_bodies_and_claim_lets_one_edit_through(tmp_path):
    work = tmp_path / "workspace"
    (work / "logs").mkdir(parents=True)
    outlines.save(work, _outline())
    for key in ("11", "21", "22", "31", "32", "41"):
        (work / f"logs/section-{key}.json").write_text(
            json.dumps({"body": f"## 标题{key}\n\n正文{key}"}, ensure_ascii=False)
        )
    reply = {"结构": {"章": [
        {"标题": "现状", "节": [{"原": "11"}]},
        {"标题": "方案", "节": [{"原": "22", "标题": "接口与协同"}]},
        {"测算章": True},
        {"标题": "建议", "节": [{"原": "41"}]},
    ]}, "改动": [{"节": "41", "动作": "定点修订", "要求": "改", "依赖": []}]}  # fmt: skip
    plan, _ = edits.parse(reply, _outline())
    assert plan is not None
    items = revision.apply(work, plan, [])
    assert [i["节"] for i in items] == ["41"]
    body = json.loads((work / "logs/section-21.json").read_text())["body"]
    assert body == "## 接口与协同\n\n正文22", "改名只换标题"
    assert not (work / "logs/section-22.json").exists(), "删掉的节不留"
    assert (
        json.loads((work / "logs/section-41.base.json").read_text())["body"]
        == "## 投资建议\n\n正文41"
    )
    assert revision.apply(work, plan, []) == items, "续跑不重复落盘"

    parent = tmp_path / "parent"
    parent.mkdir()
    revision.claim(parent, "A")
    revision.claim(parent, "A")
    try:
        revision.claim(parent, "B")
    except ValueError as error:
        assert "另一份修改单" in str(error)
    else:
        raise AssertionError("同一版只认一份修改单")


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
