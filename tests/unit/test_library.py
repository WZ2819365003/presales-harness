"""资料库（三层上下文）：整理、复用、何时启用、写作只读权限、工具调用后的正文。不调用模型。"""

import json

import pytest

from presales.agents import library
from presales.agents.context import RunContext
from presales.config import load_config
from presales.domain.evidence import Evidence, compile_sections
from presales.intake.models import Block
from presales.runtime import opencode
from presales.runtime.sessions import AgentCallError, Transport, _outcome, _raise_if_failed


class FakePool:
    """假的会话池：按整理的种类回一段 JSON，记下每次调用。"""

    def __init__(self, bad_first=False):
        self.calls = []
        self.bad_first = bad_first

    def ask(self, session, label, slots, *, agent="writer"):
        self.calls.append((session, label, agent))
        if self.bad_first and len(self.calls) == 1:
            return "好的，我来整理。", {}
        if "分段" in label:
            return json.dumps({"概要": f"分段要点 [S001] {label}"}, ensure_ascii=False), {}
        return json.dumps({"摘要": f"摘要 {label}", "概览": f"概览：负荷 380 kW [S002]（{label}）"},
                          ensure_ascii=False), {}  # fmt: skip


def _blocks():
    small = [Block(id=f"S{i:03}", file="调研纪要.docx", locator=f"第{i}段", kind="text",
                   text=f"二号冷库夜间负荷 380 kW，第 {i} 段。") for i in range(1, 4)]  # fmt: skip
    big = [Block(id=f"S{100 + i}", file="三年电费账单.xlsx", locator=f"表{i}", kind="table",
                 text="峰谷电价明细 " * 800) for i in range(5)]  # fmt: skip
    return small + big


def _ctx(tmp_path, pool):
    events = []
    ctx = RunContext(tmp_path, {}, lambda *a, **k: events.append((a, k)), pool, load_config(),
                     tmp_path)  # fmt: skip
    return ctx, events


def test_build_writes_three_layers_bottom_up(tmp_path):
    pool = FakePool()
    ctx, events = _ctx(tmp_path, pool)
    lib = library.build(ctx, _blocks(), {"调研纪要.docx": "客户交底"})
    root = tmp_path / library.FOLDER
    folders = sorted(p.name for p in root.iterdir() if p.is_dir())
    assert folders == ["01-调研纪要", "02-三年电费账单"]
    small, big = root / "01-调研纪要", root / "02-三年电费账单"
    assert (small / "摘要.md").is_file() and (small / "概览.md").is_file()
    assert (small / "原文-01.md").read_text().count("## S00") == 3, "原文按块号分段，一字不改"
    assert len(list(big.glob("原文-*.md"))) > 2, "大文件分成多段"
    kinds = [label.split("-")[1] for _, label, _ in pool.calls]
    assert kinds.count("分段") == len(list(big.glob("原文-*.md"))), "大文件先逐段概括"
    assert kinds[-1] == "总览", "最后汇总整个资料库"
    assert len({session for session, _, _ in pool.calls}) == len(pool.calls), "每次整理一个新会话"
    assert all(agent == "librarian" for _, _, agent in pool.calls)
    assert (root / "概览.md").read_text().startswith("概览")
    brief = lib.writer_brief()
    assert "资料库/01-调研纪要/：摘要" in brief and "read 打开" in brief and "grep" in brief
    assert "概览：负荷 380 kW" in lib.planner_brief()
    assert events[-1][1]["ag"]["metadata"]["calls"] == len(pool.calls)


def test_same_material_reuses_the_library_without_model_calls(tmp_path):
    library.build(_ctx(tmp_path, FakePool())[0], _blocks(), {})
    again = FakePool()
    lib = library.build(_ctx(tmp_path, again)[0], _blocks(), {})
    assert again.calls == [] and lib.reused


