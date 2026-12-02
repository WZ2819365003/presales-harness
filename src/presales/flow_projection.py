"""售前 harness → 容器树的投影（本项目的适配层）。

harness 照常发它的结构化事件（见 domain/run_events.py）；这里把每条事件翻译成改树操作，
经 storage/flow_store.commit 提交。前端只渲染树，不知道“取材、规划、两批写作”这些业务。

结构的三层来源：

- 大容器（harness 声明，代码里这张注册表）：资料与交底、撰写阶段（取材、统稿规划、写作）、
  出件、诊断、两个终态；
- 小容器（规划后由 ``work.planned`` 事件长出）：写作下按批次分组、每批若干小节；
- 运行期变化：状态、稿次、检查结论。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy.orm import sessionmaker

from presales import observability
from presales.domain import run_events as ag
from presales.flowtree import core
from presales.flowtree.core import declare, edge, message, note, status
from presales.storage import flow_store

INTAKE, WRITE, MATERIAL, PLAN, WRITING = "intake", "write", "material", "plan", "writing"
PUBLISH, DIAGNOSE, WORD, FINISH = "publish", "diagnose", "word", "finish"

_STEP_NODES = {
    ag.STAGE + "write": WRITE,
    ag.STAGE + "publish": PUBLISH,
    ag.STAGE + "diagnose": DIAGNOSE,
    ag.MATERIAL: MATERIAL,
    ag.PLAN: PLAN,
}


def baseline() -> list[core.Op]:
    """开跑前就画出来的大容器和依赖边（全部是“已声明”的空容器）。"""
    return [
        declare(INTAKE, "资料与交底", kind="stage", order=0, status="done",
                message=message("intake.confirmed", "已整理并确认")),
        declare(WRITE, "撰写", kind="stage", order=1, layout="row"),
        declare(MATERIAL, "取材", parent=WRITE, order=0),
        declare(PLAN, "统稿规划", parent=WRITE, order=1),
        declare(WRITING, "写作", parent=WRITE, kind="group", order=2, layout="row",
                message=message("writing.waiting", "等规划分工")),
        declare(PUBLISH, "出件", kind="stage", order=2),
        declare(DIAGNOSE, "诊断", kind="stage", order=3),
        declare(WORD, "Word 可下载", order=4),
        declare(FINISH, "运行完成", order=5),
        edge(INTAKE, MATERIAL),
        edge(MATERIAL, PLAN),
        edge(PLAN, WRITING),
        edge(WRITING, PUBLISH),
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


def grown(waves: Mapping[str, list[str]], headings: Mapping[str, str]) -> core.Op:
    """规划后在“写作”下长出的子树：每批一列，批与批之间一条依赖边。"""
    nodes, edges = [], []
    orders = sorted(waves, key=int)
    for i, order in enumerate(orders):
        nodes.append(declare(wave_id(order), f"第 {order} 批", parent=WRITING, kind="group",
                             order=i, origin="plan"))  # fmt: skip
        for j, key in enumerate(waves[order]):
            nodes.append(declare(section_id(key), f"{key} {headings.get(key, '')}".strip(),
                                 parent=wave_id(order), order=j, origin="plan"))  # fmt: skip
        if i:
            edges.append(edge(wave_id(orders[i - 1]), wave_id(order)))
    return core.replace_children(WRITING, nodes, edges)


def project(state: core.State, event: Mapping[str, Any]) -> list[core.Op]:
    """一条 harness 事件 → 改树操作（state 是锁内拿到的当前树，用来判断祖先状态）。"""
    ops: list[core.Op] = [] if state["nodes"] else baseline()
    # 建运行时没画出大容器的老运行：先补上，再处理这条事件
    nodes = state["nodes"] or core.apply(core.empty(), ops)[0]["nodes"]
    kind = event.get("type")
    meta = event.get("metadata") or {}
    if kind == "RUN_STARTED":
        ops.append(core.run_status("running"))
    elif kind == "RUN_FINISHED":
        ops += [status(FINISH, "done", message("run.finished", "已完成并归档")),
                core.run_status("done")]  # fmt: skip
    elif kind == "RUN_ERROR":
        text = str(event.get("message") or "")[:120]
        ops += [status(i, "failed", message("run.error", text, code=event.get("code")))
                for i, n in nodes.items() if n["status"] in ("running", "returned")]  # fmt: skip
        ops.append(core.run_status("failed"))
    elif kind in ("STEP_STARTED", "STEP_FINISHED"):
        ops += _step(nodes, kind, str(event.get("stepName") or ""), meta)
    elif kind == "CUSTOM":
        ops += _custom(nodes, str(event.get("name") or ""), event.get("value") or {})
    return ops + _rollup(state, ops)


def _target(name: str) -> str | None:
    if name in _STEP_NODES:
        return _STEP_NODES[name]
    if name.startswith(ag.SECTION):
        return section_id(name[len(ag.SECTION) :])
    return None


def _step(nodes: Mapping[str, Any], kind: str, name: str, meta: Mapping[str, Any]) -> list[core.Op]:
    target = _target(name)
    if target is None or target not in nodes:
        return []
    if kind == "STEP_STARTED":
        if target.startswith("sec:"):
            msg = message(
                "section.draft", f"第 {meta.get('draft', 1)} 稿", draft=meta.get("draft", 1)
            )
        else:
            msg = message("step.started", "进行中")
        ops = [status(target, "running", msg)]
        parent = nodes[target].get("parent")
        while parent:  # 子节点开工，祖先容器跟着进入进行中
            if nodes[parent]["status"] != "running":
                ops.append(status(parent, "running"))
            parent = nodes[parent].get("parent")
        return ops
    return [status(target, "done", _finished_message(target, meta))]


def _finished_message(target: str, meta: Mapping[str, Any]) -> dict[str, Any]:
    if target == PLAN:
        units = sum((meta.get("units") or {}).values())
        return message("plan.done", f"{meta.get('points', 0)} 个要点 · {units} 个单元",
                       points=meta.get("points"), units=units)  # fmt: skip
    if target == MATERIAL:
        return message("material.done", f"{meta.get('sections', 0)} 节取材",
                       sections=meta.get("sections"))  # fmt: skip
    if target.startswith("sec:"):
        han, goal = meta.get("han"), meta.get("target")
        text = f"第 {meta.get('draft')} 稿通过 · {han} 字" + (f" / {goal}" if goal else "")
        return message("section.accepted", text, draft=meta.get("draft"), han=han, target=goal)
    return message("step.done", "完成")


def _custom(nodes: Mapping[str, Any], name: str, value: Mapping[str, Any]) -> list[core.Op]:
    if name == "work.planned":
        waves = value["waves"]
        total = sum(len(keys) for keys in waves.values())
        text = f"{len(waves)} 批 {total} 节" + ("（续跑复用分工）" if value.get("resumed") else "")
        return [grown(waves, value.get("headings") or {}),
                note(WRITING, message("writing.planned", text,
                                      waves=len(waves), sections=total))]  # fmt: skip
    if name == "section.draft":
        target = section_id(str(value.get("section")))
        if target not in nodes:
            return []
        draft = value.get("draft")
        text = f"第 {draft} 稿" + ("（改写）" if value.get("rewrite") else "")
        if nodes[target]["status"] == "returned":
            return [status(target, "running", message("section.draft", text, draft=draft))]
        return [note(target, message("section.draft", text, draft=draft))]
    if name == "section.checked":
        target = section_id(str(value.get("section")))
        if target not in nodes:
            return []
        draft = value.get("draft")
        if value.get("outcome") == "returned":
            return [status(target, "returned",
                           message("section.returned", f"第 {draft} 稿退回修改",
                                   draft=draft))]  # fmt: skip
        return [
            note(target, message("section.expand", f"第 {draft} 稿篇幅不足，扩写", draft=draft))
        ]
    if name == "wave.done":
        target = wave_id(value.get("wave"))
        return [status(target, "done", message("wave.done", "定稿"))] if target in nodes else []
    if name == "delivered":
        return [status(WORD, "done", message("word.ready", str(value.get("filename") or "")))]
    return []


def _rollup(state: core.State, ops: list[core.Op]) -> list[core.Op]:
    """子节点全部完成的容器，自己也标完成（祖先逐级向上）。"""
    try:
        tentative, _ = core.apply(state, ops)
    except core.FlowError:
        return []  # 交给真正提交时报错
    nodes = tentative["nodes"]
    extra: list[core.Op] = []
    changed = True
    while changed:
        changed = False
        for node_id, node in nodes.items():
            if node["kind"] == "task" or node["status"] in core.FINISHED:
                continue
            children = [n for n in nodes.values() if n.get("parent") == node_id]
            if children and all(c["status"] in core.FINISHED for c in children):
                if node["status"] not in ("running", "returned", "declared", "planned"):
                    continue
                if node["status"] in ("declared", "planned"):
                    node["attempt"] = 1
                node["status"] = "done"
                extra.append(status(node_id, "done"))
                changed = True
    return extra


def observe(db: sessionmaker, run_id: str, entry: Mapping[str, Any], *, strict: bool) -> None:
    """Harness 每追加一条事件调用一次。投影出错不影响写方案本身（strict 时抛出，测试用）。"""
    event = entry.get("ag")
    if not event:
        return
    try:
        flow_store.commit(db, run_id, lambda state: project(state, event),
                          key=f"ev:{entry.get('seq')}")  # fmt: skip
    except Exception:
        observability.log.error("flow_projection_failed", run_id=run_id, kind=event.get("type"))
        if strict:
            raise


def declare_baseline(db: sessionmaker, run_id: str) -> None:
    """建运行时先把大容器画出来（开跑前页面就有空容器可看）。"""
    flow_store.commit(
        db, run_id, lambda state: [] if state["nodes"] else baseline(), key="baseline"
    )
