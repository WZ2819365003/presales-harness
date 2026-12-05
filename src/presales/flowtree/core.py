"""容器树核心：节点、依赖边、状态转换、JSON Patch 增量。纯函数，不依赖本项目的任何模块。

一棵树的状态（``state``）是普通字典，可直接存库、发给网页::

    {"schema": "flowtree/1", "version": 7, "status": "running",
     "nodes": {"<id>": Node}, "edges": {"<id>": Edge}, "sync": {...}?}

改树只能通过 ``apply(state, ops)``：在副本上整批应用操作并校验，全部通过才返回新状态和事件；
任何一步不合法就抛 ``FlowError``，原状态不变。返回的事件二选一：

- 第一次提交、结构变化（新增、替换子树、新增边）→ ``STATE_SNAPSHOT``，带整棵树；
- 只有状态和消息变化 → ``STATE_DELTA``，带 RFC 6902 补丁和基线版本 ``base``。

同样的操作重复提交（状态没变）得到 ``None``，即“无事发生”，用来吸收重复事件。
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from typing import Any

SCHEMA = "flowtree/1"

Node = dict[str, Any]
Edge = dict[str, Any]
State = dict[str, Any]
Op = dict[str, Any]

KINDS = ("stage", "group", "task")
LAYOUTS = ("row", "column")
STATUSES = ("declared", "planned", "running", "returned", "done", "failed", "skipped", "reused")
FINISHED = ("done", "skipped", "reused")
LIVE = ("running", "returned")
RUN_STATUSES = ("declared", "running", "done", "failed")

# 允许的状态转换。完成后又开始，算新的一次尝试（attempt 加一）；倒退回声明、规划不允许。
_NEXT: dict[str, set[str]] = {
    "declared": {"planned", "running", "done", "failed", "skipped", "reused"},
    "planned": {"running", "done", "failed", "skipped", "reused"},
    "running": {"returned", "done", "failed", "skipped", "reused"},
    "returned": {"running", "done", "failed"},
    "failed": {"running", "skipped"},
    "done": {"running"},
    "skipped": {"running"},
    "reused": {"running"},
}
_ID_MAX = 80
_NODE_FIELDS = {
    "id",
    "parent",
    "kind",
    "label",
    "order",
    "layout",
    "origin",
    "status",
    "attempt",
    "message",
    "meta",
}
_DEFINITION = ("parent", "kind", "label", "order", "layout")
FORBIDDEN_KEYS = frozenset({"__proto__", "constructor", "prototype"})


class FlowError(ValueError):
    """操作不合法：树保持原样。"""


def empty(status: str = "declared") -> State:
    """一棵空树（版本 0）。"""
    return {"schema": SCHEMA, "version": 0, "status": status, "nodes": {}, "edges": {}}


# ---- 操作构造 ----------------------------------------------------------------


def declare(  # noqa: PLR0913 - 节点的各字段都是关键字参数，打包反而难读
    node_id: str,
    label: str,
    *,
    parent: str | None = None,
    kind: str = "task",
    order: int = 0,
    layout: str = "column",
    origin: str = "harness",
    status: str = "declared",
    message: Mapping[str, Any] | None = None,
    meta: Mapping[str, Any] | None = None,
) -> Op:
    """声明一个节点（已存在且字段相同则无事发生；已存在但字段不同算错）。"""
    node: Node = {
        "id": node_id,
        "parent": parent,
        "kind": kind,
        "label": label,
        "order": order,
        "layout": layout,
        "origin": origin,
        "status": status,
        "attempt": 1 if status in ("running", "done", "failed", "returned") else 0,
    }
    if message:
        node["message"] = dict(message)
    if meta:
        node["meta"] = dict(meta)
    return {"op": "declare", "node": node}


def edge(source: str, target: str) -> Op:
    """一条展示用依赖边：source 完成后才轮到 target。"""
    return {"op": "edge", "edge": {"id": f"{source}->{target}", "source": source, "target": target}}


def status(
    node_id: str,
    value: str,
    message: Mapping[str, Any] | None = None,
    *,
    attempt: int | None = None,
) -> Op:
    """改节点状态，可同时换消息。

    attempt 给出时按“第几次尝试”处理：比节点记录的大，就是新的一次尝试，
    无论之前什么状态都可以重新开始；
    相同或更小，按普通转换规则（重复的“开始”什么也不改）。
    """
    op: Op = {"op": "status", "id": node_id, "status": value}
    if message is not None:
        op["message"] = dict(message)
    if attempt is not None:
        op["attempt"] = attempt
    return op


def note(node_id: str, message: Mapping[str, Any], meta: Mapping[str, Any] | None = None) -> Op:
    """只换消息（以及可选的展示数据，例如耗时、字数）。"""
    op: Op = {"op": "note", "id": node_id, "message": dict(message)}
    if meta is not None:
        op["meta"] = dict(meta)
    return op


def meta(node_id: str, values: Mapping[str, Any]) -> Op:
    """只合并展示数据（耗时、花费、检查结论等），不动状态和消息。"""
    return {"op": "meta", "id": node_id, "meta": dict(values)}


def replace_children(
    parent: str, nodes: Iterable[Op], edges: Iterable[Op] = (), *, force: bool = False
) -> Op:
    """整体替换某个容器下的子树（规划长出小容器、重新规划时用）。nodes 是 declare 操作。

    同样的结构再发一次默认什么也不改（保留各节点状态）；force=True 时一律换成新的，
    用于“这次尝试从头来”（例如续跑时丢弃了检查点）。
    """
    return {
        "op": "replace_children",
        "parent": parent,
        "nodes": [n["node"] for n in nodes],
        "edges": [e["edge"] for e in edges],
        "force": force,
    }


def interrupt(message: Mapping[str, Any], under: str | None = None) -> Op:
    """把还在进行中（或退回修改中）的节点标成失败：上一次尝试被中断、或整轮出错时用。"""
    return {"op": "interrupt", "under": under, "message": dict(message)}


def run_status(value: str) -> Op:
    """整棵树（整轮运行）的状态。"""
    return {"op": "run_status", "status": value}


def lease(token: str, rank: list[int]) -> Op:
    """记下当前持有这棵树写权的执行者（尝试标识）和它的先后次序；适配层据此拒绝过期执行者。"""
    return {"op": "lease", "token": token, "rank": list(rank)}


def sync(value: str, **detail: Any) -> Op:
    """树和来源事件的同步情况：ok，或 behind（有事件没能投影，树落后于实际执行）。"""
    return {"op": "sync", "status": value, "detail": detail}


def message(msg_code: str, text: str, **params: Any) -> dict[str, Any]:
    """节点消息：稳定的消息码 + 参数 + 当时渲染好的短文案。"""
    return {"code": msg_code, "params": params, "text": text}


# ---- 应用 --------------------------------------------------------------------


def apply(state: State, ops: Iterable[Op]) -> tuple[State, dict[str, Any] | None]:
    """在副本上整批应用操作。

    Returns:
        (新状态, 事件)。没有实际变化时事件为 None、状态原样返回。

    Raises:
        FlowError: 任一操作不合法。
    """
    ops = list(ops)
    new = copy.deepcopy(state)
    structural = False
    for op in ops:
        structural |= _apply_one(new, op)
    _check(new)
    if _same(new, state):
        return state, None
    base = state["version"]
    new["version"] = base + 1
    # 第一次提交必须是快照：接收端从空副本开始，只认快照作基线
    if structural or base == 0:
        return new, {"type": "STATE_SNAPSHOT", "snapshot": new}
    return new, {"type": "STATE_DELTA", "base": base, "delta": diff(state, new)}


def _same(a: State, b: State) -> bool:
    return {k: v for k, v in a.items() if k != "version"} == {
        k: v for k, v in b.items() if k != "version"
    }


def _apply_one(state: State, op: Op) -> bool:  # noqa: PLR0911 - 每种操作一个出口，最直观
    kind = op.get("op")
    nodes, edges = state["nodes"], state["edges"]
    if kind == "declare":
        node = _valid_node(op["node"])
        old = nodes.get(node["id"])
        if old is None:
            nodes[node["id"]] = node
            return True
        if _definition(old) != _definition(node):
            raise FlowError(f"节点 {node['id']} 已存在且定义不同；改结构请用 replace_children。")
        return False
    if kind == "edge":
        e = op["edge"]
        if e["id"] in edges:
            return False
        _safe_key(e["id"])
        edges[e["id"]] = {"id": e["id"], "source": e["source"], "target": e["target"]}
        return True
    if kind == "status":
        _set_status(_node(nodes, op["id"]), op["status"], op.get("message"), op.get("attempt"))
        return False
    if kind == "note":
        node = _node(nodes, op["id"])
        node["message"] = _safe_dict(op["message"])
        if op.get("meta") is not None:
            node["meta"] = {**node.get("meta", {}), **_safe_dict(op["meta"])}
        return False
    if kind == "meta":
        node = _node(nodes, op["id"])
        node["meta"] = {**node.get("meta", {}), **_safe_dict(op["meta"])}
        return False
    if kind == "replace_children":
        return _replace_children(state, op)
    if kind == "interrupt":
        scope = _descendants(nodes, op["under"]) if op.get("under") else set(nodes)
        for node_id in scope:
            if nodes[node_id]["status"] in LIVE:
                _set_status(nodes[node_id], "failed", op["message"], None)
        return False
    if kind == "run_status":
        if op["status"] not in RUN_STATUSES:
            raise FlowError(f"未知的运行状态：{op['status']}")
        state["status"] = op["status"]
        return False
    if kind == "lease":
        state["lease"] = {"token": str(op["token"]), "rank": [int(r) for r in op["rank"]]}
        return False
    if kind == "sync":
        if op["status"] == "ok":
            state.pop("sync", None)
        else:
            state["sync"] = {"status": op["status"], **_safe_dict(op.get("detail") or {})}
        return False
    raise FlowError(f"未知操作：{kind}")


def _definition(node: Mapping[str, Any]) -> dict[str, Any]:
    return {k: node.get(k) for k in _DEFINITION}


def _node(nodes: dict[str, Node], node_id: str) -> Node:
    if node_id not in nodes:
        raise FlowError(f"节点不存在：{node_id}")
    return nodes[node_id]


def _set_status(node: Node, value: str, msg: Mapping[str, Any] | None, attempt: int | None) -> None:
    if value not in STATUSES:
        raise FlowError(f"未知状态：{value}")
    current = node["status"]
    if attempt is not None and attempt > node.get("attempt", 0):
        if value != "running":
            raise FlowError(f"{node['id']}：新的一次尝试只能从“进行中”开始")
        node["attempt"], node["status"] = attempt, "running"
    elif value != current:
        if value not in _NEXT[current]:
            raise FlowError(f"{node['id']}：不能从 {current} 变成 {value}")
        if value == "running" and current != "returned":
            node["attempt"] = node.get("attempt", 0) + 1
        elif current in ("declared", "planned") and value != "skipped":
            node["attempt"] = max(node.get("attempt", 0), 1)
        node["status"] = value
    if msg is not None:
        node["message"] = _safe_dict(msg)


def _replace_children(state: State, op: Op) -> bool:
    nodes, edges = state["nodes"], state["edges"]
    parent = op["parent"]
    _node(nodes, parent)
    incoming = [_valid_node(n) for n in op["nodes"]]
    ids = {n["id"] for n in incoming}
    for n in incoming:
        if n["parent"] != parent and n["parent"] not in ids:
            raise FlowError(f"{n['id']} 不在 {parent} 的子树里")
    old = _descendants(nodes, parent)
    old_edges = {i for i, e in edges.items() if e["source"] in old or e["target"] in old}
    same = {i: _definition(nodes[i]) for i in old} == {n["id"]: _definition(n) for n in incoming}
    if not op.get("force") and same and old_edges == {e["id"] for e in op["edges"]}:
        return False  # 同样的子树再发一次：保留各节点已有的状态
    for i in old:
        del nodes[i]
    for i in old_edges:
        del edges[i]
    for n in incoming:
        if n["id"] in nodes:
            raise FlowError(f"节点 {n['id']} 已在子树外存在")
        nodes[n["id"]] = n
    for e in op["edges"]:
        _safe_key(e["id"])
        edges[e["id"]] = {"id": e["id"], "source": e["source"], "target": e["target"]}
    return True


def _descendants(nodes: Mapping[str, Node], root: str) -> set[str]:
    found: set[str] = set()
    frontier = [root]
    while frontier:
        current = frontier.pop()
        for node in nodes.values():
            if node.get("parent") == current and node["id"] not in found:
                found.add(node["id"])
                frontier.append(node["id"])
    return found


def _safe_key(key: str) -> None:
    if key in FORBIDDEN_KEYS:
        raise FlowError(f"不允许的键名：{key}")


def _safe_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    """消息、展示数据里不允许 __proto__ 一类键（网页端补丁会拒收）。"""
    if not isinstance(value, Mapping):
        raise FlowError("消息和展示数据必须是对象")

    def walk(v: Any) -> None:
        if isinstance(v, Mapping):
            for k, inner in v.items():
                _safe_key(str(k))
                walk(inner)
        elif isinstance(v, list):
            for inner in v:
                walk(inner)

    walk(value)
    return dict(value)


def _valid_node(node: Mapping[str, Any]) -> Node:
    node_id = node.get("id")
    if not isinstance(node_id, str) or not node_id or len(node_id) > _ID_MAX:
        raise FlowError(f"节点 id 不合法：{node_id!r}")
    _safe_key(node_id)
    if node.get("kind") not in KINDS:
        raise FlowError(f"{node_id}：未知节点类型 {node.get('kind')!r}")
    if node.get("layout") not in LAYOUTS:
        raise FlowError(f"{node_id}：未知布局 {node.get('layout')!r}")
    if node.get("status") not in STATUSES:
        raise FlowError(f"{node_id}：未知状态 {node.get('status')!r}")
    extra = set(node) - _NODE_FIELDS
    if extra:
        raise FlowError(f"{node_id}：多余字段 {sorted(extra)}")
    out = dict(node)
    for key in ("message", "meta"):
        if key in out:
            out[key] = _safe_dict(out[key])
    return out


def _check(state: State) -> None:
    """整树校验：父节点存在且是容器、无环；边的两端存在、不自环。"""
    nodes = state["nodes"]
    for node in nodes.values():
        parent = node.get("parent")
        if parent is None:
            continue
        if parent not in nodes:
            raise FlowError(f"{node['id']} 的父节点 {parent} 不存在")
        if nodes[parent]["kind"] == "task":
            raise FlowError(f"{node['id']} 的父节点 {parent} 是任务，不能装子节点")
        seen = {node["id"]}
        cursor = parent
        while cursor is not None:
            if cursor in seen:
                raise FlowError(f"父子关系成环：{node['id']}")
            seen.add(cursor)
            cursor = nodes[cursor].get("parent")
    for e in state["edges"].values():
        if e["source"] not in nodes or e["target"] not in nodes:
            raise FlowError(f"依赖边 {e['id']} 指向不存在的节点")
        if e["source"] == e["target"]:
            raise FlowError(f"依赖边 {e['id']} 自环")


# ---- JSON Patch --------------------------------------------------------------


def pointer(*parts: str) -> str:
    """RFC 6901 路径：每段先转义 ~ 再转义 /。"""
    return "".join("/" + p.replace("~", "~0").replace("/", "~1") for p in parts)


def diff(old: Any, new: Any, path: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """两份 JSON 的 RFC 6902 补丁：缺键用 add，已有键用 replace，删除用 remove。"""
    if isinstance(old, dict) and isinstance(new, dict):
        ops: list[dict[str, Any]] = []
        for key in old:
            if key not in new:
                ops.append({"op": "remove", "path": pointer(*path, key)})
        for key, value in new.items():
            if key not in old:
                ops.append({"op": "add", "path": pointer(*path, key), "value": value})
            elif old[key] != value:
                ops.extend(diff(old[key], value, (*path, key)))
        return ops
    if old == new:
        return []
    return [{"op": "replace", "path": pointer(*path), "value": new}]


def patch(document: Any, ops: Iterable[Mapping[str, Any]]) -> Any:
    """在副本上应用补丁（只支持 add / replace / remove，够容器树用）。"""
    doc = copy.deepcopy(document)
    for op in ops:
        parts = [p.replace("~1", "/").replace("~0", "~") for p in op["path"].split("/")[1:]]
        if not parts:
            raise FlowError("不允许替换整份文档")
        target = doc
        for part in parts[:-1]:
            if not isinstance(target, dict) or part not in target:
                raise FlowError(f"补丁路径不存在：{op['path']}")
            target = target[part]
        last = parts[-1]
        if not isinstance(target, dict) or last in FORBIDDEN_KEYS:
            raise FlowError(f"补丁路径不合法：{op['path']}")
        if op["op"] == "add":
            if last in target:
                raise FlowError(f"重复新增：{op['path']}")
            target[last] = copy.deepcopy(op["value"])
        elif op["op"] == "replace":
            if last not in target:
                raise FlowError(f"替换不存在的键：{op['path']}")
            target[last] = copy.deepcopy(op["value"])
        elif op["op"] == "remove":
            if last not in target:
                raise FlowError(f"删除不存在的键：{op['path']}")
            del target[last]
        else:
            raise FlowError(f"不支持的补丁操作：{op['op']}")
    return doc


class Replica:
    """事件的接收端：按序号应用，重复的丢掉，缺号要求重取快照。

    网页用同样的规则，见 frontend/src/flowtree/core.ts。
    """

    def __init__(self) -> None:
        """还没有基线。"""
        self.state: State | None = None
        self.seq = -1

    def receive(self, envelope: Mapping[str, Any]) -> str:
        """收一条带序号的事件。

        Returns:
            "applied"、"duplicate"（已收过，丢弃）或 "resync"（缺号或基线不符，要重取快照）。
        """
        seq, event = envelope["seq"], envelope["event"]
        if event["type"] == "STATE_SNAPSHOT":
            if seq < self.seq:
                return "duplicate"
            if event["snapshot"].get("version") != seq:
                return "resync"
            self.state, self.seq = copy.deepcopy(event["snapshot"]), seq
            return "applied"
        if seq <= self.seq:
            return "duplicate"
        if self.state is None or seq != self.seq + 1 or event["base"] != self.state["version"]:
            return "resync"
        try:
            new = patch(self.state, event["delta"])
        except FlowError:
            return "resync"
        new["version"] = event["base"] + 1
        self.state, self.seq = new, seq
        return "applied"
