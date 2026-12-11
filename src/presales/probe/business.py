"""任务看板的五步业务树，从运行树和本轮冻结的输入构建。原始执行记录仍可独立回放。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from presales import flow_projection
from presales.domain.scenario import FINANCIAL_UNITS
from presales.flowtree import core
from presales.storage.files import read_json


def _input_node(key: str, label: str, status: str, text: str, **meta: Any) -> core.Node:
    return core.declare(key, label, parent="intake", status=status,
                        message=core.message(key, text), meta=meta)["node"]  # fmt: skip


def _web_input(intake: Mapping[str, Any], *, ready: bool) -> core.Node:
    # 老整理单还有测算参数（2026-12 起测算参数改由测算取参代理在大纲后取），回放照旧显示
    params = (intake.get("draft") or {}).get("financial", {})
    cited = [name for name, p in params.items() if p.get("origin") == "联网检索"]
    estimated = [name for name, p in params.items() if p.get("origin") == "估算"]
    references = intake.get("financial_references") or []
    parameters = [
        {
            "name": name,
            "value": p.get("value"),
            "unit": FINANCIAL_UNITS.get(name, ""),
            "origin": p.get("origin", "资料"),
            "status": p.get("status"),
            "sources": p.get("sources", []),
            "references": p.get("references", []),
        }
        for name, p in params.items()
        if p.get("value") is not None
    ]
    outcome = intake.get("parameter_search")
    statuses = {
        "unneeded": ("skipped", "资料已有资源清单，无需补充"),
        "offline": ("skipped", "模拟或录制回放，跳过联网"),
        "unconfigured": ("skipped", "联网补充服务未配置"),
        "failed": ("failed", "联网补充失败"),
        "searched": ("done", "已检索，未取得可用的资源清单"),
    }
    status, text = statuses.get(outcome or "", ("skipped", "历史整理单未记录检索过程"))
    if cited or estimated:
        status = "done"
        parts = [f"公开来源 {len(cited)} 项"] if cited else []
        if estimated:
            parts.append(f"经验估算 {len(estimated)} 项")
        text = " · ".join(parts)
    rows = (intake.get("draft") or {}).get("resources") or []
    if found := [r for r in rows if r.get("origin") in ("联网检索", "估算")]:
        status = "done"
        text = (text + " · " if cited or estimated else "") + f"补资源 {len(found)} 项"
    if references:
        text += f" · 附公开参考 {len(references)} 条"
        if status == "skipped":
            status = "done"
    status_label = (
        "无记录" if ready and outcome is None and not (cited or estimated or references) else None
    )
    if not ready:
        status, text, references = "declared", "等待资料整理", []
        if intake.get("searching"):
            status = "failed" if intake["status"] == "failed" else "running"
            text = "补充资源清单"
    return _input_node(
        "web",
        "联网补充",
        status,
        text,
        parameters=parameters if ready else [],
        references=references,
        statusLabel=status_label,
    )


def input_nodes(intake: Mapping[str, Any] | None) -> list[core.Node]:
    """建运行前用当前整理单；建运行后只用随运行归档的那份。"""
    if intake is None:
        nodes = [
            _input_node("input", "用户资料整理", "skipped", "直接使用场景配置"),
            _input_node("web", "联网补充", "skipped", "场景配置直接开写，跳过联网"),
            _input_node(
                "brief", "汇总交底", "done", "采用场景配置中的交底", outputLabel="场景交底"
            ),
        ]
    else:
        phase = intake["status"]
        ready = phase in ("drafted", "confirmed")
        applied = phase == "confirmed" or intake.get("run_prepared")
        count = len(intake.get("blocks", []))
        files = len(intake.get("files", []))
        source = f"{files} 个附件 · {count} 段原文" if files else f"文本输入 · {count} 段原文"
        mode = "自动采用" if intake.get("auto_adopted") else "已确认"
        input_status = {"drafting": "running", "failed": "failed"}.get(phase, "declared")
        nodes = [
            _input_node(
                "input",
                "用户资料整理",
                "done" if ready or intake.get("searching") else input_status,
                source,
            ),
            _web_input(intake, ready=ready),
            _input_node(
                "brief",
                "汇总交底",
                "done" if applied else "planned",
                f"{mode}，交底已归档"
                if applied
                else "已生成交底，等待开写"
                if ready
                else "等待资料整理",
            ),
        ]
    if intake and intake.get("draft"):
        nodes[0].setdefault("meta", {})["outputLabel"] = "资料整理稿"
        if nodes[2]["status"] == "done":
            nodes[2].setdefault("meta", {})["outputLabel"] = "汇总交底"
    if nodes[1]["status"] == "done":
        nodes[1]["meta"]["outputLabel"] = "检索结果"
    steps = (intake or {}).get("steps") or {}
    for order, node in enumerate(nodes):
        node["order"] = order
        times = steps.get(node["id"]) or {}
        if times.get("started"):
            node.setdefault("meta", {}).update(_timing(times))
    return nodes


def _timing(times: Mapping[str, str]) -> dict[str, Any]:
    """整理步骤的开始、结束时间 → 卡片悬停的用时。"""
    started, finished = times.get("started", ""), times.get("finished", "")
    elapsed = None
    if started and finished:
        delta = datetime.fromisoformat(finished) - datetime.fromisoformat(started)
        elapsed = max(0, round(delta.total_seconds()))
    return {"started": started, "finished": finished, "elapsed_s": elapsed}


def intake_moments(intake: Mapping[str, Any]) -> list[tuple[str, str, dict[str, Any]]]:
    """按整理单记下的步骤时间，还原整理阶段的几个时刻：(时间, 说明, 当时的整理单)。

    回放用它代替"载入归档资料"开场：用户资料整理、联网检索、汇总交底按真实时间依次出现。
    老整理单没有步骤时间，返回空列表。
    """
    steps = intake.get("steps") or {}
    first = (steps.get("input") or {}).get("started")
    if not first:
        return []
    base = {k: v for k, v in intake.items() if k != "steps"}
    moments: list[tuple[str, str, dict[str, Any]]] = []

    def at(when: str, label: str, **state: Any) -> None:
        done = {n: t for n, t in steps.items() if any(v and v <= when for v in t.values())}
        clipped = {n: {k: v for k, v in t.items() if v and v <= when} for n, t in done.items()}
        moments.append((when, label, {**base, **state, "steps": clipped}))

    at(first, "整理客户资料", status="drafting", searching=False, draft=None)
    web = steps.get("web") or {}
    if web.get("started"):
        at(web["started"], "联网检索缺失参数", status="drafting", searching=True, draft=None)
    brief = steps.get("brief") or {}
    if brief.get("started"):
        at(brief["started"], "合并成交底", status="drafted", run_prepared=False, auto_adopted=False)
    if brief.get("finished"):
        at(brief["finished"], "交底已归档", status="confirmed")
    return moments


def _progress(nodes: list[core.Node]) -> str:
    states = {n["status"] for n in nodes}
    for priority in ("failed", "returned", "running"):
        if priority in states:
            return priority
    if states and states <= set(core.FINISHED):
        return "skipped" if states == {"skipped"} else "done"
    return "running" if states & set(core.FINISHED) else "declared"


def _canvas_plan(nodes: Mapping[str, core.Node]) -> dict[str, Any]:
    """声明内容与相对位置，字号、像素尺寸和视口行为由画布统一决定。"""
    batches = sorted(
        (n for n in nodes.values() if n["parent"] == "writing" and n["id"] != "figures"),
        key=lambda n: (n["order"], n["id"]),
    )
    return {
        "schema": "canvas/1",
        "stages": {
            "intake": {"mode": "merge", "items": ["input", "brief", "web"]},
            "plan": {"mode": "stack", "items": ["plan", "allocation"]},
            "writing": {
                "mode": "lanes",
                "items": [n["id"] for n in batches],
                "reserve": 2,
                "footer": "figures",
            },
            "quality": {"mode": "summary", "items": ["gates" if "gates" in nodes else "quality"]},
            "word": {"mode": "summary", "items": ["word"]},
        },
        # 卡片怎么显示也由探针给出：正面放状态、当前稿、摘要、产出；悬停只放执行摘要
        "card": {
            "face": ["status", "attempt", "excerpt", "output"],
            "hover": ["status", "elapsed", "drafts", "check", "cost"],
            "history": "cycle-left",
        },
    }


def business_tree(state: core.State, inputs: list[core.Node]) -> core.State:
    """将可下载、章节退改等真实事件映射到对用户可见的环节。"""
    raw = state["nodes"]
    # 动态节点用原来的稳定 id，重新归属后仍可追到具体小节、图位和检查结果。
    nodes = {
        k: dict(n) for k, n in raw.items() if k not in {"write", "publish", "diagnose", "finish"}
    }
    nodes.update({n["id"]: n for n in inputs})
    roots = [
        ("intake", "消化素材"),
        ("plan", "统稿规划"),
        ("writing", "写作"),
        ("quality", "质量闸"),
        ("word", "生成 Word"),
    ]
    for order, (key, label) in enumerate(roots):
        original = raw.get(key, {})
        nodes[key] = {
            **core.declare(key, label, kind="stage", order=order)["node"],
            **{f: original[f] for f in ("attempt", "status", "message") if f in original},
        }
    for key, parent, label in (
        ("material", "plan", "召回写法样板"),
        ("library", "plan", "整理写作要求"),
        ("figures", "writing", "配图"),
        ("fig:calc", "quality", "生成测算图"),
        ("gates", "quality", "章节检查"),
        ("checks", "quality", "收尾检查"),
        ("release", "word", "出件记录"),
    ):
        if key in nodes:
            nodes[key].update(parent=parent, label=label)
    if "figures" in nodes:
        nodes["figures"]["order"] = 100
    nodes["intake"].pop("message", None)
    if nodes["plan"]["status"] == "declared":
        prep = [raw[k] for k in ("material", "library") if k in raw]
        if raw["write"]["status"] == "failed":
            nodes["plan"]["status"] = "failed"
        elif any(n["status"] in (*core.LIVE, "done") for n in prep):
            nodes["plan"]["status"] = "running"
    # 测算图、章节闸、收尾检查同在 publish；检查过完才能产出 Word。
    checks = [nodes[k] for k in ("fig:calc", "gates", "checks") if k in nodes]
    checked = raw.get("checks", {}).get("status") == "done"
    nodes["quality"]["status"] = _progress(checks)
    if not checks:
        nodes["quality"]["meta"] = {"statusLabel": "无记录"}
        nodes["quality"]["message"] = core.message("quality.legacy", "本轮未单独记录质量闸")
    elif raw["publish"]["status"] == "failed" and not checked:
        nodes["quality"]["status"] = "failed"
    if checked:
        nodes["quality"]["status"] = "done"
    for key in ("fig:technical", "fig:inline", "figures"):
        if key in nodes:
            _settle_by_children(nodes, key)
    # 出件的内部步骤（p3、stage-only…）不上看板，只把进度折进“出件记录”一句话
    steps = [nodes.pop(k) for k in list(nodes) if k.startswith("step:")]
    if steps and "release" in nodes:
        finished = sum(1 for n in steps if n["status"] in core.FINISHED)
        nodes["release"]["message"] = core.message(
            "release.steps", f"出件步骤 {finished}/{len(steps)}"
        )
    if raw["word"]["status"] != "done":
        release = raw.get("release", {}).get("status", "declared")
        if release != "declared":
            nodes["word"]["status"] = "running" if release in core.FINISHED else release
        if raw["publish"]["status"] == "failed" and nodes["quality"]["status"] == "done":
            nodes["word"]["status"] = "failed"
    if (
        nodes["writing"]["status"] == "declared"
        and raw.get("figures", {}).get("status") in core.LIVE
    ):
        nodes["writing"]["status"] = "running"
    if raw["write"]["status"] == "failed" and nodes["plan"]["status"] in core.FINISHED:
        nodes["writing"]["status"] = "failed"
    waves = [n for n in raw.values() if n["parent"] == "writing"]
    sections = sum(1 for n in raw.values() if n["id"].startswith("sec:"))
    allocation_text = f"{len(waves)} 批 · {sections} 个小节" if waves else "等待规划分工"
    nodes["allocation"] = core.declare(
        "allocation",
        "写作分工",
        parent="plan",
        order=2,
        status="done" if waves else "declared",
        message=core.message("allocation.summary", allocation_text),
    )["node"]
    edges = [core.edge(a[0], b[0])["edge"] for a, b in zip(roots, roots[1:], strict=False)]
    edges.extend(
        core.edge(source, target)["edge"]
        for source, target in (
            ("input", "brief"),
            ("web", "brief"),
            ("plan", "allocation"),
        )
    )
    edges.extend(
        e
        for e in state["edges"].values()
        if e["source"].startswith("wave:") and e["target"].startswith("wave:")
    )
    return {
        **state,
        "nodes": nodes,
        "edges": {e["id"]: e for e in edges},
        "canvas": _canvas_plan(nodes),
    }


def _settle_by_children(nodes: dict[str, Any], key: str) -> None:
    """配图这类容器：图都出完就算完成，用时取第一张开始到最后一张结束。

    原始树要等整个写作阶段收尾才把容器收为完成，看板上会一直“进行中”，用时也被拉长到
    整个阶段（实跑：3 张技术图 45 秒出完，配图卡却显示 521 秒）。
    """
    kids = [n for n in nodes.values() if n.get("parent") == key]
    if not kids or any(n["status"] not in core.FINISHED for n in kids):
        return
    starts = [m["started"] for n in kids if (m := n.get("meta") or {}).get("started")]
    ends = [m["finished"] for n in kids if (m := n.get("meta") or {}).get("finished")]
    node = nodes[key] = {**nodes[key], "meta": dict(nodes[key].get("meta") or {})}
    if node["status"] not in core.FINISHED and node["status"] != "failed":
        node["status"] = "done"
    if starts and ends:
        start, end = min(starts), max(ends)
        elapsed = flow_projection._seconds(start, end)
        node["meta"].update(started=start, finished=end, elapsed_s=elapsed)


def intake_canvas(inputs: list[core.Node]) -> core.State:
    """在创建 run 之前就按同一套业务声明呈现待运行阶段。"""
    baseline, _ = core.apply(core.empty(), flow_projection.baseline())
    tree = business_tree(baseline, inputs)
    tree["nodes"]["intake"]["status"] = _progress(inputs)
    return tree


class BusinessView:
    """一个订阅的业务投影，沿用执行树的 seq、断线快照和增量协议。"""

    def __init__(self, run_dir: Path) -> None:
        archived = run_dir / "input/intake.json"
        self.inputs = input_nodes(read_json(archived) if archived.is_file() else None)
        self.refs = run_dir / "workspace/logs/web-refs.json"
        self.outline_search: str | None = None
        status_file = run_dir / "status.json"
        self.job = read_json(status_file) if status_file.is_file() else {}
        self.raw = core.Replica()
        self.previous: core.State | None = None

    def _outline_search(self, state: core.State) -> str:
        """大纲后的公开参考单独显示，保留整理阶段的归档状态和结果。"""
        if self.outline_search is None and self.refs.is_file():
            saved = read_json(self.refs)
            count, ideas = len(saved.get("参考") or []), len(saved.get("建议测算项") or [])
            self.outline_search = f"已检索 · 采用公开参考 {count} 条"
            if ideas:
                self.outline_search += f" · 建议测算项 {ideas} 个"
        if self.outline_search is not None:
            return self.outline_search
        finished = self.job.get("status") in ("delivered", "failed", "budget_halted")
        writing = state["nodes"]["writing"]["status"]
        if not (finished or state["status"] in ("done", "failed") or writing != "declared"):
            return "待检索 · 大纲定下后按测算缺口和客户要求查找公开参考"
        if self.job.get("replay") is not None:
            return "已跳过 · 录制回放"
        if self.job and (self.job.get("writer") != "doubao" or not self.job.get("web_refs", True)):
            return "已跳过 · 本轮未启用公开参考检索"
        return "已跳过 · 本轮未归档公开参考检索结果"

    def render(self, envelope: dict[str, Any]) -> dict[str, Any]:
        """将执行快照或增量转换为同序号的业务快照或增量。"""
        if self.raw.receive(envelope) != "applied" or self.raw.state is None:
            raise core.FlowError("执行业务树的事件序号不连续")
        tree = business_tree(self.raw.state, self.inputs)
        web = tree["nodes"]["web"]
        tree["nodes"]["web"] = {
            **web,
            "meta": {**web.get("meta", {}), "outlineSearch": self._outline_search(self.raw.state)},
        }
        if self.previous is None or envelope["event"]["type"] == "STATE_SNAPSHOT":
            event = {"type": "STATE_SNAPSHOT", "snapshot": tree}
        else:
            event = {
                "type": "STATE_DELTA",
                "base": self.previous["version"],
                "delta": core.diff(self.previous, tree),
            }
        self.previous = tree
        return {**envelope, "event": event}
