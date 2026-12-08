"""售前 harness → 容器树的投影（本项目的适配层）。

harness 照常发它的结构化事件（见 domain/run_events.py）；每条事件先按序记进 flow_sources，
再由 ``project`` 翻译成改树操作。树完全由来源事件推导，可以从头重建。前端只渲染树，不认识业务。

结构的三层来源：

- 大容器（harness 声明，下面这张注册表）：资料与交底；撰写（取材、统稿规划、写作、配图）；
  出件（测算图、章节闸、留痕与收尾检查、出件步骤）；诊断；“Word 可下载”和“运行完成”两个终态。
- 小容器（运行中由事件长出）：规划后的批次与小节、各类图位、各章闸、出件步骤。
- 运行期变化：状态、稿次、检查结论、尝试次数、复用。

执行生命周期：

- 每个阶段的每次尝试有一个执行者标识（``write#2``）和先后次序（阶段序号, 尝试次数）。
  阶段开始时登记为
  当前持有者，并把上一次尝试遗留的“进行中”节点标为中断；之后过期执行者发来的事件一律拒收。
- 批次以检查点写成为准（``wave.done`` 在检查点保存之后才发）；阶段以 run_stages 的完成记录为准
  （阶段结束事件在记录写入之后才发），阶段结束时把其中没跑到的节点收为“跳过”。
- 续跑时 ``work.planned`` 在确认复用哪些批次之后发出，整体替换写作子树，
  复用的批次与小节显式标“复用”。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from presales import observability
from presales.domain import run_events as ag
from presales.flowtree import core
from presales.flowtree.core import declare, edge, message, note, status
from presales.storage import flow_store

INTAKE, WRITE, MATERIAL, PLAN, WRITING = "intake", "write", "material", "plan", "writing"
LIBRARY = "library"
FIGURES, FIG_TECH, FIG_INLINE = "figures", "fig:technical", "fig:inline"
PUBLISH, CALC, GATES, CHECKS, RELEASE = "publish", "fig:calc", "gates", "checks", "release"
DIAGNOSE, WORD, FINISH = "diagnose", "word", "finish"

STAGES = ("write", "publish", "diagnose")
BASELINE_EVENT = "flow.baseline"

_STEP_NODES = {
    ag.STAGE + "write": WRITE,
    ag.STAGE + "publish": PUBLISH,
    ag.STAGE + "diagnose": DIAGNOSE,
    ag.MATERIAL: MATERIAL,
    ag.PLAN: PLAN,
    "library": LIBRARY,
    "finish": FINISH,
}
_FIGURE_GROUPS = {"technical": FIG_TECH, "inline": FIG_INLINE, "calc": CALC}


def baseline() -> list[core.Op]:
    """建运行时就画出来的大容器和依赖边（全部是“已声明”的空容器）。"""
    return [
        declare(INTAKE, "资料与交底", kind="stage", order=0, status="done",
                message=message("intake.confirmed", "已整理并确认")),
        declare(WRITE, "撰写", kind="stage", order=1, layout="row"),
        declare(LIBRARY, "资料整理", parent=WRITE, order=-1,
                message=message("library.waiting", "列出具体要求；资料多时整理成三层")),
        declare(MATERIAL, "取材", parent=WRITE, order=0),
        declare(PLAN, "统稿规划", parent=WRITE, order=1),
        declare(WRITING, "写作", parent=WRITE, kind="group", order=2, layout="row",
                message=message("writing.waiting", "等规划分工")),
        declare(FIGURES, "配图", parent=WRITE, kind="group", order=3),
        declare(FIG_TECH, "技术图", parent=FIGURES, kind="group", order=0),
        declare(FIG_INLINE, "正文插图", parent=FIGURES, kind="group", order=1,
                message=message("figures.waiting", "等两批正文定稿")),
        declare(PUBLISH, "出件", kind="stage", order=2, layout="row"),
        declare(CALC, "测算图", parent=PUBLISH, kind="group", order=0),
        declare(GATES, "章节闸", parent=PUBLISH, kind="group", order=1),
        declare(CHECKS, "留痕与收尾检查", parent=PUBLISH, order=2),
        declare(RELEASE, "出件步骤", parent=PUBLISH, kind="group", order=3),
        declare(DIAGNOSE, "诊断", kind="stage", order=3),
        declare(WORD, "Word 可下载", order=4),
        declare(FINISH, "运行完成", order=5),
        edge(INTAKE, LIBRARY),
        edge(LIBRARY, MATERIAL),
        edge(MATERIAL, PLAN),
        edge(PLAN, WRITING),
        edge(MATERIAL, FIG_TECH),
        edge(WRITING, FIG_INLINE),
        edge(FIGURES, CALC),
        edge(CALC, GATES),
        edge(GATES, CHECKS),
        edge(CHECKS, RELEASE),
        edge(PUBLISH, WORD),
        edge(PUBLISH, DIAGNOSE),
        edge(DIAGNOSE, FINISH),
    ]  # fmt: skip


def section_id(key: str) -> str:
    """小节容器的稳定 id：模板节号。"""
    return f"sec:{key}"


def wave_id(order: int | str) -> str:
    """批次容器的 id。"""
    return f"wave:{order}"


def figure_id(slot: str) -> str:
    """图位的 id：技术图和测算图是固定节号，正文插图是“节号 + 字母”（绑定定稿正文里的标记顺序）。"""
    return f"img:{slot}"


def _rank(token: str) -> list[int]:
    stage, _, attempt = token.partition("#")
    return [STAGES.index(stage) if stage in STAGES else len(STAGES), int(attempt or 0)]


def grown(waves: Mapping[str, list[str]], headings: Mapping[str, str]) -> core.Op:
    """规划后在“写作”下长出的子树：每批一列，批与批之间一条依赖边。整体替换，算这次尝试的起点。"""
    nodes, edges = [], []
    orders = sorted(waves, key=int)
    for i, order in enumerate(orders):
        nodes.append(declare(wave_id(order), f"第 {order} 批", parent=WRITING, kind="group",
                             order=i, origin="plan", status="planned"))  # fmt: skip
        for j, key in enumerate(waves[order]):
            nodes.append(declare(section_id(key), f"{key} {headings.get(key, '')}".strip(),
                                 parent=wave_id(order), order=j, origin="plan",
                                 status="planned"))  # fmt: skip
        if i:
            edges.append(edge(wave_id(orders[i - 1]), wave_id(order)))
    return core.replace_children(WRITING, nodes, edges, force=True)


# ---- 投影 --------------------------------------------------------------------


def project(state: core.State, event: Mapping[str, Any], writer: str | None) -> list[core.Op]:
    """一条来源事件 → 改树操作（state 是锁内拿到的当前树）。

    Raises:
        flow_store.Rejected: 事件来自已被接管的过期执行者。
    """
    if event.get("name") == BASELINE_EVENT:
        return [] if state["nodes"] else [*baseline(), core.run_status("declared")]
    if not state["nodes"]:
        return []  # 没有基线（建树之前的历史运行）：不半路建树
    ops = _claim(state, event, writer)
    nodes = state["nodes"]
    kind = event.get("type")
    meta = event.get("metadata") or {}
    if kind == "RUN_STARTED":
        ops.append(core.run_status("running"))
    elif kind == "RUN_FINISHED":
        ops += [status(FINISH, "done", message("run.finished", "已完成并归档")),
                core.run_status("done")]  # fmt: skip
    elif kind == "RUN_ERROR" and event.get("code") == "outline_review":
        ops += _outline_review(nodes, str(event.get("message") or ""))
    elif kind == "RUN_ERROR":
        code = event.get("code")
        text = "预算暂停：" if code == "budget" else ""
        msg = message("run.error", (text + str(event.get("message") or ""))[:120], code=code)
        ops += [core.interrupt(msg), core.run_status("failed")]
    elif kind == "STEP_STARTED":
        ops += _started(nodes, str(event.get("stepName") or ""), meta)
    elif kind == "STEP_FINISHED":
        ops += _finished(state, str(event.get("stepName") or ""), meta)
    elif kind == "CUSTOM":
        ops += _custom(nodes, str(event.get("name") or ""), event.get("value") or {})
    if event.get("timestamp"):
        ops += _stamps(nodes, ops, str(event["timestamp"]))
    return ops


def _stamps(nodes: Mapping[str, Any], ops: list[core.Op], at: str) -> list[core.Op]:
    """卡片悬停要的用时：探针读记录时带上记录时间，节点进入进行中记开始，收尾记结束。

    只用当时已读到的记录，回放到哪一帧就显示到哪一帧的用时。
    """
    stamped: list[core.Op] = []
    seen: set[str] = set()
    for op in ops:
        target = op.get("id")
        if op.get("op") != "status" or target not in nodes or target in seen:
            continue
        seen.add(target)
        node, value = nodes[target], op["status"]
        # 退回后重写仍算同一张卡片的用时，不重新计时
        if value == "running" and node["status"] not in ("running", "returned"):
            stamped.append(core.meta(target, {"started": at, "finished": "", "elapsed_s": 0}))
        elif value in core.FINISHED and node["status"] not in core.FINISHED:
            started = (node.get("meta") or {}).get("started")
            elapsed = _seconds(started, at) if started else None
            stamped.append(core.meta(target, {"finished": at, "elapsed_s": elapsed}))
    return stamped


def _seconds(start: str, end: str) -> int | None:
    try:
        delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except ValueError:
        return None
    return max(0, round(delta.total_seconds()))


def _model_call(nodes: Mapping[str, Any], value: Mapping[str, Any]) -> list[core.Op]:
    """按写作身份（节、稿次）把每次模型调用的花费累加到小节卡片上。"""
    target = section_id(str(value.get("section"))) if value.get("section") else None
    if target is None or target not in nodes:
        return []
    old = (nodes[target].get("meta") or {}).get("cost_yuan") or 0.0
    cost = float(value.get("cost") or 0.0)
    return [core.meta(target, {"cost_yuan": round(old + cost, 6)})]


def _claim(state: core.State, event: Mapping[str, Any], writer: str | None) -> list[core.Op]:
    """执行者校验：阶段开始时登记新的持有者；其余事件必须来自当前持有者（或与执行无关）。"""
    if writer is None:
        return []
    held = state.get("lease")
    starting = event.get("type") == "STEP_STARTED" and str(event.get("stepName", "")).startswith(
        ag.STAGE
    )
    if starting:
        if held and _rank(writer) < held["rank"]:
            raise flow_store.Rejected(f"{writer} 晚于 {held['token']} 才开始，已过期")
        return [core.lease(writer, _rank(writer))] if not held or held["token"] != writer else []
    if held and held["token"] != writer:
        raise flow_store.Rejected(f"当前执行者是 {held['token']}，拒收 {writer} 的事件")
    return []


def _target(name: str) -> str | None:
    if name in _STEP_NODES:
        return _STEP_NODES[name]
    if name.startswith(ag.SECTION):
        return section_id(name[len(ag.SECTION) :])
    return None


def _running_chain(nodes: Mapping[str, Any], target: str) -> list[core.Op]:
    """子节点开工，祖先容器跟着进入进行中（阶段节点由阶段事件管，不在这里改）。"""
    ops = []
    parent = nodes[target].get("parent")
    while parent and nodes[parent]["kind"] != "stage":
        if nodes[parent]["status"] not in core.LIVE:
            ops.append(status(parent, "running"))
        parent = nodes[parent].get("parent")
    return ops


def _started(nodes: Mapping[str, Any], name: str, meta: Mapping[str, Any]) -> list[core.Op]:
    target = _target(name)
    if target is None or target not in nodes:
        return []
    if name.startswith(ag.STAGE) or name == "finish":
        attempt = int(meta.get("attempt") or 0) or None
        # 新的一次尝试：上一次遗留的“进行中”都算中断（Worker 被杀时不会有出错事件）
        return [
            core.interrupt(message("attempt.interrupted", "上一次尝试中断")),
            status(target, "running", message("stage.started", f"第 {attempt or 1} 次"),
                   attempt=attempt),
            core.run_status("running"),
        ]  # fmt: skip
    if target.startswith("sec:"):
        draft = meta.get("draft", 1)
        msg = message("section.draft", f"第 {draft} 稿", draft=draft)
    else:
        msg = message("step.started", "进行中")
    return [status(target, "running", msg), *_running_chain(nodes, target)]


def _finished(state: core.State, name: str, meta: Mapping[str, Any]) -> list[core.Op]:
    nodes = state["nodes"]
    target = _target(name)
    if target is None or target not in nodes:
        return []
    ops = [status(target, "done", _finished_message(target, meta))]
    if target.startswith("sec:"):
        released = (nodes[target].get("meta") or {}).get("check") == "按初稿放行"
        card = {"draft": meta.get("draft")} if meta.get("draft") else {}
        ops.append(core.meta(target, card if released else {**card, "check": "检查通过"}))
    if name.startswith(ag.STAGE):
        ops = _settle(state, target) + ops
    return ops


def _settle(state: core.State, stage: str) -> list[core.Op]:
    """阶段完成（run_stages 已记完成）时收口：没跑到的任务记“跳过”，容器按子节点收为完成或跳过。"""
    nodes = {k: dict(v) for k, v in state["nodes"].items()}
    inside = [n for n in _subtree(nodes, stage) if n != stage]
    ops: list[core.Op] = []
    for node_id in inside:
        node = nodes[node_id]
        if node["kind"] == "task" and node["status"] in ("declared", "planned"):
            ops.append(status(node_id, "skipped", message("step.skipped", "本轮没有")))
            node["status"] = "skipped"
    # 容器自底向上：子节点都结束了才收口
    for node_id in sorted(inside, key=lambda i: -_depth(nodes, i)):
        node = nodes[node_id]
        if node["kind"] == "task" or node["status"] in core.FINISHED:
            continue
        kids = [n for n in nodes.values() if n.get("parent") == node_id]
        if all(k["status"] in core.FINISHED for k in kids):
            value = "done" if any(k["status"] in ("done", "reused") for k in kids) else "skipped"
            if node["status"] == "failed":
                # 上一次尝试失败的容器，这次尝试里子节点都已结束（复用或重做）：先算重新开始，再收口
                ops.append(status(node_id, "running"))
            ops.append(status(node_id, value))
            node["status"] = value
    return ops


def _subtree(nodes: Mapping[str, Any], root: str) -> list[str]:
    out, frontier = [root], [root]
    while frontier:
        current = frontier.pop()
        for n in nodes.values():
            if n.get("parent") == current:
                out.append(n["id"])
                frontier.append(n["id"])
    return out


def _depth(nodes: Mapping[str, Any], node_id: str) -> int:
    depth, cursor = 0, nodes[node_id].get("parent")
    while cursor:
        depth, cursor = depth + 1, nodes[cursor].get("parent")
    return depth


def _finished_message(target: str, meta: Mapping[str, Any]) -> dict[str, Any]:
    if target == PLAN:
        units = sum((meta.get("units") or {}).values())
        return message("plan.done", f"{meta.get('points', 0)} 个要点 · {units} 个单元",
                       points=meta.get("points"), units=units)  # fmt: skip
    if target == MATERIAL:
        return message("material.done", f"{meta.get('sections', 0)} 节取材",
                       sections=meta.get("sections"))  # fmt: skip
    if target == LIBRARY and meta.get("mode") == "openviking":
        how = "复用" if meta.get("reused") else "已上传"
        return message("library.openviking", f"OpenViking {meta.get('folders', 0)} 份资料 · {how}",
                       folders=meta.get("folders"))  # fmt: skip
    if target == LIBRARY and meta.get("mode") == "requirements":
        how = "复用" if meta.get("reused") else f"整理 {meta.get('calls', 0)} 次"
        return message("library.requirements", f"具体要求 {meta.get('requirements', 0)} 条 · {how}",
                       requirements=meta.get("requirements"), calls=meta.get("calls"))  # fmt: skip
    if target == LIBRARY:
        how = "复用" if meta.get("reused") else f"整理 {meta.get('calls', 0)} 次"
        return message("library.done", f"{meta.get('folders', 0)} 份资料 · {how}",
                       folders=meta.get("folders"), calls=meta.get("calls"))  # fmt: skip
    if target.startswith("sec:"):
        han, goal = meta.get("han"), meta.get("target")
        text = f"第 {meta.get('draft')} 稿通过 · {han} 字" + (f" / {goal}" if goal else "")
        return message("section.accepted", text, draft=meta.get("draft"), han=han, target=goal)
    return message("step.done", "完成")


def _custom(  # noqa: PLR0911, PLR0912 - 每种业务事件一个分支，平铺最好读
    nodes: Mapping[str, Any], name: str, value: Mapping[str, Any]
) -> list[core.Op]:
    if name == "work.planned":
        return _work_planned(value)
    if name == "model.call":
        return _model_call(nodes, value)
    if name == "plan.reused":
        if nodes[PLAN]["status"] in core.FINISHED:
            return []
        # 等大纲确认时规划节点停在“失败”（红色待确认）：确认后先重新开始，再记为复用
        restart = [status(PLAN, "running")] if nodes[PLAN]["status"] == "failed" else []
        return [*restart, status(PLAN, "reused", message("plan.reused", "复用检查点里的规划"))]
    if name in ("section.draft", "section.checked", "section.reused"):
        return _section(nodes, name, value)
    if name == "wave.done":
        target = wave_id(value.get("wave"))
        if target not in nodes:
            return []
        return [status(target, "done", message("wave.done", "定稿，检查点已保存"))]
    if name == "figures.declared":
        return _figures_declared(value)
    if name.startswith("figure"):
        return _figure(nodes, name, value)
    if name == "gates.declared":
        gates = [declare(f"gate:{c}", f"第 {int(c)} 章", parent=GATES, order=i, status="planned")
                 for i, c in enumerate(value.get("chapters") or [])]  # fmt: skip
        return [core.replace_children(GATES, gates, force=True)]
    if name == "gate.chapter":
        return _gate(nodes, value)
    if name == "publish.planned":
        steps = [declare(f"step:{s}", s, parent=RELEASE, order=i, status="planned")
                 for i, s in enumerate(value.get("steps") or [])]  # fmt: skip
        return [core.replace_children(RELEASE, steps, force=True)]
    if name == "publish.step":
        target = f"step:{value.get('step')}"
        if target not in nodes:
            return []
        if value.get("phase") == "started":
            return [status(target, "running", message("step.started", "进行中")),
                    *_running_chain(nodes, target)]  # fmt: skip
        # 退出码 0/1 都是放行（1 只是提示），不把“退出码 1”这种字样露给看板
        note = {0: "完成", 1: "完成（有提示）"}.get(
            value.get("exit"), f"异常结束（{value.get('exit')}）"
        )
        return [status(target, "done", message("step.done", note))]
    if name == "publish.check":
        if value.get("phase") == "started":
            return [status(CHECKS, "running", message("checks.started", "登记配图留痕、收尾预检"))]
        return [status(CHECKS, "done", message("checks.done", "通过"))]
    if name == "delivered":
        return [status(WORD, "done", message("word.ready", str(value.get("filename") or "")))]
    return []


def _outline_review(nodes: Mapping[str, Any], text: str) -> list[core.Op]:
    """大纲确认闸：规划节点标成待确认（消息码 plan.review，看板显示成红色），整轮停住。"""
    restart = [status(PLAN, "running")] if nodes[PLAN]["status"] not in core.LIVE else []
    review = message("plan.review", "待确认：点开看大纲，在下方输入框同意或提意见")
    return [
        *restart,
        status(PLAN, "failed", review),
        core.interrupt(message("run.paused", text[:120])),
        core.run_status("failed"),
    ]


def _work_planned(value: Mapping[str, Any]) -> list[core.Op]:
    """这次写作尝试的起点：整体替换写作子树；续跑时复用的批次与小节显式标出来。"""
    waves = value["waves"]
    total = sum(len(keys) for keys in waves.values())
    reused = [str(w) for w in value.get("reused_waves") or []]
    text = f"{len(waves)} 批 {total} 节" + (
        f"，续跑复用第 {'、'.join(reused)} 批" if reused else ""
    )
    ops = [
        grown(waves, value.get("headings") or {}),
        note(WRITING, message("writing.planned", text, waves=len(waves), sections=total)),
    ]
    for order in reused:
        msg = message("checkpoint.reused", "复用检查点")
        ops.append(status(wave_id(order), "reused", msg))
        ops += [status(section_id(k), "reused", msg) for k in waves.get(order, [])]
    return ops


def _section(nodes: Mapping[str, Any], name: str, value: Mapping[str, Any]) -> list[core.Op]:
    target = section_id(str(value.get("section")))
    if target not in nodes:
        return []
    draft = value.get("draft")
    if name == "section.reused":
        if nodes[target]["status"] in core.FINISHED:
            return []
        return [status(target, "reused", message("section.reused", "复用已通过的旧稿")),
                *_running_chain(nodes, target)]  # fmt: skip
    if name == "section.draft":
        text = f"第 {draft} 稿" + ("（改写）" if value.get("rewrite") else "")
        # 悬停的稿次跟着卡片正文走：开写第 N 稿时就记 N（检查结论仍是上一稿的，说明为何改写）
        stamp = [core.meta(target, {"draft": draft})] if isinstance(draft, int) else []
        if nodes[target]["status"] == "returned":
            return [status(target, "running", message("section.draft", text, draft=draft)), *stamp]
        return [note(target, message("section.draft", text, draft=draft)), *stamp]
    outcome = value.get("outcome")
    check = {"passed": "检查通过", "released": "按初稿放行", "returned": "退回修改",
             "expand": "篇幅不足，扩写"}.get(str(outcome), "")  # fmt: skip
    card = core.meta(target, {"check": check, "draft": draft})
    if outcome == "returned":
        return [
            status(
                target,
                "returned",
                message("section.returned", f"第 {draft} 稿退回修改", draft=draft),
            ),
            card,
        ]
    if outcome == "released":
        return [
            note(target, message("section.released", f"第 {draft} 稿后按初稿放行", draft=draft)),
            card,
        ]
    if outcome == "passed":
        return [card]
    return [
        note(target, message("section.expand", f"第 {draft} 稿篇幅不足，扩写", draft=draft)),
        card,
    ]


def _figures_declared(value: Mapping[str, Any]) -> list[core.Op]:
    group = _FIGURE_GROUPS.get(str(value.get("kind")))
    if group is None:
        return []
    slots = value.get("slots") or []
    nodes = [
        declare(figure_id(str(s["slot"])), f"{s['slot']} {s.get('caption') or ''}".strip()[:40],
                parent=group, order=i, origin="runtime", status="planned",
                meta={"section": s.get("section"), "text": s.get("text")})
        for i, s in enumerate(slots)
    ]  # fmt: skip
    ops = [core.replace_children(group, nodes, force=True)]
    if group == FIG_INLINE:
        ops.append(note(FIG_INLINE, message("figures.planned", f"{len(slots)} 张")))
    return ops


def _figure(nodes: Mapping[str, Any], name: str, value: Mapping[str, Any]) -> list[core.Op]:
    target = figure_id(str(value.get("slot")))
    if target not in nodes:
        return []
    if name == "figure.started":
        return [status(target, "running", message("figure.started", "生成中")),
                *_running_chain(nodes, target)]  # fmt: skip
    if name == "figure.retry":
        return [note(target, message("figure.retry", f"连接失败，{value.get('delay')} 秒后重试"))]
    if name == "figure.failed":
        return [status(target, "failed", message("figure.failed", str(value.get("error"))[:120]))]
    caption = str(value.get("caption") or "")
    if value.get("reused"):
        return [status(target, "reused", message("figure.reused", f"复用：{caption}"))]
    how = "占位图" if value.get("placeholder") else "已生成"
    return [status(target, "done", message("figure.done", f"{how}：{caption}"))]


def _gate(nodes: Mapping[str, Any], value: Mapping[str, Any]) -> list[core.Op]:
    target = f"gate:{value.get('chapter')}"
    if target not in nodes:
        return []
    if value.get("phase") == "started":
        return [status(target, "running", message("gate.started", "写后检查中")),
                *_running_chain(nodes, target)]  # fmt: skip
    reason = str(value.get("reason") or "")[:120]
    meta: dict[str, Any] = {}
    if value.get("outcome") in ("cleaned", "released"):
        # 先判 outcome：按初稿放行也带 passed=True，不能当普通通过
        removed = value.get("removed") or 0
        text = "按初稿放行" + (f"，删去 {removed} 处" if removed else "")
        text += f"：{reason}" if reason else ""
        state, code, check = "reused" if value.get("reused") else "done", "gate.released", text
        meta["statusLabel"] = check = "按初稿放行"
    elif value.get("reused"):
        state, code, text, check = "reused", "gate.reused", "上次已通过", "检查通过"
    elif value.get("passed"):
        state, code, text, check = "done", "gate.passed", "五个写后钩子通过", "检查通过"
    else:
        state, code, text, check = "failed", "gate.blocked", reason, "仍被阻断"
    meta["check"] = check
    return [status(target, state, message(code, text)), note(target, message(code, text), meta)]


# ---- 入口 --------------------------------------------------------------------


def _settles(event: Mapping[str, Any]) -> bool:
    kind = event.get("type")
    return kind in ("RUN_STARTED", "RUN_FINISHED", "RUN_ERROR") or (
        kind in ("STEP_STARTED", "STEP_FINISHED")
        and str(event.get("stepName", "")).startswith(ag.STAGE)
    )


def observe(  # noqa: PLR0913 - 来源事件的各要素都要显式给出
    db: sessionmaker,
    run_id: str,
    event: Mapping[str, Any] | None,
    *,
    strict: bool,
    writer: str | None = None,
    event_id: str | None = None,
    session: Session | None = None,
) -> None:
    """Harness 每追加一条结构化事件调用一次。

    记录来源事件出错（数据库不可用等）不影响写方案本身（strict 时抛出，测试用）；
    投影本身出错由 flow_store 记下并把树标“落后”，不会丢来源。
    """
    if not event:
        return
    try:
        flow_store.record(
            db, run_id, event, project, event_id=event_id or uuid.uuid4().hex,
            writer=writer, settle=_settles(event), session=session,
        )  # fmt: skip
    except Exception:
        observability.log.error("flow_record_failed", run_id=run_id, kind=event.get("type"))
        if strict:
            raise


def declare_baseline(db: sessionmaker, run_id: str, *, strict: bool = False) -> None:
    """建运行时先把大容器画出来（开跑前页面就有空容器可看）。可以重复调用；失败不阻止运行入队。"""
    try:
        flow_store.record(db, run_id, ag.custom(BASELINE_EVENT, {}), project,
                          event_id="baseline", create=True)  # fmt: skip
    except Exception:
        observability.log.error("flow_baseline_failed", run_id=run_id)
        if strict:
            raise


def rebuild(db: sessionmaker, run_id: str) -> bool:
    """从来源事件重建整棵树；成功返回 True。"""
    return flow_store.rebuild(db, run_id, project) is not None