def test_bad_json_is_retried_once_then_fails(tmp_path):
    pool = FakePool(bad_first=True)
    library.build(_ctx(tmp_path, pool)[0], _blocks()[:3], {})
    assert pool.calls[0][1].endswith("-1") and pool.calls[1][1].endswith("-2"), "第一次不合格就重试"

    class Broken(FakePool):
        def ask(self, *args, **kwargs):
            return "不是 JSON", {}

    with pytest.raises(library.LibraryError):
        library.build(_ctx(tmp_path / "b", Broken())[0], _blocks()[:3], {})


def test_library_is_used_only_when_material_exceeds_the_limit():
    blocks = _blocks()
    size = library.total_chars(blocks)
    assert library.wanted("auto", blocks, size + 1) is False
    assert library.wanted("auto", blocks, size - 1) is True
    assert library.wanted("library", blocks[:1], 10**9) is True
    assert library.wanted("full", blocks, 1) is False
    assert library.wanted("library", [], 1) is False, "不是附件输入就没有资料库"


def test_writer_gets_read_only_access_to_the_library_folder_only():
    plain = opencode.agent_permissions(opencode.AgentSpec("写", "系统"))
    assert plain == [{"action": "*", "resource": "*", "effect": "deny"}]
    rules = opencode.agent_permissions(opencode.AgentSpec("写", "系统", reads="资料库"))
    assert rules[0]["effect"] == "deny", "先全部禁止，后面的放开覆盖前面的"
    allowed = {(r["action"], r["resource"]) for r in rules if r["effect"] == "allow"}
    assert ("read", "资料库/*") in allowed and ("glob", "资料库/**") in allowed
    assert not any(a in ("edit", "shell", "webfetch", "websearch") for a, _ in allowed)


def test_only_text_after_the_last_tool_call_is_the_answer():
    events = [
        {"type": "text", "part": {"text": "我先看看资料库。"}},
        {"type": "tool_use", "part": {"tool": "read"}},
        {"type": "text", "part": {"text": "再搜一下电价。"}},
        {"type": "tool_use", "part": {"tool": "grep"}},
        {"type": "text", "part": {"text": "## 3.2 储能配置\n正文。"}},
    ]
    outcome = _outcome(events)
    assert outcome.text == "## 3.2 储能配置\n正文。"
    assert outcome.tools == ["read", "grep"]


def test_tool_calls_are_errors_unless_the_agent_may_read():
    result = Transport("", 0, "", replayed=False)
    reading = _outcome([{"type": "tool_use", "part": {"tool": "read"}},
                        {"type": "text", "part": {"text": "正文"}}])  # fmt: skip
    _raise_if_failed("writer", "写-1", result, reading, frozenset({"writer"}))
    with pytest.raises(AgentCallError):
        _raise_if_failed("writer", "写-1", result, reading, frozenset())
    editing = _outcome([{"type": "tool_use", "part": {"tool": "edit"}},
                        {"type": "text", "part": {"text": "正文"}}])  # fmt: skip
    with pytest.raises(AgentCallError, match="edit"):
        _raise_if_failed("writer", "写-1", result, editing, frozenset({"writer"}))


def test_section_brief_uses_the_library_instead_of_the_whole_original():
    evidence = Evidence.model_validate({"facts": []})
    records = compile_sections(evidence, {"11": "现状"}, original="整份原文" * 100,
                               library="资料库导引")  # fmt: skip
    assert records["11"].shared_text.startswith("资料库导引")
    assert "整份原文" not in records["11"].shared_text


def test_overview_written_as_topics_with_point_lists_is_accepted():
    reply = (
        '```json\n{"摘要": "电价交底资料", "概览": {"到户电价": ["峰段 1.14 元/kWh [S002]", '
        '"谷段 0.38 元/kWh [S002]"], "时段": ["峰段 8:00–11:00 [S002]"]}}\n```'
    )
    value = library._parse(reply, {"摘要": "", "概览": ""})
    assert value["摘要"] == "电价交底资料"
    assert "### 到户电价\n- 峰段 1.14 元/kWh [S002]\n- 谷段 0.38 元/kWh [S002]" in value["概览"]
    assert "### 时段" in value["概览"]
    assert library._parse('{"摘要": "", "概览": []}', {"摘要": "", "概览": ""}) is None, (
        "空字段仍算不合格"
    )


