"""Skill 优化插件：采集 → 分诊 → 候选修改 → 审核 → 应用 → 回滚，用假适配器和写死的模型回答。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skillopt import engine
from skillopt.model import FAILURE, FEEDBACK, GATE, PROGRAM, PROJECT, SKILL, WATCH, Signal
from skillopt.store import Store

RUBRIC = "# 写作规范\n\n- 每节先写结论。\n- 数字带单位。\n"


class Fake:
    name = "fake"

    def __init__(self, root: Path, runs: dict[str, list[Signal]], answers: list[object]) -> None:
        self.path = root / "rubric.md"
        self.path.write_text(RUBRIC)
        self.runs, self.answers, self.prompts = runs, answers, []

    def collect(self, ref: str) -> list[Signal]:
        return self.runs[ref]

    def skills(self) -> dict[str, Path]:
        return {"写作规范": self.path}

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        answer = self.answers.pop(0)
        return "```json\n" + json.dumps(answer(prompt) if callable(answer) else answer) + "\n```"


def _runs() -> dict[str, list[Signal]]:
    gate = "测算口径没说明：「年收益」缺依据"
    return {
        "R1": [
            Signal(GATE, "甲·冷链", "R1", gate, "闸:测算口径没说明", "第5节"),
            Signal(FEEDBACK, "甲·冷链", "R1", "把甲公司的 logo 放到封面"),
            Signal(FAILURE, "甲·冷链", "R1", "release.py exit=1 Traceback", "失败:出件"),
        ],
        "R2": [Signal(GATE, "乙·港口", "R2", gate, "闸:测算口径没说明", "第4节")],
        "R3": [Signal(GATE, "丙·医院", "R3", "图表缺标题", "闸:图表缺标题", "第2节")],
    }


def _classify(prompt: str) -> list[dict[str, str]]:
    rows = [ln for ln in prompt.splitlines() if ln.startswith("- id=")]
    return [{"id": ln.split()[1][3:].split("（")[0],
             "类别": PROJECT if "像个性化要求" in ln else SKILL,
             "根因": "规范没要求写测算口径", "Skill": "写作规范"} for ln in rows]  # fmt: skip


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Store, Fake]:
    answers: list[object] = [
        lambda p: [
            {"id": p.split("id=")[1].split("：")[0], "问题键": "封面加标识", "个性化": True}
        ],
        _classify,
        {
            "原文": "- 数字带单位。",
            "新文": "- 数字带单位，测算数字注明口径和依据。",
            "理由": "根因",
        },
    ]
    return Store(tmp_path / "state"), Fake(tmp_path, _runs(), answers)


def test_full_loop_review_apply_rollback(setup: tuple[Store, Fake]) -> None:
    store, fake = setup
    assert engine.collect(store, fake, ["R1", "R2", "R3"]) == 5
    assert engine.collect(store, fake, ["R1"]) == 0, "同一运行再收不重复"

    engine.triage(store, fake)
    cases = {c["key"]: c for c in store.load()["cases"].values()}
    assert cases["项目:甲·冷链:封面加标识"]["category"] == PROJECT
    assert cases["失败:出件"]["category"] == PROGRAM, "带报错的失败不调模型直接认作程序缺陷"
    assert cases["闸:测算口径没说明"]["category"] == SKILL, "两个项目都出现"
    assert cases["闸:图表缺标题"]["category"] == WATCH, "只一个项目出现：不沉淀为全局规则"
    assert "甲·冷链" not in fake.prompts[1].split("问题：")[1].split("项目")[0]

    (proposal,) = engine.propose(store, fake)
    assert fake.path.read_text() == RUBRIC, "生成候选修改不动文件"
    with pytest.raises(engine.SkillOptError):
        engine.apply(store, fake, proposal.id)  # 未审核不能应用

    engine.review(store, proposal.id[:6], approve=True)
    engine.apply(store, fake, proposal.id)
    assert "注明口径和依据" in fake.path.read_text()
    assert engine.propose(store, fake) == [], "已应用的问题不再重复生成"

    engine.rollback(store, fake, proposal.id)
    assert fake.path.read_text() == RUBRIC
    assert [h["动作"] for h in store.load()["proposals"][proposal.id]["history"]] == [
        "生成", "已批准", "已应用", "已回滚",
    ]  # fmt: skip


def test_apply_refuses_when_skill_changed_since_proposal(setup: tuple[Store, Fake]) -> None:
    store, fake = setup
    engine.collect(store, fake, ["R1", "R2", "R3"])
    engine.triage(store, fake)
    (proposal,) = engine.propose(store, fake)
    engine.review(store, proposal.id, approve=True)
    fake.path.write_text(RUBRIC + "- 别人加的一条。\n")
    with pytest.raises(engine.SkillOptError, match="被改过"):
        engine.apply(store, fake, proposal.id)


def test_rollback_refuses_when_skill_changed_after_apply(setup: tuple[Store, Fake]) -> None:
    store, fake = setup
    engine.collect(store, fake, ["R1", "R2", "R3"])
    engine.triage(store, fake)
    (proposal,) = engine.propose(store, fake)
    engine.review(store, proposal.id, approve=True)
    engine.apply(store, fake, proposal.id)
    fake.path.write_text(fake.path.read_text() + "- 后来又加的。\n")
    with pytest.raises(engine.SkillOptError, match="人工处理"):
        engine.rollback(store, fake, proposal.id)


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("- 不存在的句子。", "x", "找不到"),
        ("", "甲·冷链项目要先写结论。", "项目名"),
        ("", "长" * 700, "超过"),
    ],
)
def test_candidate_checks(old: str, new: str, reason: str) -> None:
    assert reason in engine._check(RUBRIC, old, new, ["甲·冷链", "乙·港口"], 600)


def test_presales_adapter_reads_a_run(tmp_path: Path) -> None:
    from presales.skillopt_adapter import PresalesAdapter, _key

    run = tmp_path / "RUN-1"
    (run / "workspace/logs").mkdir(parents=True)
    (run / "status.json").write_text(json.dumps({
        "id": "RUN-1", "customer": "某厂", "name": "检测", "status": "failed",
        "error": "① 源码闸\n  ❌ 口语（源）　exit=2\n其他",
        "edit": {"feedback": "结论放前面；补一张对比表"},
    }, ensure_ascii=False))  # fmt: skip
    (run / "workspace/logs/section-03-attempt-1.json").write_text(
        json.dumps({"problems": ["正文太短：只有 300 字，目标 800 字"]}, ensure_ascii=False)
    )
    signals = PresalesAdapter(tmp_path).collect("RUN-1")
    assert sorted(s.source for s in signals) == sorted([FEEDBACK, FEEDBACK, GATE, FAILURE])
    assert {s.project for s in signals} == {"某厂·检测"}
    assert next(s for s in signals if s.source == GATE).key == "闸:篇幅不足"
    assert _key("缺少「投资」依据：第 3 节 120 万") == _key("缺少「收益」依据：第 5 节 8 万")
    assert PresalesAdapter(tmp_path).validate("写作提示词", "x = (") != ""


def test_same_feedback_resubmitted_in_a_retry_counts_once() -> None:
    first = Signal(FEEDBACK, "甲", "R1", "投资改为 100 万元")
    assert first.id == Signal(FEEDBACK, "甲", "R2", "投资改为 100 万元").id
    assert first.id != Signal(FEEDBACK, "乙", "R2", "投资改为 100 万元").id
