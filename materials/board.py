"""P2 document state board: division of labour across sections + summary cards.

The planner (one model call, validated in code) extracts the brief's key points
and assigns each to exactly one owner section. Every writer message carries its
section's share of that plan. After a section passes its checks, a summary card
is extracted *by code* (no model call) and shown to later sections.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from materials import length

PLANNER_SYSTEM = (
    "你是售前决策方案的统稿规划人。只从客户交底中提炼要点，不新增事实、数字、日期或标准。"
    "为每个要点指定唯一一个负责完整展开的小节，其余小节最多一句指回，避免全文重复。"
    "同时为每个小节列出它必须展开到可执行程度的内容，让评审人不必二次整理。只输出 JSON。"
)

NUMBER = re.compile(r"\d+(?:\.\d+)?\s*(?:%|万\s*kWh|kWh|元/kWh|万元|元|年|个|档)")


def plan_prompt(brief: str, units: dict[str, tuple], target: int, sizes: dict[str, int]) -> str:
    rows = "\n".join(f"- {key}《{u[0]}》：{u[3]}" for key, u in units.items())
    narrative = ", ".join(f"{k}≈{v}字/单元" for k, v in sizes.items())
    budget = target - length.FIXED_CHARS
    avg = max(1, round(budget / len(sizes) / (sum(sizes.values()) / len(sizes))))
    return f"""客户交底：
{brief}

全文小节与分工范围：
{rows}

输出一个 JSON 对象，格式：
{{"要点":[{{"id":"K1","内容":"不超过50字，来自交底","主述":"小节编号","指回":["可一句指回的小节编号"]}}],
 "各节":{{"11":{{"须展开":["不超过40字的展开项，2至4条"],"不写":["交给其他小节的内容，0至3条"]}}}},
 "单元":{{"11":[{{"标题":"不超过16字的三级标题","覆盖":"不超过40字，本单元写什么"}}]}}}}
