"""采集、归并分类、候选修改、审核、应用与回滚。

省 token 的做法：用户反馈归一一次批量调用；问题分类与根因一次批量调用，只送每个问题的
少量摘录；候选修改只对“通用 Skill 缺陷”逐个生成。程序缺陷能直接认出的不调模型。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from skillopt.model import (
    APPLIED,
    APPROVED,
    CATEGORIES,
    CLOSED,
    FAILURE,
    FEEDBACK,
    OPEN,
    PENDING,
    PROGRAM,
    PROJECT,
    RECURRED,
    REJECTED,
    ROLLED_BACK,
    SKILL,
    WATCH,
    Adapter,
    Case,
    Proposal,
)
from skillopt.store import Store

MIN_PROJECTS = 2
"""至少在几个不同项目里出现，才算通用 Skill 缺陷、才生成候选修改。"""
MAX_GROWTH = 600
"""一条候选修改最多让 Skill 文件净增多少字：防止规则越堆越多。"""
_EXCERPT = 240
_PER_CASE = 3
_TRACE = re.compile(r"Traceback|Error\b|Exception|exit=\d|退出码|KeyError|TypeError|未找到文件")


class SkillOptError(RuntimeError):
    """审核、应用或回滚的前提不满足。"""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _json(text: str) -> Any:
    """取模型回答里的 JSON（允许包在代码块或前后有说明文字）。"""
    match = re.search(r"(\[.*\]|\{.*\})", text, re.S)
    if not match:
        raise ValueError("模型回答里没有 JSON")
    return json.loads(match.group(1))


# ── 采集 ───────────────────────────────────────────────────────────────────


def collect(store: Store, adapter: Adapter, refs: Sequence[str]) -> int:
    """把这些运行里的信号收进来（已收过的跳过），返回新增条数。"""
    added = 0
    with store.edit() as state:
        for ref in refs:
            for signal in adapter.collect(ref):
                if signal.id not in state["signals"]:
                    state["signals"][signal.id] = {**signal.to_json(), "收录": _now()}
                    added += 1
    return added


# ── 归并、分类、根因 ──────────────────────────────────────────────────────────

_NORMALIZE = """下面是用户对自动生成的方案提的修改意见。给每条意见定一个“问题键”，
用于把不同项目里同类的问题归到一起。

规则：
- 问题键写问题的类型（如“结论先行不足”“测算口径未说明”“术语口语化”），8～16 字，
  不含客户名、地名、金额、章节号等项目内容；
- 只对这一个项目有意义的要求（改某个数、加某个客户特有的内容、按客户喜好调措辞），
  个性化 填 true；对同类方案普遍适用的写法问题，个性化 填 false。

意见：
{items}

只输出 JSON 数组：[{{"id": "…", "问题键": "…", "个性化": true 或 false}}]"""

_CLASSIFY = """你在给一个自动写作 Harness 做问题分诊。每个问题是同一问题键下归并的信号（用户反馈、
AI 闸退改意见、运行失败），已注明出现在几个不同项目里。

给每个问题判断：
- 类别：项目个性化（只是这个项目的特殊要求。客户改参数、改金额、增删章节、改标题、补内容，
  都是正常的个性化修改，不是缺陷；只有摘录能看出系统没正确执行之前的要求时——比如用户
  指出改过的数字在别处还是旧值、同一要求要重复提——才判为程序缺陷或通用Skill缺陷）、
  通用Skill缺陷（写作规范、提示词或 Skill 说明没讲清，换个项目也会出）、
  程序缺陷（代码、闸的扫描范围、格式解析、工具出错，改说明解决不了）；
- 根因：一两句话，说清为什么会出这个问题，不要复述现象；
- Skill：若是通用Skill缺陷，写最该修改的 Skill 名（只能从下面列表里选）；否则留空。

可修改的 Skill：{skills}

问题：
{cases}

