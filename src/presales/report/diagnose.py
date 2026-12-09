"""运行诊断：从一轮运行的日志汇总稿次、退改原因、发布闸提示、体量对照、上下文账本、重复率。

它衡量流程健康度，与成稿评分分开：退改多的一轮不一定是坏稿，反过来也一样。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from presales.domain import repetition as _repetition
from presales.runtime.sessions import Ledger

DEFAULT_SHINGLE = 12

REJECT_TAGS = (
    ("开篇必须", "标题格式"),
    ("正文太短", "篇幅下限"),
    ("篇幅建议", "篇幅建议"),
    ("缺少必需的决策表", "缺表"),
    ("需要插图", "缺图"),
    ("文档部件自指", "自指"),
    ("口语对仗与俗语", "口语俗语"),
    ("口语设问", "口语设问"),
    ("比喻性名词", "比喻词"),
    ("程度与语气词", "语气词"),
    ("叙事化框架", "叙事词"),
    ("颗粒度", "颗粒度"),
)


def _tags(problem: str) -> list[str]:
    found = [tag for key, tag in REJECT_TAGS if key in problem]
    return found or ["其他：" + problem.strip().splitlines()[0][:60]]


def sections(logs: Path) -> list[dict]:
    """逐节汇总：稿数、退改原因计数、定点修订次数、单元数、目标与实写字数。"""
    rows = {}
    for file in sorted(logs.glob("section-*-attempt-*.json")):
        match = re.match(r"section-(\d+)-attempt-(\d+)", file.stem)
        if match is None:
            continue
        key, attempt = match.groups()
        data = json.loads(file.read_text())
        row = rows.setdefault(
            key,
            {
                "section": key,
                "attempts": 0,
                "rejections": Counter(),
                "passed": False,
                "partial": 0,
                "units": len(data.get("units") or []),
                "target": data.get("target"),
            },
        )
        if data.get("rewrote") and data["rewrote"] != ["整节"]:
            row["partial"] += 1
        if data.get("han") is not None:
            row["han"] = data["han"]
        for tag, _ in [(t, 0) for t in _tags(data["advice"])] if data.get("advice") else []:
            row["rejections"][tag] += 1
        row["attempts"] = max(row["attempts"], int(attempt))
        for problem in data.get("problems", []):
            row["rejections"].update(_tags(problem))
        if not data.get("problems"):
            row["passed"] = True
    return [{**r, "rejections": dict(r["rejections"])} for r in rows.values()]


def gate_warnings(logs: Path) -> dict[str, list[str]]:
    """发布各阶段的提示级与阻断级命中。"""
    out = {}
    for file in sorted(logs.glob("harness_run.py-run-p*.txt")) + sorted(
        logs.glob("release.py-*.txt")
    ):
        hits = [
            ln.strip()
            for ln in file.read_text().splitlines()
            if re.match(r"\s*(⚠️|❌)\s+\S", ln) and "exit=" in ln
        ]
        if hits:
            out[file.stem] = hits
    return out


def scale(logs: Path) -> dict | None:
    """Parse the anchor ruler printed by the p5 acceptance step."""
    file = logs / "harness_run.py-run-p5.txt"
    if not file.is_file():
        return None
    text = file.read_text()
    if "锚点标尺" not in text:
        return None
    block = text.split("锚点标尺", 1)[1]
    header = next((ln for ln in block.splitlines() if ln.startswith("指标")), "")
    anchors = re.findall(r"(\S+?)\((决策型|实施型)\)", header)
    metrics = {}
    for ln in block.splitlines():
        parts = re.split(r"\s{2,}", ln.strip())
        if len(parts) >= 4 and parts[0] in (
            "正文汉字",
            "段:图:表",
            "视觉密度",
            "段长中位",
            "零图节占比",
        ):
            metrics[parts[0]] = {
                "实测": parts[1],
                "锚点": parts[2 : 2 + len(anchors)],
                "判定": parts[2 + len(anchors)] if len(parts) > 2 + len(anchors) else "",
            }
    reached = re.search(r"达标 (\d+)/(\d+)", block)
    return {
        "anchors": [f"{a}（{t}）" for a, t in anchors],
        "metrics": metrics,
        "reached": reached.group(0) if reached else "",
    }


def ratio(scale_info: dict | None) -> dict:
    """实测 / 决策型锚点 for 正文汉字 and 段图表, used as score evidence."""
    if not scale_info:
        return {}

    def num(text: str) -> float:
        return float(text.replace(",", ""))

    out = {}
    m = scale_info["metrics"]
    if "正文汉字" in m:
        out["正文汉字"] = num(m["正文汉字"]["实测"]) / num(m["正文汉字"]["锚点"][0])
    if "段:图:表" in m:
        mine = [num(x) for x in m["段:图:表"]["实测"].split(":")]
        ref = [num(x) for x in m["段:图:表"]["锚点"][0].split(":")]
        for name, a, b in zip(("段", "图", "表"), mine, ref, strict=False):
            out[name] = a / b if b else 0
    return out


def repetition(logs: Path, shingle: int = DEFAULT_SHINGLE) -> dict | None:
    """跨节重复率（计算已迁到 presales.domain.repetition）。"""
    bodies = {
        f.stem[-2:]: json.loads(f.read_text())["body"]
        for f in sorted(logs.glob("section-[0-9][0-9].json"))
    }
    result = _repetition.measure(bodies, shingle)
    return {"ratio": result.ratio, "examples": result.examples} if result else None


def ledger(logs: Path) -> dict | None:
    """Context ledger written by materials.context (P0)."""
    path = logs / "context-ledger.jsonl"
    if not path.is_file():
        return None
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    roles = {}
    for r in rows:
        t = r.get("tokens") or {}
        agg = roles.setdefault(
            r["role"], {"calls": 0, "input": 0, "cache_read": 0, "output": 0, "sessions": set()}
        )
        agg["calls"] += 1
        for k in ("input", "cache_read", "output"):
            agg[k] += t.get(k, 0)
        if r.get("session"):
            agg["sessions"].add(r["session"])
    slots = Counter()
    writer = [r for r in rows if r["role"] == "writer"]
    for r in writer:
        slots.update({k: v for k, v in r.get("slots", {}).items() if isinstance(v, int)})
    first = [r for r in writer if not r.get("continued")]
    return {
        "roles": {k: {**v, "sessions": len(v["sessions"])} for k, v in roles.items()},
        "writer_slot_avg_chars": {k: round(v / len(writer)) for k, v in slots.most_common()}
        if writer
        else {},
        "writer_first_call_input": round(
            sum((r["tokens"]["input"] + r["tokens"]["cache_read"]) for r in first) / len(first)
        )
        if first
        else 0,
        "writer_continued_calls": len(writer) - len(first),
        "truncated": [
            r["call"] for r in rows if any(k.endswith("·截断") for k in r.get("slots", {}))
        ],
        "tool_calls_in_writer": [r["call"] for r in writer if r.get("tools")],
    }


def _read(path: Path) -> Any:
    return json.loads(path.read_text()) if path.is_file() else None


def calc_and_tier(root: Path) -> dict[str, Any]:
    """积累数据（重构计划 3.5）：AI 选的测算项与理由、计入、缺参、三个档位、下限实测、费用。"""
    work = root / "workspace"
    status = json.loads((root / "status.json").read_text())
    outline = _read(work / "logs/outline.json") or {}
    config = _read(work / "project/配置/项目配置.json") or {}
    return {
        "tiers": {k: status.get(k) for k in ("tier", "tier_planned", "tier_delivered")},
        "chosen": outline.get("测算项") or [],
        "calc": config.get("测算"),
        "minimums": _read(work / "logs/minimums.json"),
        "spent": Ledger(work).spent(),
    }


def collect(root: Path, shingle: int = DEFAULT_SHINGLE) -> dict[str, Any]:
    """收集一轮运行的全部诊断数据。"""
    work = root / "workspace"
    logs = work / "logs"
    status = json.loads((root / "status.json").read_text())
    hooks = work / "native-hooks.jsonl"
    hook_rows = (
        [json.loads(ln) for ln in hooks.read_text().splitlines() if ln.strip()]
        if hooks.is_file()
        else []
    )
    hook_blocks = [h for h in hook_rows if h.get("hook") and h.get("status") not in (0, None)]
    events = status.get("events", [])
    info = scale(logs)
    ratio_info = ratio(info)
    target = status.get("length")
    if target and info and "正文汉字" in info["metrics"]:
        actual = float(info["metrics"]["正文汉字"]["实测"].replace(",", ""))
        ratio_info["篇幅目标"] = actual / target
    return {
        "length_target": target,
        "id": status["id"],
        "status": status["status"],
        "started": events[0]["time"] if events else "",
        "finished": events[-1]["time"] if events else "",
        "sections": sections(logs),
        "gate_warnings": gate_warnings(logs),
        "hook_records": len(hook_rows),
        "hook_blocks": len(hook_blocks),
        "scale": info,
        "scale_ratio": ratio_info,
        "ledger": ledger(logs),
        "lessons_injected": json.loads((logs / "lessons-injected.json").read_text())["keys"]
        if (logs / "lessons-injected.json").is_file()
        else [],
        "repetition": repetition(logs, shingle),
        "auto_fixes": [e["message"] for e in events if e.get("label") == "自动修订"],
        "calc_and_tier": calc_and_tier(root),
    }


def evidence_lines(diag: dict) -> list[str]:
    """Plain-language facts about scale that the scorer may cite."""
    lines = []
    info = diag.get("scale")
    if info:
        for name, row in info["metrics"].items():
            lines.append(
                f"体量对照：{name} 实测 {row['实测']}，认可稿锚点 {' / '.join(row['锚点'])}"
                f"（{' / '.join(info['anchors'])}），判定 {row['判定'] or '—'}。"
            )
        r = dict(diag["scale_ratio"])
        if diag.get("length_target") and "篇幅目标" in r:
            lines.append(
                f"篇幅目标：用户选定约 {diag['length_target']:,} 字，"
                f"实测正文达成 {r.pop('篇幅目标'):.0%}。"
            )
        r.pop("篇幅目标", None)
        if r:
            lines.append(
                "体量比例：相对决策型认可稿，"
                + "，".join(f"{k} {v:.0%}" for k, v in r.items())
                + "。"
            )
    return lines


def _unreviewed(ids: list[str]) -> list[str]:
    """计入的建议项里，出自“未经业务审”目录的那些（名称）。"""
    from presales.scenario import calc_catalog

    catalogs = calc_catalog.load()
    marked = {c["名称"] for c in catalogs if c.get("未经业务审")}
    found = calc_catalog.entries(catalogs)
    return [found[i]["条目"]["名称"] for i in ids if i in found and found[i]["目录"] in marked]


def _calc_lines(info: dict | None) -> list[str]:
    """“测算与档位”一节：以后收紧哪条规则，看这些积累下来的数据决定。"""
    if not info:
        return []
    tiers = info["tiers"]
    lines = ["", "## 测算与档位", "",
             f"- 档位：请求 {tiers.get('tier') or '—'}，规划 {tiers.get('tier_planned') or '—'}，"
             f"交付 {tiers.get('tier_delivered') or '—'}。",
             f"- 费用（按单价估）：{info['spent']:.2f} 元。"]  # fmt: skip
    chosen = [f"{r.get('项')}（{r.get('判断')}：{r.get('理由') or '—'}）" for r in info["chosen"]]
    if chosen:
        lines.append("- AI 选项：" + "；".join(chosen))
    calc = info["calc"]
    if calc:
        lines.append("- 计入：" + ("、".join(r["名称"] for r in calc.get("计入") or []) or "无")
                     + f"；完整 {'是' if calc.get('完整') else '否'}。")  # fmt: skip
        lines += [f"- 未计入：{r['名称']}，{r['原因']}" for r in calc.get("未计入") or []]
        lines += [f"- 缺参数：{r['标签']}，{r['原因']}" for r in calc.get("待补") or []]
        lines += [f"- 重复剔除：{r['名称']}，{r['原因']}" for r in calc.get("重复剔除") or []]
        unreviewed = _unreviewed(calc.get("建议项") or [])
        if unreviewed:
            lines.append(
                f"- 未经业务审：{'、'.join(unreviewed)}（售电初稿项，业务方审定前照常试算）"
            )
        for key in ("测算期", "折现率"):
            if isinstance(calc.get(key), dict):
                lines.append(f"- {key}：{calc[key]['取值']}（{calc[key]['出处'][:40]}）")
    measured = info["minimums"]
    if measured:
        text = (
            f"- 写作后估算正文 {measured.get('写作后估算')} 字（下限 {measured.get('正文字下限')}）"
        )
        if measured.get("补写"):
            text += f"，补写 {len(measured['补写'])} 节后约 {measured.get('补写后估算')} 字"
        lines.append(text)
        word = measured.get("暂存Word")
        if word:
            got = word["实测"]
            gaps = "、".join(f"{g['项']} {g['实测']}/{g['下限']}" for g in word["缺口"]) or "无"
            lines.append(f"- 暂存 Word 实测：正文 {got['chars']} 字、"
                         f"{'页数未核实' if got['pages'] is None else str(got['pages']) + ' 页'}、"
                         f"有效图 {got['images']} 张；缺口：{gaps}。")  # fmt: skip
    return lines


def render(diag: dict) -> str:
    """把诊断数据写成 Markdown 报告。"""
    total = sum(s["attempts"] for s in diag["sections"])
    first = sum(1 for s in diag["sections"] if s["attempts"] == 1 and s["passed"])
    reasons = Counter()
    for s in diag["sections"]:
        reasons.update(s["rejections"])
    lines = [
        f"# 运行诊断 {diag['id']}",
        "",
        f"状态 {diag['status']}，{diag['started']} 至 {diag['finished']}。",
        f"写作 {len(diag['sections'])} 节共 {total} 稿，首稿通过 {first} 节。"
        f"Hook 记录 {diag['hook_records']} 条，拦截 {diag['hook_blocks']} 次。",
        "",
    ]
    lines += [
        "## 逐节稿次",
        "",
        "| 小节 | 单元 | 目标字数 | 实写 | 稿数 | 定点修订 | 退改与建议 |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for s in diag["sections"]:
        why = "，".join(f"{k}×{v}" for k, v in s["rejections"].items()) or "—"
        got = s.get("han")
        done = f"{got}（{got / s['target']:.0%}）" if got and s.get("target") else (got or "—")
        lines.append(
            f"| {s['section']} | {s.get('units') or 1} | {s.get('target') or '—'} | {done} | "
            f"{s['attempts']} | {s.get('partial', 0)} | {why} |"
        )
    if reasons:
        lines += [
            "",
            "退改原因合计：" + "，".join(f"{k} {v}" for k, v in reasons.most_common()) + "。",
        ]
    if diag.get("lessons_injected"):
        lines += ["", "注入的往次经验：" + "、".join(diag["lessons_injected"]) + "。"]
    rep = diag.get("repetition")
    if rep:
        lines += [
            "",
            f"跨节重复率（12 字片段出现在两节及以上的占比）：{rep['ratio']:.1%}。"
            + ("三节以上共用片段：" + "；".join(rep["examples"]) + "。" if rep["examples"] else ""),
        ]
    if diag["auto_fixes"]:
        lines += ["", "## 本地自动修订", "", *[f"- {m}" for m in diag["auto_fixes"]]]
    led = diag.get("ledger")
    if led:
        lines += [
            "",
            "## 上下文账本",
            "",
            "| 角色 | 调用 | 会话 | 新输入 token | 缓存读 token | 输出 token |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for role, v in led["roles"].items():
            lines.append(
                f"| {role} | {v['calls']} | {v['sessions']} | {v['input']:,} | "
                f"{v['cache_read']:,} | {v['output']:,} |"
            )
        lines += [
            "",
            f"写作会话首条消息平均上下文 {led['writer_first_call_input']:,} token；"
            f"会话内续写 {led['writer_continued_calls']} 次。",
            "写作消息各槽位平均字符："
            + "，".join(f"{k} {v}" for k, v in led["writer_slot_avg_chars"].items())
            + "。",
        ]
        if led["truncated"]:
            lines.append("超预算截断：" + "、".join(led["truncated"]) + "。")
        if led["tool_calls_in_writer"]:
            lines.append("写作会话出现工具调用：" + "、".join(led["tool_calls_in_writer"]) + "。")
    lines += _calc_lines(diag.get("calc_and_tier"))
    lines += ["", "## 发布闸提示", ""]
    for stage, hits in diag["gate_warnings"].items():
        lines.append(
            f"- {stage}：" + "；".join(h.replace("⚠️", "").replace("❌", "").strip() for h in hits)
        )
    if diag["scale"]:
        lines += ["", "## 体量对照", "", *[f"- {x}" for x in evidence_lines(diag)]]
    return "\n".join(lines) + "\n"


def write(root: Path, shingle: int = DEFAULT_SHINGLE) -> Path:
    """生成 诊断/诊断.json 与 诊断/运行诊断.md，返回报告路径。"""
    diag = collect(root, shingle)
    out = root / "诊断"
    out.mkdir(exist_ok=True)
    (out / "诊断.json").write_text(json.dumps(diag, ensure_ascii=False, indent=1))
    report = out / "运行诊断.md"
    report.write_text(render(diag))
    return report
