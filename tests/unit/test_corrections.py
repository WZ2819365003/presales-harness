"""被后来修正的旧数字：找出、复用、不看别家案例、逐节检查挡住旧数字。不调用模型。"""

import json

from presales.agents import corrections
from presales.agents.context import RunContext
from presales.config import load_config
from presales.gates import sections
from presales.intake.models import Block

ROW = {"对象": "空压站年用电量", "旧值": "520万kWh", "新值": "438万kWh", "依据": "能源审计修订版"}


class FakePool:
    def __init__(self, compare=(ROW,), bad_first=False):
        self.calls = []
        self.compare = list(compare)
        self.bad_first = bad_first

    def ask(self, session, label, slots, *, agent="writer"):
        self.calls.append(label)
        if self.bad_first and len(self.calls) == 1:
            return "好的。", {}
        if "比对" in label:
            return json.dumps({"修正": self.compare}, ensure_ascii=False), {}
        value = "520万kWh" if "纪要" in str(slots) else "438万kWh"
        row = {"对象": "空压站年用电量", "数值": value, "说法": "初估", "块号": "S001"}
        return json.dumps({"数字": [row]}, ensure_ascii=False), {}


def _blocks():
    return [
        Block(id="S001", file="调研纪要.docx", locator="第1段", kind="text",
              text="空压站年用电初估 520 万 kWh。"),
        Block(id="S002", file="能源审计修订版.docx", locator="第1段", kind="text",
              text="空压站年用电修订为 438 万 kWh。"),
        Block(id="S003", file="06-历史案例-澜川电子厂.docx", locator="第1段", kind="text",
              text="投资 96.5 万元。"),
    ]  # fmt: skip


ROLES = {"06-历史案例-澜川电子厂.docx": "历史案例"}


def _ctx(tmp_path, pool):
    return RunContext(tmp_path, {}, lambda *a, **k: None, pool, load_config(), tmp_path)


def test_finds_superseded_numbers_and_reuses_them(tmp_path):
    pool = FakePool(bad_first=True)
    rows = corrections.find(_ctx(tmp_path, pool), _blocks(), ROLES)
    assert rows == [ROW]
    assert not any("澜川" in c for c in pool.calls), "别家案例不参与"
    assert len([c for c in pool.calls if "候选" in c]) == 3, "两份资料各一次，第一次不合格重试"
    saved = json.loads((tmp_path / corrections.SUPERSEDED).read_text())
    assert saved["rows"] == [ROW]

    again = FakePool()
    assert corrections.find(_ctx(tmp_path, again), _blocks(), ROLES) == [ROW]
    assert again.calls == [], "同一份资料复用"


def test_drops_rows_without_a_change(tmp_path):
    same = {**ROW, "新值": "520万kWh"}
    assert corrections.find(_ctx(tmp_path, FakePool(compare=[same])), _blocks(), ROLES) == []


def _work(tmp_path, rows):
    (tmp_path / "logs").mkdir(exist_ok=True)
    (tmp_path / sections.SUPERSEDED).write_text(json.dumps({"rows": rows}, ensure_ascii=False))
    return tmp_path


def test_section_check_blocks_the_old_number(tmp_path):
    work = _work(tmp_path, [ROW])
    leak = "重点核对 438万kWh 与按铭牌估算的 520 万kWh 之间的差异来源。"
    problems = sections._superseded_problems(work, leak)
    assert len(problems) == 1 and "520万kWh" in problems[0] and "438万kWh" in problems[0]
    assert sections._superseded_problems(work, "空压站年用电 438 万 kWh。") == []
    assert sections._superseded_problems(work, "累计 1520万kWh，另有 520kW 机组。") == [], (
        "更长的数或不同单位不算"
    )
    assert sections._superseded_problems(tmp_path / "none", leak) == [], "没找过就不检查"