def test_writer_slot_gets_the_library_guide_not_the_whole_original(tmp_path, monkeypatch):
    """第一、二轮对照的教训：资料库建好了，写作的交底槽却还是整份客户原文。"""
    from presales.agents import writer
    from presales.domain.section import SectionSpec

    monkeypatch.setattr(writer, "get_contract", lambda engine, kind: ("填写", "块"))
    monkeypatch.setattr(writer, "banned_phrases", lambda work: "")
    ctx, _ = _ctx(tmp_path, FakePool())
    ctx.evidence = Evidence.model_validate({"facts": []})
    ctx.customer_text = "整份客户原文" * 50
    spec = SectionSpec(key="21", heading="平台分层", kind=1, scope="写平台")
    assert writer.section_slots(ctx, spec)["交底"].startswith("客户原文")

    ctx.library = library.build(ctx, _blocks(), {})
    brief = writer.section_slots(ctx, spec)["交底"]
    assert "必须先翻查资料" in brief and "资料库/01-调研纪要/" in brief
    assert "整份客户原文" not in brief


class RequirementsPool(FakePool):
    """目录整理时给出具体要求：电费账单给两条，调研纪要给空列表。"""

    def ask(self, session, label, slots, *, agent="writer"):
        self.calls.append((session, label, agent))
        if "分段" in label:
            return json.dumps({"概要": "分段要点"}, ensure_ascii=False), {}
        text = slots[next(iter(slots))]
        reqs = ["峰段电价 1.14 元/kWh [S101]", "储能舱防火间距不小于 12 米 [S102]"]
        value = {"摘要": "摘要", "概览": "概览", "要求": reqs if "电费账单" in text else []}
        return json.dumps(value, ensure_ascii=False), {}


def test_requirements_are_listed_per_folder_and_numbered_across_the_library(tmp_path):
    lib = library.build(_ctx(tmp_path, RequirementsPool())[0], _blocks(), {})
    reqs = lib.requirements
    assert [r["id"] for r in reqs] == ["R1", "R2"]
    assert reqs[1]["text"].startswith("储能舱防火间距") and reqs[1]["source"] == "三年电费账单.xlsx"
    root = tmp_path / library.FOLDER
    assert (root / "01-调研纪要" / "要求.md").read_text() == "（无）\n", "没有要求也算合格"
    assert "防火间距" in (root / "02-三年电费账单" / "要求.md").read_text()


def test_library_without_requirements_is_rebuilt(tmp_path):
    library.build(_ctx(tmp_path, FakePool())[0], _blocks(), {})
    manifest = tmp_path / library.FOLDER / "manifest.json"
    old = json.loads(manifest.read_text())
    old.pop("version")
    manifest.write_text(json.dumps(old, ensure_ascii=False))
    again = RequirementsPool()
    lib = library.build(_ctx(tmp_path, again)[0], _blocks(), {})
    assert again.calls and not lib.reused and len(lib.requirements) == 2


def test_small_material_gets_requirements_without_a_library(tmp_path):
    pool = RequirementsPool()
    ctx, events = _ctx(tmp_path, pool)
    rows = library.extract_requirements(ctx, _blocks(), {"调研纪要.docx": "客户交底"})
    assert [r["id"] for r in rows] == ["R1", "R2"]
    assert rows[0]["source"] == "三年电费账单.xlsx"
    assert not (tmp_path / library.FOLDER).exists(), "不建资料库，只列要求"
    assert all("要求" in label for _, label, _ in pool.calls)
    assert events[-1][1]["ag"]["metadata"]["requirements"] == 2

    again = RequirementsPool()
    roles = {"调研纪要.docx": "客户交底"}
    assert library.extract_requirements(_ctx(tmp_path, again)[0], _blocks(), roles) == rows
    assert again.calls == [], "同一份资料复用清单，不再花钱"
