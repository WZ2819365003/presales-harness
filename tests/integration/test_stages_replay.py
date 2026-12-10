"""真实流水线按阶段跑：回放写作 → 检查点 → 发布 Word → 诊断 → 账本。不调用模型或生图接口。"""

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import pytest
from tests.support.runs import make_deps

from presales.domain.run_id import new_run_id
from presales.pipeline import stages
from presales.settings import PROJECT_ROOT
from presales.storage import stage_store
from presales.storage.files import write_json
from presales.storage.ledger_db import ModelCall, Run

pytestmark = pytest.mark.replay
CASSETTE = PROJECT_ROOT / "tests/cassettes/biopharma-20k.jsonl"
SCENARIO = PROJECT_ROOT / "config/scenarios/biopharma.json"
RUN_ID = new_run_id(datetime.now().astimezone(), b"\x02" * 10)


def test_replayed_run_publishes_word_through_stages(tmp_path):
    deps = make_deps(tmp_path)
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000}
    new = stages.NewRun(scenario, RUN_ID, stages.ReplaySource(CASSETTE))
    stages.create_run(deps, new, {"git_commit": "test"})
    run_dir = deps.settings.projects_dir / RUN_ID

    assert stages.run_next_stage(deps, RUN_ID, run_dir) == "publish"
    assert (run_dir / "workspace/logs/checkpoint-write.json").is_file()
    assert stages.run_next_stage(deps, RUN_ID, run_dir) == "diagnose"
    assert stages.run_next_stage(deps, RUN_ID, run_dir) is None

    job = stages.RunFiles(run_dir).load()
    assert job["status"] == "delivered", job.get("error")
    word = run_dir / "交付" / job["filename"]
    with ZipFile(word) as archive:
        assert archive.read("word/document.xml")
    assert (run_dir / "诊断/诊断.json").is_file()
    with deps.db() as session:
        assert session.get(Run, RUN_ID).status == "delivered"
        calls = session.query(ModelCall).filter_by(run_id=RUN_ID).all()
        assert calls and all(c.replayed for c in calls), "回放调用全部来自录制"
        states = stage_store.stage_states(session, RUN_ID)
        assert all(s.status == "done" for s in states.values())


def _replayed_run(tmp_path, name):
    deps = make_deps(tmp_path / name)
    run_id = new_run_id(datetime.now().astimezone(), name.encode().ljust(10, b"_")[:10])
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000}
    stages.create_run(deps, stages.NewRun(scenario, run_id, stages.ReplaySource(CASSETTE)), {})
    return deps, run_id, deps.settings.projects_dir / run_id


def test_crash_in_second_wave_resumes_from_wave_checkpoint(tmp_path, monkeypatch):
    from presales.agents import writer

    deps, run_id, run_dir = _replayed_run(tmp_path, "whole")
    stages.run_next_stage(deps, run_id, run_dir)
    whole = json.loads((run_dir / "workspace/logs/checkpoint-write.json").read_text())

    deps, run_id, run_dir = _replayed_run(tmp_path, "crashed")
    real = writer.write_section
    written = []
    crashed = []

    def crash_once(ctx, spec, *args, **kwargs):
        if spec.key.endswith("2") and not crashed:
            crashed.append(spec.key)
            raise RuntimeError("模拟：第二批写到一半 Worker 死了")
        written.append(spec.key)
        return real(ctx, spec, *args, **kwargs)

    monkeypatch.setattr(writer, "write_section", crash_once)
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    assert (run_dir / "workspace/logs/checkpoint-waves.json").is_file()
    first_try = list(written)

    stages.requeue_failed(deps, run_id, run_dir)
    written.clear()
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"

    assert all(k.endswith("1") for k in first_try[:4]), "第一次先写完第一批"
    assert written and all(k.endswith("2") for k in written), "续跑只写第二批"
    resumed = json.loads((run_dir / "workspace/logs/checkpoint-write.json").read_text())
    assert resumed["sections"] == whole["sections"], "续写结果与一口气写完逐字相同"


def test_images_failure_after_writing_reuses_final_drafts(tmp_path, monkeypatch):
    from presales.agents import writer
    from presales.figures import placement

    deps, run_id, run_dir = _replayed_run(tmp_path, "image-fail")

    def unavailable(*args, **kwargs):
        raise placement.FigurePlacementError("模拟插图失败")

    with monkeypatch.context() as patch:
        patch.setattr(placement, "render_marked", unavailable)
        with pytest.raises(stages.StageFailedError, match="模拟插图失败"):
            stages.run_next_stage(deps, run_id, run_dir)
    saved = json.loads((run_dir / "workspace/logs/checkpoint-waves.json").read_text())
    assert saved["complete"] and len(saved["bodies"]) == 8
    monkeypatch.setattr(writer, "write_section", lambda *a, **kw: pytest.fail("正文不应重写"))
    stages.requeue_failed(deps, run_id, run_dir)
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"


