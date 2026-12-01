"""钉住篇幅档位、图下限、经验库、评分解析与上限、重复率。"""

import json

import pytest

from materials import diagnose, length, lessons, score

NARRATIVE = {"11": 4, "12": 4, "21": 4, "22": 5, "41": 4, "42": 6}


def test_tiers_and_figure_floors_come_from_archive_ruler():
    tiers = {t["档"]: (t["目标"], t["图下限"]) for t in length.tiers()}
    assert tiers == {
        "简版": (7300, 6),
        "规划": (14000, 9),
        "标准": (20000, 13),
        "决策": (26600, 17),
        "满额": (30000, 19),
    }


def test_figure_plan_adds_up_to_floor():
    need = length.figure_plan(20000, NARRATIVE, {"11", "21", "22"})
    assert sum(need.values()) == length.figure_floor(20000) - length.FIXED_FIGURES


def test_suggest_brings_allocation_within_tolerance():
    sizes = dict.fromkeys(NARRATIVE, 600)
    small = dict.fromkeys(NARRATIVE, 2)
    assert length.check_allocation(20000, small, sizes)
    assert length.check_allocation(20000, length.suggest(20000, small, sizes), sizes) == []


@pytest.mark.parametrize("bad", [100, 50000, "abc"])
def test_validate_target_rejects_out_of_range(bad):
    with pytest.raises(ValueError, match="篇幅"):
        length.validate_target(bad)


def test_unit_size_reads_sample_volumes(tmp_path):
    card = tmp_path / "project/中间件/retrieval_log/11.md"
    card.parent.mkdir(parents=True)
    card.write_text("- **体量**：656字 / 6段\n- **体量**：594字 / 6段\n- **体量**：545字 / 4段\n")
    assert length.unit_size(tmp_path, "11") == 594


@pytest.fixture
def lesson_store(tmp_path, monkeypatch):
    monkeypatch.setattr(lessons, "STORE", tmp_path / "lessons.json")
    return tmp_path


def _attempt(work, key, n, problems):
    logs = work / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / f"section-{key}-attempt-{n}.json").write_text(json.dumps({"problems": problems}))
    (logs / f"section-{key}-attempt-{n}.md").write_text("正文")


BLOCKING = "  ❌ 第3行 「一步到位」（口语对仗与俗语）\n      ↳ 改为：单次建成"
WARNING = "  ⚠️ 第5行 「何以」（设问与反问句式）\n      ↳ 改为：改为陈述"


def test_lessons_learn_only_from_blocking_hits(lesson_store):
    work = lesson_store / "run1"
    _attempt(work, "22", 1, [BLOCKING, WARNING])
    lessons.learn_from_run(work, "run1")
    assert set(lessons.load()["经验"]) == {"词:一步到位"}


def test_lessons_decay_after_quiet_runs_and_restore_on_hit(lesson_store):
    hit = lesson_store / "hit"
    _attempt(hit, "22", 1, [BLOCKING])
    lessons.learn_from_run(hit, "hit")
    for i in range(lessons.DECAY_RUNS):
        quiet = lesson_store / f"quiet{i}"
        _attempt(quiet, "22", 1, [])
        lessons.learn_from_run(quiet, f"quiet{i}")
    assert lessons.load()["经验"]["词:一步到位"]["状态"] == "降级"
    lessons.learn_from_run(hit, "hit-again")
    assert lessons.load()["经验"]["词:一步到位"]["状态"] == "生效"


def test_score_issues_become_pending_lessons_only_for_important_content(lesson_store):
    answer = {
        "issues": [
            {
                "severity": "important",
                "scope": "content",
                "problem": "缺少整体中止条件",
                "fix": "补",
            },
            {"severity": "minor", "scope": "content", "problem": "措辞", "fix": "改"},
            {"severity": "important", "scope": "figure", "problem": "图少", "fix": "加"},
        ]
    }
    assert lessons.propose_from_score(answer, "run1") == 1
    statuses = {row["状态"] for row in lessons.load()["经验"].values()}
    assert statuses == {"待确认"}


def test_loads_lenient_repairs_trailing_comma_and_inner_quotes():
    text = '{"a": "他说"好"的", "b": [1, 2,],}'
    assert score.loads_lenient(text) == {"a": '他说"好"的', "b": [1, 2]}


def test_scale_caps_follow_rubric():
    assert score.scale_caps({"篇幅目标": 0.3, "图": 0.3}) == {
        "decision": 14,
        "delivery": 10,
        "writing": 2,
        "visuals": 9,
    }
    assert score.scale_caps({"篇幅目标": 0.96, "图": 0.52}) == {"visuals": 12}


def test_repetition_measures_shared_spans(tmp_path):
    shared = "通信中断点位冲突温度告警或生产窗口变化时暂停计划"
    for key, extra in (("11", "甲站冷库只读采集"), ("12", "乙站离线仿真对账")):
        body = f"## 小节\n\n{shared}。{extra * 5}"
        (tmp_path / f"section-{key}.json").write_text(json.dumps({"body": body}))
    result = diagnose.repetition(tmp_path)
    assert result is not None
    assert 0 < result["ratio"] < 1