只输出 JSON 数组：[{{"id": "…", "类别": "…", "根因": "…", "Skill": "…"}}]"""


def _normalize(state: dict[str, Any], adapter: Adapter) -> None:
    """用户反馈没有问题键：一次批量调用归一；个性化要求的键带上项目名，不跨项目归并。"""
    raw = [s for s in state["signals"].values() if s["source"] == FEEDBACK and not s["key"]]
    if not raw:
        return
    items = "\n".join(f"- id={s['id']}：{s['text'][:_EXCERPT]}" for s in raw)
    answer = {str(r.get("id")): r for r in _json(adapter.ask(_NORMALIZE.format(items=items)))}
    for signal in raw:
        row = answer.get(signal["id"]) or {}
        key = str(row.get("问题键") or "").strip()[:20] or "未归类反馈"
        signal["key"] = f"项目:{signal['project']}:{key}" if row.get("个性化") else key


def _after(at: str, closed_at: str) -> bool:
    """运行时间是否晚于关闭时间；时间不明的算历史记录。"""
    try:
        return bool(at) and datetime.fromisoformat(at) > datetime.fromisoformat(closed_at)
    except ValueError:
        return False


def _group(state: dict[str, Any]) -> dict[str, Case]:
    """按问题键归并成问题；原有问题的分类保留，信号变了的清空分类待重判。

    已关闭的问题不重判：关闭前的运行补收进来只是历史记录；关闭后的运行又出现，标为复发。
    """
    old = {c["key"]: c for c in state["cases"].values()}
    groups: dict[str, list[dict[str, Any]]] = {}
    for signal in state["signals"].values():
        if signal["key"]:
            groups.setdefault(signal["key"], []).append(signal)
    cases = {}
    for key, rows in groups.items():
        ids = sorted(s["id"] for s in rows)
        case = Case(key, ids, sorted({s["project"] for s in rows}))
        before = old.get(key)
        if before:
            case.status, case.closed_at = before.get("status", OPEN), before.get("closed_at", "")
            if before["signals"] == ids or case.status != OPEN:
                case.category, case.cause = before["category"], before["cause"]
                case.skill, case.note = before["skill"], before["note"]
        newer = [s for s in rows if case.closed_at and _after(s.get("at", ""), case.closed_at)]
        if case.status in (CLOSED, RECURRED) and newer:
            case.status = RECURRED
            case.note = f"关闭后又在 {len({s['run'] for s in newer})} 轮新运行里出现"
        cases[case.id] = case
    return cases


def _program(rows: Sequence[Mapping[str, Any]]) -> bool:
    """全是运行失败、且带报错痕迹：直接认作程序缺陷，不调模型。"""
    return all(r["source"] == FAILURE and _TRACE.search(r["text"]) for r in rows)


def triage(
    store: Store, adapter: Adapter, *, min_projects: int = MIN_PROJECTS, limit: int = 30
) -> list[Case]:
    """归并信号、分类、写根因。返回这次新判的问题。

    模型说是通用 Skill 缺陷、但只在不到 min_projects 个项目里出现过的，降为“待观察”：
    个别案例不沉淀成全局规则，等别的项目也出现再提。
    """
    with store.edit() as state:
        _normalize(state, adapter)
        cases = _group(state)
        signals = state["signals"]
        fresh = [c for c in cases.values() if not c.category]
        asking = []
        for case in fresh:
            rows = [signals[i] for i in case.signals]
            if _program(rows):
                case.category, case.cause = PROGRAM, "运行报错，需要修代码或工具。"
            else:
                asking.append(case)
        asking = asking[:limit]
        if asking:
            _classify(asking, signals, adapter)
        for case in fresh:
            if case.category == SKILL and len(case.projects) < min_projects:
                case.category = WATCH
                case.note = f"只在 {len(case.projects)} 个项目出现，未达 {min_projects} 个，先观察"
        state["cases"] = {cid: asdict(c) for cid, c in cases.items()}
    return fresh


def _classify(cases: Sequence[Case], signals: Mapping[str, Any], adapter: Adapter) -> None:
    lines = []
    for case in cases:
        rows = [signals[i] for i in case.signals]
        sources = "、".join(sorted({r["source"] for r in rows}))
        samples = "；".join(
            f"[{r['source']}·{r['where'] or '—'}] {r['text'][:_EXCERPT]}"
            + (f"（上下文：{json.dumps(r['context'], ensure_ascii=False)[:_EXCERPT]}）"
               if r["context"] else "")
            for r in rows[:_PER_CASE]
        )  # fmt: skip
        hint = "（像个性化要求）" if case.key.startswith("项目:") else ""
        lines.append(
            f"- id={case.id}{hint} 问题键={case.key} 来源={sources} 信号 {len(rows)} 条、"
            f"项目 {len(case.projects)} 个。摘录：{samples}"
        )
    prompt = _CLASSIFY.format(skills="、".join(adapter.skills()) or "无", cases="\n".join(lines))
    answer = {str(r.get("id")): r for r in _json(adapter.ask(prompt))}
    names = set(adapter.skills())
    for case in cases:
        row = answer.get(case.id) or {}
        kind = str(row.get("类别") or "")
        case.category = kind if kind in CATEGORIES else WATCH
        case.cause = str(row.get("根因") or "")[:300]
        skill = str(row.get("Skill") or "")
        case.skill = skill if skill in names else ""
        if case.category == SKILL and not case.skill:
            case.category, case.note = WATCH, "说不出该改哪个 Skill，先观察"


# ── 候选修改 ──────────────────────────────────────────────────────────────

_PROPOSE = """一个通用写作问题在 {n} 个不同项目里反复出现，需要修改 Skill 说明来根治。

