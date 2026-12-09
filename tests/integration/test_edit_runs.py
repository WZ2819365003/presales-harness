"""人工确认的局部改稿（重构计划第三步）：在录制回放的运行上跑改稿轮，模型调用换成桩。

验收：连改两版，没勾选的节正文不变；涉及数字的意见会重新锁数；两人从同一版同时提交，
只有一人生效；发布失败时旧版仍能下载。
"""

import hashlib
import json
from datetime import datetime
from zipfile import ZipFile

import pytest
from tests.integration.test_stages_replay import _CHAPTERS, _SALES, _replayed_run, _stub_writing

from presales.domain import messages
from presales.domain.run_id import new_run_id
from presales.pipeline import revision, stages
from presales.scenario import edits
from presales.storage.files import write_json

_FINANCE_THIRD = [_CHAPTERS[0], _CHAPTERS[1], {"测算章": True}, _CHAPTERS[2], _CHAPTERS[4]]
"""节号：11；21 22 23；31 32（测算章）；41；51。"""


def _stub_saving_writer(monkeypatch):
    """写作桩照真实写作存 section-XX.json；改稿轮里已存的节原样复用，要改的节写进修改要求。"""
    from presales.agents import writer

    _stub_writing(monkeypatch)
    base = writer.write_section

    def write(ctx, spec, done, extra):
        saved = ctx.logs / f"section-{spec.key}.json"
        if saved.is_file():
            return json.loads(saved.read_text())["body"]
        body = base(ctx, spec, done, extra)
        head = extra.get(messages.HEAD)
        if head:
            ask = head.splitlines()[1][:60].replace("本节", "该部分")
            body += "\n\n按用户意见修改后的段落：" + ask + "。"
        write_json(saved, {"body": body})
        return body

    monkeypatch.setattr(writer, "write_section", write)


def _stub_editor(monkeypatch, reply, seen):
    from presales.agents import editor

    def plan(ctx, outline, cards, feedback, history):
        assert set(ctx.sessions.sessions) <= set(ctx.sessions.sent), "接上的会话要带已发槽位"
        assert ctx.sessions.sessions, "接上上一版的规划会话"
        value, errors = edits.parse(reply, outline)
        assert value is not None, errors
        value["意见"] = feedback
        seen.append({"feedback": feedback, "history": history, "cards": sorted(cards)})
        write_json(ctx.work / edits.SAVED, value)
        return value

    monkeypatch.setattr(editor, "plan", plan)


def _run_all(deps, run_id, run_dir):
    while True:
        try:
            if stages.run_next_stage(deps, run_id, run_dir) is None:
                return stages.RunFiles(run_dir).load()
        except stages.StageFailedError:
            return stages.RunFiles(run_dir).load()


def _delivered(tmp_path, monkeypatch, name):
    """交付一版：AI 大纲（测算章在第 3 章）+ 取参回答，写作走桩。"""
    from presales.agents import calc_planner
    from presales.scenario import outline as outlines

    _stub_saving_writer(monkeypatch)
    deps, run_id, run_dir = _replayed_run(tmp_path, name)
    reply = {"档位": "中版", "理由": "测试", "章": _FINANCE_THIRD,
             "测算项": [{"项": i, "判断": "启用", "理由": "测试"} for i in _SALES[0]]}  # fmt: skip
    value, errors = outlines.from_reply(reply, "中版")
    assert value is not None, errors
    outlines.save(run_dir / "workspace", value)
    write_json(run_dir / "workspace" / calc_planner.SAVED, _SALES[1])
    job = _run_all(deps, run_id, run_dir)
    assert job["status"] == stages.DELIVERED, job.get("error")
    waves = run_dir / "workspace" / revision.WAVES  # 写作桩不开会话：补上真实运行会有的规划会话
    saved = json.loads(waves.read_text())
    saved["sessions"]["plan"], saved["sent"]["plan"] = "ses_plan", []
    write_json(waves, saved)
    return deps, run_id, run_dir


def _edit(deps, parent_id, name, feedback, dropped=()):
    run_id = new_run_id(datetime.now().astimezone(), name.encode().ljust(10, b"_")[:10])
    job = stages.create_edit_run(deps, parent_id, run_id, feedback, {})
    run_dir = deps.settings.projects_dir / run_id
    paused = _run_all(deps, run_id, run_dir)
    assert paused["status"] == stages.EDIT_REVIEW, paused.get("error")
    return job, run_id, run_dir