def test_replayed_run_emits_valid_ag_ui_events(tmp_path):
    """运行看板靠结构化事件还原状态：每条都要符合 AG-UI 官方模型，并且覆盖整条流水线。"""
    import os

    from ag_ui.core import Event
    from pydantic import TypeAdapter

    from presales.storage.ledger_db import Event as EventRow

    deps, run_id, run_dir = _replayed_run(tmp_path, "agui")
    while stages.run_next_stage(deps, run_id, run_dir):
        pass
    events = stages.RunFiles(run_dir).load()["events"]
    structured = [e["ag"] for e in events if "ag" in e]

    adapter = TypeAdapter(Event)
    for ag in structured:
        adapter.validate_python(ag)  # 字段名、类型都要过官方校验

    kinds = [a["type"] for a in structured]
    steps = lambda kind: [a["stepName"] for a in structured if a["type"] == kind]  # noqa: E731
    customs = lambda name: [a["value"] for a in structured if a.get("name") == name]  # noqa: E731
    assert kinds[0] == "RUN_STARTED" and kinds[-1] == "RUN_FINISHED"
    assert steps("STEP_STARTED")[:2] == ["stage:write", "material"]
    for stage in ("write", "publish", "diagnose"):
        assert f"stage:{stage}" in steps("STEP_FINISHED")
    assert "plan" in steps("STEP_FINISHED")
    sections = {s for s in steps("STEP_FINISHED") if s.startswith("section:")}
    assert len(sections) == 8, sections
    assert {s for s in steps("STEP_STARTED") if s.startswith("section:")} == sections
    ledger = (run_dir / "workspace/logs/context-ledger.jsonl").read_text().splitlines()
    assert len(customs("model.call")) == len(ledger), "每次模型调用都有一条事件"
    assert customs("figure") and customs("delivered")
    assert all(a["timestamp"] > 0 for a in structured)

    with deps.db() as session:
        query = session.query(EventRow).filter(EventRow.run_id == run_id)
        rows = query.filter(EventRow.kind.isnot(None)).all()
        assert len(rows) == len(structured), "结构化事件也进了数据库"

    # 给前端测试用的样本：PRESALES_WRITE_EVENT_FIXTURE=路径 时写出（不带时间，便于比对）
    target = os.environ.get("PRESALES_WRITE_EVENT_FIXTURE")
    if target:
        keep = ("label", "message", "seq", "ag", "time")
        sample = [{k: e[k] for k in keep if k in e} for e in events]
        Path(target).write_text(json.dumps(sample, ensure_ascii=False, indent=1))


def _gated_run(tmp_path, name):
    deps = make_deps(tmp_path / name)
    run_id = new_run_id(datetime.now().astimezone(), name.encode().ljust(10, b"_")[:10])
    scenario = {**json.loads(SCENARIO.read_text()), "length": 20000, "outline_gate": True}
    stages.create_run(deps, stages.NewRun(scenario, run_id, stages.ReplaySource(CASSETTE)), {})
    return deps, run_id, deps.settings.projects_dir / run_id


def test_outline_gate_stops_before_writing_and_resumes_on_confirm(tmp_path, monkeypatch):
    from presales.agents import writer
    from presales.figures import placement

    deps, run_id, run_dir = _gated_run(tmp_path, "gate")
    written, drawn = [], []
    real_write, real_draw = writer.write_section, placement.render_technical

    def write(ctx, spec, *a, **k):
        written.append(spec.key)
        return real_write(ctx, spec, *a, **k)

    def draw(work, slot, *a, **k):
        drawn.append(slot)
        return real_draw(work, slot, *a, **k)

    monkeypatch.setattr(writer, "write_section", write)
    monkeypatch.setattr(placement, "render_technical", draw)

    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    job = stages.RunFiles(run_dir).load()
    assert job["status"] == stages.OUTLINE_REVIEW
    assert written == [] and drawn == [], "确认前不写正文、不配图"
    saved = json.loads((run_dir / "workspace/logs/checkpoint-waves.json").read_text())
    assert saved["waves_done"] == [] and saved["plan"]
    # 停住之后 Worker 再取到这一轮也不动
    assert stages.run_next_stage(deps, run_id, run_dir) is None

    stages.requeue_failed(deps, run_id, run_dir)
    assert stages.RunFiles(run_dir).load()["outline_confirmed"] is True
    with pytest.raises(ValueError):
        stages.requeue_failed(deps, run_id, run_dir)  # 重复确认只认第一次
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    assert written and drawn
    events = [e.get("ag", {}).get("name") for e in stages.RunFiles(run_dir).load()["events"]]
    assert "plan.reused" in events, "确认后沿用存好的大纲，不重新规划"