问题：{key}
根因：{cause}
摘录：
{samples}

要改的 Skill（{skill}）全文：
<<<
{text}
>>>

要求：
- 做最小修改：优先改写已有的相关句子，没有相关句子才在末尾追加一小段；
- 写通用规则，不出现任何客户名、地名、金额或个别项目的内容；
- 净增不超过 {growth} 字；不要和已有规则重复或矛盾。

只输出 JSON：{{"原文": "要替换的原句（必须逐字出自全文；追加时留空）", "新文": "…", "理由": "…"}}"""


def propose(
    store: Store, adapter: Adapter, *, case_id: str | None = None, growth: int = MAX_GROWTH
) -> list[Proposal]:
    """给通用 Skill 缺陷生成候选修改（已有待审或已应用修改的问题跳过）。"""
    skills = adapter.skills()
    with store.edit() as state:
        busy = {p["case"] for p in state["proposals"].values()
                if p["status"] in (PENDING, APPROVED)}  # fmt: skip
        applied = {p["case"] for p in state["proposals"].values() if p["status"] == APPLIED}
        made = []
        for cid, case in state["cases"].items():
            status = case.get("status", OPEN)
            if case["category"] != SKILL or cid in busy or (case_id and cid != case_id):
                continue
            if status == CLOSED or (cid in applied and status != RECURRED):
                continue  # 已解决的不重复提；改过 Skill 仍复发的才再提
            path = skills.get(case["skill"])
            if path is None or not path.is_file():
                case["note"] = f"找不到 Skill 文件：{case['skill']}"
                continue
            text = path.read_text()
            rows = [state["signals"][i] for i in case["signals"][:_PER_CASE]]
            samples = "\n".join(f"- [{r['source']}] {r['text'][:_EXCERPT]}" for r in rows)
            prompt = _PROPOSE.format(n=len(case["projects"]), key=case["key"],
                                     cause=case["cause"], samples=samples, skill=case["skill"],
                                     text=text, growth=growth)  # fmt: skip
            answer = _json(adapter.ask(prompt))
            old, new = str(answer.get("原文") or ""), str(answer.get("新文") or "").strip()
            problem = _check(text, old, new, case["projects"], growth) or _valid(
                adapter, case["skill"], _patched(text, old, new)
            )
            if problem:
                case["note"] = f"候选修改没通过检查：{problem}"
                continue
            proposal = Proposal(cid, case["skill"], old, new,
                                str(answer.get("理由") or "")[:300], _sha(text))  # fmt: skip
            proposal.history.append({"时间": _now(), "动作": "生成"})
            state["proposals"][proposal.id] = {"id": proposal.id, **asdict(proposal)}
            made.append(proposal)
    return made


def _check(text: str, old: str, new: str, projects: Sequence[str], growth: int) -> str:
    """候选修改的机械检查：原句唯一可定位、增量受限、不夹带项目内容。"""
    if not new:
        return "新文为空"
    if old and text.count(old) != 1:
        return "原文在 Skill 里找不到或不唯一"
    if len(new) - len(old) > growth:
        return f"净增 {len(new) - len(old)} 字，超过 {growth} 字"
    leaked = [p for p in projects if p and len(p) >= 2 and p in new]  # noqa: PLR2004
    if leaked:
        return "新文里出现了项目名：" + "、".join(leaked)
    return ""


def _patched(text: str, old: str, new: str) -> str:
    return text.replace(old, new, 1) if old else text.rstrip("\n") + "\n\n" + new + "\n"


def _valid(adapter: Adapter, skill: str, text: str) -> str:
    """适配器可选提供 validate(名字, 改后全文) → 问题说明（空为通过），如检查代码能否编译。"""
    check = getattr(adapter, "validate", None)
    return check(skill, text) if check else ""


# ── 审核、应用、回滚 ────────────────────────────────────────────────────────


def _proposal(state: dict[str, Any], pid: str) -> dict[str, Any]:
    found = [p for k, p in state["proposals"].items() if k.startswith(pid)]
    if len(found) != 1:
        raise SkillOptError(f"找不到唯一的候选修改：{pid}")
    return found[0]


def review(store: Store, pid: str, *, approve: bool, note: str = "") -> dict[str, Any]:
    """人工审核：批准或否决一条待审修改。"""
    with store.edit() as state:
        row = _proposal(state, pid)
        if row["status"] != PENDING:
            raise SkillOptError(f"只有待审的修改能审核，当前是 {row['status']}")
        row["status"] = APPROVED if approve else REJECTED
        row["history"].append({"时间": _now(), "动作": row["status"], "说明": note})
        return row


def apply(store: Store, adapter: Adapter, pid: str) -> dict[str, Any]:
    """应用已批准的修改：文件自生成以来没被改过才写，写前备份原文件。"""
    with store.edit() as state:
        row = _proposal(state, pid)
        if row["status"] != APPROVED:
            raise SkillOptError(f"只有已批准的修改能应用，当前是 {row['status']}")
        path = _skill_path(adapter, row["skill"])
        text = path.read_text()
        if _sha(text) != row["base_sha"]:
            raise SkillOptError("Skill 文件在生成修改后被改过，请重新生成候选修改")
        updated = _patched(text, row["old"], row["new"])
        problem = _valid(adapter, row["skill"], updated)
        if problem:
            raise SkillOptError(problem)
        store.backups.mkdir(parents=True, exist_ok=True)
        (store.backups / f"{row['id']}.bak").write_text(text)
        path.write_text(updated)
        row["status"], row["applied_sha"] = APPLIED, _sha(updated)
        _set_case(state, row["case"], CLOSED, "已应用 Skill 修改 " + row["id"])
        row["history"].append({"时间": _now(), "动作": APPLIED})
        return row


def rollback(store: Store, adapter: Adapter, pid: str) -> dict[str, Any]:
    """回滚已应用的修改：文件应用后没被别人改过才恢复备份，否则请人工处理。"""
    with store.edit() as state:
        row = _proposal(state, pid)
        if row["status"] != APPLIED:
            raise SkillOptError(f"只有已应用的修改能回滚，当前是 {row['status']}")
        path = _skill_path(adapter, row["skill"])
        if _sha(path.read_text()) != row["applied_sha"]:
            raise SkillOptError(
                "Skill 文件在应用后又被改过，自动回滚可能覆盖别人的修改，请人工处理"
            )
        path.write_text((store.backups / f"{row['id']}.bak").read_text())
        row["status"] = ROLLED_BACK
        _set_case(state, row["case"], OPEN, "Skill 修改已回滚")
        row["history"].append({"时间": _now(), "动作": ROLLED_BACK})
        return row


def _set_case(state: dict[str, Any], cid: str, status: str, note: str) -> None:
    case = state["cases"].get(cid)
    if case:
        case["status"], case["note"] = status, note
        case["closed_at"] = _now() if status == CLOSED else ""


def close(store: Store, cid: str, note: str, *, since: str = "") -> dict[str, Any]:
    """人工关闭一个问题（如代码已修复）。

    since 是修复生效的时间，默认现在；此前的运行再收进来只算历史，此后的运行再出现标为复发。
    """
    with store.edit() as state:
        found = [c for k, c in state["cases"].items() if k.startswith(cid)]
        if len(found) != 1:
            raise SkillOptError(f"找不到唯一的问题：{cid}")
        case = found[0]
        if since:
            try:
                datetime.fromisoformat(since)
            except ValueError:
                raise SkillOptError(f"时间格式不对：{since}") from None
        case["status"], case["note"] = CLOSED, "已关闭：" + note
        case["closed_at"] = since or _now()
        return case


def _skill_path(adapter: Adapter, name: str) -> Path:
    path = adapter.skills().get(name)
    if path is None:
        raise SkillOptError(f"适配器没有列出这个 Skill：{name}")
    return path


# ── 汇总 ──────────────────────────────────────────────────────────────────


def report(store: Store) -> str:
    """按类别列出问题和候选修改，供人工审核。"""
    state = store.load()
    lines = []
    cases = [{"id": k, **c} for k, c in state["cases"].items()]
    groups = [("复发", [c for c in cases if c.get("status") == RECURRED])]
    groups += [(kind, [c for c in cases if c["category"] == kind and c.get("status", OPEN) == OPEN])
               for kind in (SKILL, WATCH, PROGRAM, PROJECT)]  # fmt: skip
    groups.append(("已关闭", [c for c in cases if c.get("status") == CLOSED]))
    for title, rows in groups:
        if not rows:
            continue
        lines.append(f"## {title}（{len(rows)}）")
        for c in rows:
            lines.append(f"- {c['id'][:8]} {c['key']}：{len(c['signals'])} 条信号，"
                         f"{len(c['projects'])} 个项目"
                         + (f"；根因：{c['cause']}" if c["cause"] else "")
                         + (f"；{c['note']}" if c["note"] else ""))  # fmt: skip
    if state["proposals"]:
        lines.append("## 候选修改")
        for p in state["proposals"].values():
            lines.append(f"- {p['id']} [{p['status']}] {p['skill']}：{p['reason']}")
            lines.append(f"    原文：{p['old'] or '（追加到末尾）'}")
            lines.append(f"    新文：{p['new']}")
    return "\n".join(lines) or "还没有问题记录。"