def _bodies(run_dir):
    logs = run_dir / "workspace/logs"
    return {
        path.stem.split("-")[1]: json.loads(path.read_text())["body"]
        for path in sorted(logs.glob("section-[0-9][0-9].json"))
    }


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _word(run_dir):
    job = stages.RunFiles(run_dir).load()
    with ZipFile(run_dir / "交付" / job["filename"]) as archive:
        return archive.read("word/document.xml").decode()


_NUMBERS = {
    "摘要": "总投资改为 100 万元，建议同步",
    "测算": "系统总投资改为 100 万元",
    "改动": [
        {"节": "51", "动作": "定点修订", "要求": "投资建议按 100 万元总投资表述",
         "理由": "引用了总投资"},
        {"节": "22", "动作": "定点修订", "要求": "能力建设增加聚合规模说明", "理由": "顺带"},
    ],
}  # fmt: skip
_STRUCTURE = {
    "摘要": "删掉能力建设，接口协同改名，新增安全防护",
    "结构": {"章": [
        {"标题": "资源与用能现状", "节": [{"原": "11"}]},
        {"标题": "平台方案", "节": [{"原": "21"}, {"原": "23", "标题": "接口与协同"},
                                   {"标题": "安全防护", "块型": "部署",
                                    "范围": "网络安全分区与等保要求"}]},
        {"测算章": True},
        {"标题": "实施计划", "节": [{"原": "41"}]},
        {"标题": "结论与建议", "节": [{"原": "51"}]},
    ]},
    "改动": [{"节": "51", "动作": "定点修订", "要求": "建议部分增加安全防护要求",
              "理由": "新增了安全防护", "依赖": ["23"]}],
}  # fmt: skip


def test_two_edits_in_a_row_keep_unticked_sections_and_relock_numbers(tmp_path, monkeypatch):
    """第一版改数字（取消勾选 22），第二版调结构；没勾选的节正文哈希不变，旧版都还在。"""
    from presales.agents import calc_planner

    deps, v1, v1_dir = _delivered(tmp_path, monkeypatch, "edits")
    first = _bodies(v1_dir)
    seen: list[dict] = []
    _stub_editor(monkeypatch, _NUMBERS, seen)
    answer = json.loads(json.dumps(_SALES[1]))
    answer["参数"]["platform_total_capex"] = {"取值": 1000000, "出处": "原文：“投资改成 100 万”"}
    monkeypatch.setattr(calc_planner, "plan", lambda ctx, outline, refs=None: answer)
    job, v2, v2_dir = _edit(deps, v1, "numbers", "投资改成 100 万")
    assert job["version"] == 2 and job["parent_run"] == v1
    plan = json.loads((v2_dir / "workspace" / edits.SAVED).read_text())
    assert [(i["节"], i.get("必做", False)) for i in plan["改动"]] == [
        ("22", False),
        ("31", True),
        ("32", True),
        ("51", False),
    ], "测算口径变了：测算章两节必做"
    stages.requeue_failed(deps, v2, v2_dir, dropped=["22", "31"])
    done = _run_all(deps, v2, v2_dir)
    assert done["status"] == stages.DELIVERED, done.get("error")
    second = _bodies(v2_dir)
    changed = {k for k in first if _digest(first[k]) != _digest(second[k])}
    assert changed == {"31", "32", "51"}, "取消勾选的 22 不动；测算章必做项取消不掉"
    assert "100 万元总投资" in second["51"]
    config = json.loads((v2_dir / "workspace/logs/checkpoint-write.json").read_text())
    capex = config["project_config"]["测算"]
    assert "1000000" in json.dumps(capex, ensure_ascii=False).replace(",", ""), "按意见重新锁数"
    notes = [e["message"] for e in json.loads((v2_dir / "status.json").read_text())["events"]]
    assert any("本次测算意见已落到参数" in str(n) for n in notes), "核对改的数落到了参数上"
    assert (v1_dir / "交付" / stages.RunFiles(v1_dir).load()["filename"]).is_file()

    _stub_editor(monkeypatch, _STRUCTURE, seen)
    _, v3, v3_dir = _edit(deps, v2, "structure", "删掉能力建设，加一节安全防护")
    assert seen[-1]["history"] == ["投资改成 100 万"], "上一版的意见作为历史交给改稿规划"
    stages.requeue_failed(deps, v3, v3_dir)
    done = _run_all(deps, v3, v3_dir)
    assert done["status"] == stages.DELIVERED, done.get("error")
    third = _bodies(v3_dir)
    assert sorted(third) == ["11", "21", "22", "23", "31", "32", "41", "51"]
    config = json.loads((v3_dir / "workspace/logs/checkpoint-write.json").read_text())
    capex = json.dumps(config["project_config"]["测算"], ensure_ascii=False).replace(",", "")
    assert "1000000" in capex, "只调结构的一版：上一版按意见锁的数仍有效（意见原话继承为出处）"
    for new, old in {"11": "11", "21": "21", "31": "31", "32": "32", "41": "41"}.items():
        assert _digest(third[new]) == _digest(second[old]), new
    assert third["22"] == second["23"].replace("## 接口协同", "## 接口与协同", 1), "改名只换标题"
    assert third["23"].startswith("## 安全防护") and "安全防护" in third["51"]
    events = json.loads((v3_dir / "status.json").read_text())["events"]
    planned = next(
        e["ag"]["value"]["waves"]
        for e in events
        if (e.get("ag") or {}).get("name") == "work.planned"
    )
    order = {k: int(n) for n, keys in planned.items() for k in keys}
    assert order["23"] < order["51"], "51 依赖新节 23：23 先写"
    xml = _word(v3_dir)
    assert "安全防护" in xml and "接口与协同" in xml and "能力建设" not in xml
    assert (v2_dir / "交付" / stages.RunFiles(v2_dir).load()["filename"]).is_file()