def test_outline_feedback_replans_once(tmp_path):
    deps, run_id, run_dir = _gated_run(tmp_path, "feedback")
    with pytest.raises(stages.StageFailedError):
        stages.run_next_stage(deps, run_id, run_dir)
    stages.requeue_failed(deps, run_id, run_dir, feedback="第二章多写一点实施步骤")
    work = run_dir / "workspace"
    assert not (work / "logs/checkpoint-waves.json").exists()
    assert (work / "logs/state-board.previous.json").is_file()
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    job = stages.RunFiles(run_dir).load()
    assert job["outline_feedback"] == "第二章多写一点实施步骤"
    assert any("按用户意见修改大纲" in e["message"]
               for e in job["events"]), "规划代理收到了意见"  # fmt: skip


_OVERLAP: list[bool] = []
"""补写桩记下的“同一章同时有两个补写在跑”。"""


def _stub_writing(monkeypatch):
    """录制只有四章的规划和写作：换成桩，只验证章节结构贯穿到 Word。"""
    from presales.agents import planner, writer

    def plan(ctx, sections, budget):
        keys = list(sections)
        value = {
            "要点": [{"id": f"P{k}", "内容": f"要点{k}", "主述": k, "指回": []} for k in keys],
            "单元": {
                k: [{"标题": "第一部分", "覆盖": "甲"}, {"标题": "第二部分", "覆盖": "乙"}]
                for k in budget.sizes
            },
            "各节": {k: {"须展开": ["做法", "指标"], "不写": []} for k in keys},
            "要求": {},
        }
        planner._save_board(ctx.work, value, budget)
        return value

    def write(ctx, spec, done, extra):
        name = spec.heading
        paras = [
            f"{name}以园区现有资源与运行记录为起点，说明需要回答的问题、涉及的设施范围以及与前后章节的衔接关系，"
            "使读者在进入细节之前先掌握判断依据和评价口径，并明确哪些结论需要后续实测数据确认。",
            "在做法层面，按照分区计量、分时调度和闭环考核的顺序展开，先确定可核验的数据来源，"
            "再给出各环节的责任主体和接口要求，保证每一项措施都能落到具体设备和具体岗位上执行。",
            "关键指标方面，采用可复核的计量口径，区分已具备条件和尚待补充证据的部分，"
            "对暂不具备条件的事项列入开口清单，由项目组在尽调阶段逐项确认后再纳入正式评估范围。",
            "边界与约束方面，不计入未经批准的交易收入和容量补偿，设备异常或数据缺失时按保守口径处理，"
            "相关风险在实施计划中设置检查节点，确保方案推进过程中各项假设都能得到及时校验。",
            "综合上述分析，建议先完成计量点位核查与数据接入，再按阶段推进调度策略上线，"
            "每一阶段结束后由业主和实施方共同复核成效，确认达到验收口径后进入下一阶段。",
        ]
        between = (
            "图中各环节按数据采集、计划审批和执行对账的顺序排列，"
            "每一环节都标出了责任主体、输入数据和产出记录，便于业主核对职责边界和交接时点。"
        )
        marks = [
            block
            for i in range(1, spec.figures + 1)
            for block in (f"[FIGURE: {name}示意图{i} | {name}示意{i}]", between)
        ]
        return f"## {name}\n\n" + "\n\n".join(paras[:2] + marks + paras[2:])

    def supplement(ctx, spec, body, add, reason):
        with lock:  # 同一章（同一会话）不能同时有两个补写在跑
            busy[spec.chapter] = busy.get(spec.chapter, 0) + 1
            overlap.append(busy[spec.chapter] > 1)
        time.sleep(0.05)
        with lock:
            busy[spec.chapter] -= 1
        supplemented.append((spec.key, add))
        return body + "\n\n" + "补写段落说明计量边界、责任分工与异常处置的具体做法。" * 3

    supplemented, busy, lock = [], {}, threading.Lock()
    overlap = _OVERLAP
    overlap.clear()
    monkeypatch.setattr(planner, "make_plan", plan)
    monkeypatch.setattr(writer, "write_section", write)
    monkeypatch.setattr(writer, "supplement", supplement)
    return supplemented


