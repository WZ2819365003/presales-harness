"""全文规划（旧接口）。纯逻辑已迁到 presales.domain.plan（P1）；make_plan、save_cards 仍在此，后续迁到 agents 层。"""
from __future__ import annotations

import json
from pathlib import Path

from materials import length
from presales.config import default_config
from presales.domain import plan as _plan

PLANNER_SYSTEM = _plan.PLANNER_SYSTEM
NUMBER = _plan.NUMBER
ALIASES = _plan.ALIASES
normalize = _plan.normalize
division = _plan.division
units_of = _plan.units_of
card = _plan.card
board_text = _plan.board_text
balance = _plan.balance
load_json = _plan.load_json


def _budget(target, sizes):
    return _plan.UnitBudget(target, sizes, default_config().length) if sizes else None


def plan_prompt(brief: str, units: dict[str, tuple], target: int, sizes: dict[str, int]) -> str:
    return _plan.plan_prompt(brief, units, _budget(target, sizes))


def validate(plan: dict, brief: str, keys: list[str], target: int | None = None,
             sizes: dict[str, int] | None = None) -> list[str]:
    return _plan.validate(plan, brief, keys, _budget(target, sizes))


def make_plan(writers, work: Path, brief: str, units: dict[str, tuple], event, target: int,
              sizes: dict[str, int]) -> dict:
    path = work / "logs/state-board.json"
    if path.is_file():
        saved = json.loads(path.read_text())
        if saved.get("plan") and saved.get("target") == target and \
                all(e.startswith("各叙述节单元合计") for e in validate(saved["plan"], brief, list(units), target, sizes)):
            return saved["plan"]
    slots = {"_head": plan_prompt(brief, units, target, sizes)}
    errs = []
    for attempt in range(1, 4):
        text, _ = writers.ask("plan", f"规划-{attempt}", slots, agent="planner")
        try:
            plan = normalize(load_json(text))
            errs = validate(plan, brief, list(units), target, sizes)
        except ValueError as ex:
            raw = text[text.find("{"):]
            pos = getattr(ex, "pos", 0)
            errs = [f"JSON 无法解析：{ex}。出错位置附近：{raw[max(0, pos - 60):pos + 20]}。检查括号是否配对。"]
        if not errs:
            path.write_text(json.dumps({"plan": plan, "cards": {}, "target": target, "sizes": sizes},
                                       ensure_ascii=False, indent=1))
            alloc = {k: len(v) for k, v in plan["单元"].items()}
            planned = length.FIXED_CHARS + sum(length.section_target(n, sizes[k]) for k, n in alloc.items())
            event("规划", f"提炼 {len(plan['要点'])} 个要点；篇幅目标 {target} 字，"
                          f"单元分配 {'、'.join(f'{k}×{n}' for k, n in alloc.items())}，预计 {planned} 字")
            return plan
        if errs and attempt == 3 and all(e.startswith("各叙述节单元合计") for e in errs):
            # 篇幅总量只作建议：结构合格、只差总量时按规划接受，不让整轮失败。
            event("规划", "单元总量与篇幅目标仍有偏差，按规划接受", "\n".join(errs))
            errs = []
            path.write_text(json.dumps({"plan": plan, "cards": {}, "target": target, "sizes": sizes},
                                       ensure_ascii=False, indent=1))
            return plan
        event("规划", f"第 {attempt} 次规划未通过校验", "\n".join(errs))
        slots = {"_head": "上一版规划未通过校验，按下列问题修正后输出完整 JSON：\n" + "\n".join(errs[:12])}
    raise RuntimeError("规划连续三次未通过校验：" + "；".join(errs[:6]))


def save_cards(work: Path, cards: dict[str, dict]):
    path = work / "logs/state-board.json"
    data = json.loads(path.read_text())
    data["cards"] = cards
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1))
