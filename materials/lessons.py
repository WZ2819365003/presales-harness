"""P4 cross-run writing lessons.

Lessons live outside any single run in ``.runtime/lessons.json``. Each lesson keeps
its source runs, hit count, last-seen time and a status:

* ``生效``   – injected into writer messages (mechanical gate lessons start here,
               because the gates themselves are the ground truth);
* ``待确认`` – proposed from scorer issues; a person approves it before use;
* ``降级``   – not hit for ``DECAY_RUNS`` consecutive runs, no longer injected.
               A new hit restores it to ``生效``.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path

import runtime

STORE = runtime.ROOT / ".runtime/lessons.json"
from presales.config import default_config

DECAY_RUNS = default_config().lessons.decay_runs
INJECT_LIMIT = default_config().lessons.inject_limit
LOCK = threading.Lock()


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load() -> dict:
    if STORE.is_file():
        return json.loads(STORE.read_text())
    return {"说明": __doc__.strip().splitlines()[0], "经验": {}}


def save(data: dict):
    STORE.parent.mkdir(parents=True, exist_ok=True)
    runtime.dump(STORE, data)


def _gate_lessons(problem: str, body_lines: list[str]) -> list[tuple[str, str, str, str]]:
    """(key, 类别, 规则, 示例) from one mechanical-check problem."""
    out = []
    # 只从阻断级（❌）命中学习；提示级可能是误判（如「任何以」误中「何以」）。
    for word, category, fix in re.findall(r"❌[^\n]*「([^」]+)」（([^）]+)）[\s\S]*?↳ 改为：([^\n]+)", problem):
        if word == "文档部件自指密度":
            continue
        fix = re.sub(r"^改为", "", fix.strip())
        out.append((f"词:{word}", category, f"不用「{word}」，改用：{fix}。", word))
    if "文档部件自指" in problem:
        hit = next((ln for ln in body_lines if re.search(r"本(?:节|章|小节|表|图)", ln)), "")
        sample = re.search(r".{0,8}本(?:节|章|小节|表|图).{0,8}", hit)
        out.append(("自指", "版面语气", "不用「本节/本章/本表」等文档部件作主语，让业务对象作主语。",
                    sample.group(0) if sample else ""))
    if problem.startswith("开篇必须"):
        out.append(("标题格式", "结构", "从指定的 ## 标题开始，三级标题只用规划给定的单元标题，不加编号。", ""))
    if problem.startswith("正文太短"):
        out.append(("篇幅不足", "篇幅", "按规划的单元体量写足，每个单元写到对象、判据、责任方、产物或异常处置。", ""))
    if "缺少必需的决策表" in problem:
        out.append(("缺表", "结构", "叙述小节至少一个能辅助判断的 Markdown 表格。", ""))
    return out


def learn_from_run(work: Path, run_id: str) -> dict:
    """Update lessons from one finished run's attempt logs. Returns a summary."""
    logs = work / "logs"
    hits: dict[str, tuple[str, str, str]] = {}
    for file in sorted(logs.glob("section-*-attempt-*.json")):
        data = json.loads(file.read_text())
        body = file.with_suffix(".md")
        lines = body.read_text().splitlines() if body.is_file() else []
        for problem in data.get("problems", []):
            for key, category, rule, sample in _gate_lessons(problem, lines):
                hits.setdefault(key, (category, rule, sample))
    with LOCK:
        data = load()
        lessons = data["经验"]
        if run_id in data.get("已学习运行", []):
            return {"新增": 0, "命中": 0, "降级": 0, "跳过": True}
        added = restored = decayed = 0
        for key, (category, rule, sample) in hits.items():
            row = lessons.get(key)
            if row is None:
                lessons[key] = {"类别": category, "规则": rule, "示例": [sample] if sample else [],
                                "来源": "机械检查", "状态": "生效", "命中次数": 1, "未命中运行": 0,
                                "首次": _now(), "最近": _now(), "来源运行": [run_id]}
                added += 1
                continue
            row["命中次数"] += 1
            row["未命中运行"] = 0
            row["最近"] = _now()
            row["来源运行"] = (row["来源运行"] + [run_id])[-10:]
            if sample and sample not in row["示例"]:
                row["示例"] = (row["示例"] + [sample])[-3:]
            if row["状态"] == "降级":
                row["状态"] = "生效"
                restored += 1
        for key, row in lessons.items():
            if key in hits or row["来源"] != "机械检查":
                continue
            row["未命中运行"] += 1
            if row["状态"] == "生效" and row["未命中运行"] >= DECAY_RUNS:
                row["状态"] = "降级"
                decayed += 1
        data["已学习运行"] = (data.get("已学习运行", []) + [run_id])[-200:]
        save(data)
    return {"新增": added, "命中": len(hits), "恢复": restored, "降级": decayed}


def propose_from_score(answer: dict, run_id: str) -> int:
    """Scorer issues become 待确认 lessons; a person approves them with the CLI."""
    n = 0
    with LOCK:
        data = load()
        for issue in answer.get("issues", []):
            if issue.get("severity") not in ("critical", "important") or issue.get("scope") != "content":
                continue
            key = "评分:" + re.sub(r"\W", "", issue["problem"])[:24]
            if key in data["经验"]:
                data["经验"][key]["命中次数"] += 1
                data["经验"][key]["最近"] = _now()
                continue
            data["经验"][key] = {"类别": "评分意见", "规则": issue["fix"][:160], "示例": [issue["problem"][:80]],
                                 "来源": "评分", "状态": "待确认", "命中次数": 1, "未命中运行": 0,
                                 "首次": _now(), "最近": _now(), "来源运行": [run_id]}
            n += 1
        save(data)
    return n


def set_status(key: str, status: str) -> dict:
    with LOCK:
        data = load()
        if key not in data["经验"]:
            raise KeyError(f"没有经验条目 {key}")
        data["经验"][key]["状态"] = status
        save(data)
        return data["经验"][key]


def active() -> list[tuple[str, dict]]:
    rows = [(k, v) for k, v in load()["经验"].items() if v["状态"] == "生效"]
    rows.sort(key=lambda kv: (-kv[1]["命中次数"], kv[1]["最近"]), reverse=False)
    return rows[:INJECT_LIMIT]


def slot_text() -> tuple[str, list[str]]:
    rows = active()
    if not rows:
        return "", []
    lines = [f"- {v['规则']}" + (f"（往次出现过：{'；'.join(v['示例'][-2:])}）" if v["示例"] else "")
             for _, v in rows]
    return "\n".join(lines), [k for k, _ in rows]