_CHAPTERS = [
    {"标题": "资源与用能现状", "节": [{"标题": "资源现状", "块型": "现状", "范围": "现状"}]},
    {"标题": "平台方案", "节": [{"标题": "总体架构", "块型": "架构", "范围": "分层"},
                               {"标题": "能力建设", "块型": "能力", "范围": "聚合"},
                               {"标题": "接口协同", "块型": "部署", "范围": "接口"}]},
    {"标题": "实施计划", "节": [{"标题": "阶段安排", "块型": "实施", "范围": "阶段"}]},
    {"标题": "运营模式", "节": [{"标题": "运营分工", "块型": "能力", "范围": "运营"}]},
    {"标题": "结论与建议", "节": [{"标题": "投资建议", "块型": "建议", "范围": "建议"}]},
]  # fmt: skip


def _run_outline(tmp_path, monkeypatch, name, chapters, calc=(), tier="中版"):  # noqa: PLR0913
    """先存一份 AI 大纲（和取参回答），再跑写作和出 Word。

    Returns:
        (写作检查点, Word 正文 XML, 运行目录)
    """
    from presales.agents import calc_planner
    from presales.scenario import outline as outlines

    _stub_writing(monkeypatch)
    deps, run_id, run_dir = _replayed_run(tmp_path, name)
    reply = {"档位": tier, "理由": "测试", "章": chapters}
    if calc:
        reply["测算项"] = [{"项": i, "判断": "启用", "理由": "测试"} for i in calc[0]]
    value, errors = outlines.from_reply(reply, tier)
    assert value is not None, errors
    outlines.save(run_dir / "workspace", value)
    if calc:
        (run_dir / "workspace/logs").mkdir(parents=True, exist_ok=True)
        write_json(run_dir / "workspace" / calc_planner.SAVED, calc[1])
    assert stages.run_next_stage(deps, run_id, run_dir) == "publish"
    saved = json.loads((run_dir / "workspace/logs/checkpoint-write.json").read_text())
    assert stages.run_next_stage(deps, run_id, run_dir) == "diagnose"
    job = stages.RunFiles(run_dir).load()
    with ZipFile(run_dir / "交付" / job["filename"]) as archive:
        xml = archive.read("word/document.xml").decode()
    return saved, xml, run_dir


_SALES = (
    ("load_shift", "platform_capex_annual", "system_opex"),
    {
        "参数": {
            "shift_kwh": {"取值": 620000, "出处": "本案稳定年可迁移电量为 62 万 kWh"},
            "shift_spread": {"取值": 0.72, "出处": "有效峰谷价差为 0.72 元/kWh"},
            "platform_total_capex": {"取值": 1150000, "出处": "系统总投资 115 万元"},
            "platform_lifetime_years": {"取值": 10, "出处": "测算期及折旧期 10 年"},
            "system_opex": {"取值": 96000, "出处": "固定年运营费 9.6 万元"},
        },
        "新增项": [],
        "收益爬坡": [0.5, 0.85, 1],
        "爬坡依据": "收益兑现率依次为 50%、85%、100%",
    },
)
"""售电公司平台：移峰收益 + 售电平台投资（与通用系统投资互斥）+ 固定运营费，取值都摘自交底。"""