def test_two_submissions_from_one_version_only_one_takes_effect(tmp_path, monkeypatch):
    deps, v1, _ = _delivered(tmp_path, monkeypatch, "race")
    _stub_editor(monkeypatch, {"改动": [_NUMBERS["改动"][0]]}, [])
    _, a, a_dir = _edit(deps, v1, "first", "甲的意见")
    _, b, b_dir = _edit(deps, v1, "second", "乙的意见")
    with pytest.raises(ValueError, match="全部取消"):  # 先核对再占位：被拒的确认不占住上一版
        stages.requeue_failed(deps, a, a_dir, dropped=["51"])
    assert revision.holder(deps.settings.projects_dir / v1) is None
    stages.requeue_failed(deps, a, a_dir)
    with pytest.raises(ValueError, match="已经按另一份修改单"):
        stages.requeue_failed(deps, b, b_dir)
    assert stages.RunFiles(b_dir).load()["status"] == stages.EDIT_REVIEW
    stages.RunFiles(a_dir).update(status=stages.EDIT_REVIEW)  # 同一轮重复确认（双击）：以第一次为准
    stages.requeue_failed(deps, a, a_dir, dropped=["22"])
    assert stages.RunFiles(a_dir).load()["edit"]["dropped"] == []
    assert revision.holder(deps.settings.projects_dir / v1) == a
    with pytest.raises(
        ValueError, match="在改或改完了"
    ):  # 已被确认的版本：提交意见时就拦下，省一次拟单
        stages.create_edit_run(
            deps, v1, new_run_id(datetime.now().astimezone(), b"third_____"), "丙的意见", {}
        )


def test_failed_publish_keeps_previous_version_downloadable(tmp_path, monkeypatch):
    from presales.publish import assemble

    deps, v1, v1_dir = _delivered(tmp_path, monkeypatch, "broken")
    before = (v1_dir / "交付" / stages.RunFiles(v1_dir).load()["filename"]).read_bytes()
    _stub_editor(monkeypatch, {"改动": [_NUMBERS["改动"][0]]}, [])
    _, v2, v2_dir = _edit(deps, v1, "fails", "改一句")
    stages.requeue_failed(deps, v2, v2_dir)

    def broken(*args, **kwargs):
        raise RuntimeError("Word 渲染失败")

    monkeypatch.setattr(assemble, "publish", broken)
    job = _run_all(deps, v2, v2_dir)
    assert job["status"] == stages.FAILED
    parent = stages.RunFiles(v1_dir).load()
    assert parent["status"] == stages.DELIVERED
    assert (v1_dir / "交付" / parent["filename"]).read_bytes() == before
    _, v2b, v2b_dir = _edit(deps, v1, "takeover", "换个意见")  # 占位的那轮失败了：别人可以接手
    stages.requeue_failed(deps, v2b, v2b_dir)
    assert revision.holder(v1_dir) == v2b
    with pytest.raises(ValueError, match="不能再续跑"):  # 失败的那轮不能再续跑覆盖
        stages.requeue_failed(deps, v2, v2_dir)


def test_only_delivered_versions_take_feedback(tmp_path, monkeypatch):
    deps, v1, v1_dir = _delivered(tmp_path, monkeypatch, "notyet")
    stages.RunFiles(v1_dir).update(status=stages.FAILED)
    with pytest.raises(ValueError, match="已交付"):
        stages.create_edit_run(
            deps, v1, new_run_id(datetime.now().astimezone(), b"x" * 10), "改", {}
        )