篇幅：全文目标约 {target} 字，其中叙述小节合计约 {budget} 字。叙述小节为 {", ".join(sizes)}，
每个单元的体量取自客户认可的写法样板：{narrative}。有多个单元的小节另加约 {length.LEAD} 字引子段。
为每个叙述小节给出 1 至 {length.MAX_UNITS} 个单元，使各节单元体量之和接近叙述预算（平均每节约 {avg} 个单元，可按轻重增减）；
内容重、决策关键的小节多分单元。只有 1 个单元的小节不加三级标题，单元列表只写 1 项。
测算小节不列单元。
要求：要点 8 至 16 个；每个要点只有一个主述小节；每个小节至少主述一个要点；
须展开写到对象、判据、责任方、产物或异常处置这一层，不写空泛原则；
内容里出现的数字必须在交底原文中出现过。字符串内不用英文双引号。"""


ALIASES = {"title": "标题", "name": "标题", "heading": "标题", "单元标题": "标题",
           "cover": "覆盖", "coverage": "覆盖", "scope": "覆盖", "覆盖范围": "覆盖", "内容范围": "覆盖",
           "content": "内容", "text": "内容", "owner": "主述", "main": "主述", "refer": "指回", "refs": "指回",
           "points": "要点", "sections": "各节", "units": "单元", "expand": "须展开", "exclude": "不写"}


def normalize(value):
    """Map English / variant field names to the schema and strip heading marks from titles (code, not retry)."""
    if isinstance(value, list):
        return [normalize(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        k = ALIASES.get(k, ALIASES.get(str(k).lower(), k))
        v = normalize(v)
        if k == "标题" and isinstance(v, str):
            v = re.sub(r"^\s*#+\s*", "", v)
            v = re.sub(r"^(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+、|[（(]\d+[)）])\s*", "", v).strip()
        if k == "主述" and isinstance(v, (int, float)):
            v = str(int(v))
        out[k] = v
    return out


def validate(plan: dict, brief: str, keys: list[str], target: int | None = None,
             sizes: dict[str, int] | None = None) -> list[str]:
    errs = []
    if sizes:
        table = plan.get("单元")
        if not isinstance(table, dict):
            errs.append("缺少「单元」。")
            table = {}
        alloc = {}
        for key in sizes:
            rows = table.get(key)
            if not isinstance(rows, list) or not 1 <= len(rows) <= length.MAX_UNITS:
                errs.append(f"{key} 的单元须为 1 至 {length.MAX_UNITS} 项。")
                continue
            titles = []
            for row in rows:
                if not isinstance(row, dict) or not isinstance(row.get("标题"), str) or not isinstance(row.get("覆盖"), str) \
                        or not 2 <= len(row["标题"]) <= 16 or len(row["覆盖"]) > 50 or re.search(r"[#\d.、]", row["标题"][:2]):
                    errs.append(f"{key} 单元格式无效：{str(row)[:60]}。每个单元须是 "
                                "{\"标题\":\"2 至 16 字\",\"覆盖\":\"不超过 50 字\"}，键名用中文「标题」「覆盖」。")
                    continue
                titles.append(row["标题"])
            if len(set(titles)) != len(titles):
                errs.append(f"{key} 单元标题重复。")
            alloc[key] = len(rows)
        if len(alloc) == len(sizes):
            errs.extend(length.check_allocation(target, alloc, sizes))
        for extra in set(table) - set(sizes):
            table.pop(extra)
    points = plan.get("要点")
    sections = plan.get("各节")
    if not isinstance(points, list) or not 8 <= len(points) <= 16:
        errs.append("要点须为 8 至 16 个。")
        points = points if isinstance(points, list) else []
    if not isinstance(sections, dict) or set(sections) != set(keys):
        errs.append(f"各节须恰好包含 {'、'.join(keys)}。")
        sections = sections if isinstance(sections, dict) else {}
    owners = set()
    texts = []
    for p in points:
        if not isinstance(p, dict) or p.get("主述") not in keys or not isinstance(p.get("内容"), str) \
                or not 4 <= len(p["内容"]) <= 60:
            errs.append(f"要点格式无效：{str(p)[:80]}")
            continue
        p["指回"] = [k for k in p.get("指回") or [] if k in keys and k != p["主述"]]
        owners.add(p["主述"])
        texts.append(p["内容"])
    missing = [k for k in keys if k not in owners]
    if points and missing:
        errs.append(f"小节 {'、'.join(missing)} 没有主述任何要点。")
    for key, row in sections.items():
        expand = (row or {}).get("须展开") if isinstance(row, dict) else None
        if not isinstance(expand, list) or not 2 <= len(expand) <= 4 or \
                any(not isinstance(x, str) or not 4 <= len(x) <= 50 for x in expand):
            errs.append(f"{key} 的须展开须为 2 至 4 条、每条不超过 40 字。")
            continue
        row["不写"] = [x for x in row.get("不写") or [] if isinstance(x, str)][:3]
        texts.extend(expand)
    flat = re.sub(r"\s", "", brief)
    for t in texts:
        for n in NUMBER.findall(t):
            if re.sub(r"\s", "", n) not in flat:
                errs.append(f"数字「{n}」不在交底中：{t}")
    return errs


def division(plan: dict, key: str, headings: dict[str, str]) -> str:
    own = [p for p in plan["要点"] if p["主述"] == key]
    others = [p for p in plan["要点"] if p["主述"] != key]
    row = plan["各节"][key]
    lines = ["本节主述（须完整展开）："] + [f"- {p['id']} {p['内容']}" for p in own]
    lines += ["本节须展开到可执行程度："] + [f"- {x}" for x in row["须展开"]]
    if others:
        lines += ["以下要点由其他小节主述，本节需要时最多一句指回，不展开："]
        lines += [f"- {p['id']} {p['内容']}（{p['主述']}《{headings[p['主述']]}》）" for p in others]
    if row.get("不写"):
        lines += ["本节不写：" + "；".join(row["不写"])]
    return "\n".join(lines)


def units_of(plan: dict, key: str) -> list[dict]:
    rows = (plan.get("单元") or {}).get(key) or []
    return rows if len(rows) > 1 else []


def card(key: str, heading: str, body: str, plan: dict) -> dict:
    paras = [p.strip() for p in body.split("\n\n") if p.strip() and not p.startswith(("#", "|", "["))]
    lead = paras[0] if paras else ""
    lead = lead if len(lead) <= 160 else lead[:160] + "……"
    numbers = list(dict.fromkeys(re.sub(r"\s", "", n) for n in NUMBER.findall(body)))[:12]
    owned = [p["id"] + " " + p["内容"] for p in plan["要点"] if p["主述"] == key]
    tables = re.findall(r"\[TABLE:\s*([^\]]+)\]", body)
    return {"小节": key, "标题": heading, "判断": lead, "数字口径": numbers, "已主述": owned, "表": tables}


def board_text(cards: list[dict]) -> str:
    out = []
    for c in cards:
        out.append(f"{c['小节']}《{c['标题']}》已定稿。判断：{c['判断']}\n"
                   f"已完整展开：{'；'.join(c['已主述']) or '—'}。"
                   f"已用口径：{'、'.join(c['数字口径']) or '—'}。表：{'、'.join(c['表']) or '—'}。")
    return "\n".join(out)


def balance(raw: str) -> str:
    """Drop closing brackets that do not match, append missing ones (outside strings only)."""
    out, stack, in_str, esc = [], [], False, False
    pairs = {"}": "{", "]": "["}
    for ch in raw:
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack or stack[-1] != pairs[ch]:
                continue
            stack.pop()
        out.append(ch)
    out.extend("}" if c == "{" else "]" for c in reversed(stack))
    return "".join(out)


def load_json(text: str) -> dict:
    raw = text[text.find("{"):text.rfind("}") + 1]
    raw = re.sub(r",\s*([}\]])", r"\1", raw)
    try:
        return json.loads(raw)
    except ValueError:
        return json.loads(balance(raw))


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