def test_finance_chapter_moved_to_fifth_carries_numbers_figures_and_gates(tmp_path, monkeypatch):
    """必过例子 ③：售电项目测算章换到第 5 章，数字、测算图、敏感性结论、章闸都跟着走。

    详版且成本齐全：十层骨架齐、过测算章形态闸，Word 现金流与锁定结果一致。
    """
    chapters = [*_CHAPTERS[:4], {"测算章": True}, _CHAPTERS[4]]
    saved, xml, run_dir = _run_outline(
        tmp_path, monkeypatch, "moved", chapters, calc=_SALES, tier="详版"
    )
    assert sorted(saved["sections"]) == ["11", "21", "22", "23", "31", "41", "51", "52", "61"]
    config = saved["project_config"]
    assert [c["标题"] for _, c in sorted(config["章节"].items())][4] == "成本与收益测算"
    assert config["章节"]["05"]["测算章"] is True
    assert config["图位"] == {
        "11": "11",
        "21": "21",
        "22": "31",
        "31": "51",
        "32": "52",
        "41": "61",
    }
    work = run_dir / "workspace"
    sources = json.loads((work / "project/配置/数据来源.json").read_text())
    scopes = {s for e in sources["登记"] if str(e["id"]).startswith("LOCK-") for s in e["作用域"]}
    assert scopes == {"05_成本与收益测算.md"}
    calc = (work / "project/草稿/05_成本与收益测算.md").read_text()
    assert "fig03_1.png" in calc and "fig03_2.png" in calc
    advice = (work / "project/草稿/06_结论与建议.md").read_text()
    assert "fig04_1.png" in advice and "试算净现值区间" in advice
    assert "成本与收益测算" in xml and "结论与建议" in xml
    record = config["测算"]
    assert record["披露"] == "详版" and record["完整"] is True
    assert {r["id"] for r in record["计入"]} == set(_SALES[0])
    for layer in (
        "测算口径与依据",
        "资源盘点",
        "派生量计算",
        "参数与来源",
        "建设投资明细",
        "收益测算",
        "运营成本与年净收益",
        "现金流与投资回收",
        "经济效益结论",
    ):
        assert f"### {layer}" in calc, layer  # fmt: skip
    assert "62 万 kWh" in calc and "净现值为" in calc


def test_middle_tier_without_cost_data_gives_no_net_conclusion(tmp_path, monkeypatch):
    """必过例子 ② 的成本部分：缺固定运营费（必要成本）时测算章不出净收益、净现值、回收期。"""
    rows, answer = _SALES
    blank = {**answer, "参数": {**answer["参数"], "system_opex": {"取值": None, "出处": ""}}}
    chapters = [*_CHAPTERS[:2], {"测算章": True}, *_CHAPTERS[2:]]
    saved, xml, run_dir = _run_outline(tmp_path, monkeypatch, "nocost", chapters, (rows, blank))
    record = saved["project_config"]["测算"]
    assert record["完整"] is False and record["图"] == ["31"]
    calc = (run_dir / "workspace/project/草稿/03_成本与收益测算.md").read_text()
    assert "不给出确定的净收益、净现值和回收期" in calc and "项目整体的净现值" in calc
    assert record["情景"]["方式"] == "投资上限", "收益算得出、运营费缺：给回本上限，不按零计"
    assert "静态投资回收期为" not in calc and "净现值为" not in calc and "逐年现金流" not in calc
    figures = json.loads((run_dir / "workspace/logs/figures.json").read_text())
    assert set(figures) & {"31", "32", "41"} == {"31"}


def test_outline_without_finance_chapter_runs_to_word(tmp_path, monkeypatch):
    """大纲不放测算章：不建测算模型、不画测算图、引擎跳过锁定，照样出 Word。

    必过例子 ① 的结构部分。
    """
    saved, xml, run_dir = _run_outline(tmp_path, monkeypatch, "nocalc", _CHAPTERS)
    config = saved["project_config"]
    assert config["测算章"]["启用"] is False
    assert not any(c["测算章"] for c in config["章节"].values())
    assert set(config["图位"]) == {"11", "21", "22"}
    work = run_dir / "workspace"
    assert not (work / "project/配置/锁定载荷.json").exists()
    figures = json.loads((work / "logs/figures.json").read_text())
    assert not set(figures) & {"31", "32", "41"}
    assert "成本与收益测算" not in xml and "净现值" not in xml and "运营模式" in xml


def test_short_draft_is_supplemented_and_measured_not_downgraded(tmp_path, monkeypatch):
    """下限不足：先列原因、补写最薄的几节一次；暂存 Word 实测后照原档交付，缺口记录在案。"""
    _, _, run_dir = _run_outline(tmp_path, monkeypatch, "short", _CHAPTERS)
    log = json.loads((run_dir / "workspace/logs/minimums.json").read_text())
    assert log["档位"] == "中版" and log["写作后估算"] < log["正文字下限"]
    assert log["原因"] and log["补写"], "先找原因再补写"
    assert not any(_OVERLAP), "同一章的节逐个补写，不并发进同一个会话"
    assert len({k[0] for k in (r["节"] for r in log["补写"])}) > 1
    job = stages.RunFiles(run_dir).load()
    assert job["tier_delivered"] == job["tier_planned"] == "中版", "不降档"
    staged = log["暂存Word"]
    assert staged["档位"] == "中版" and staged["实测"]["chars"] > 0
    assert staged["达标"] is False and any(g["项"] == "正文字" for g in staged["缺口"])
