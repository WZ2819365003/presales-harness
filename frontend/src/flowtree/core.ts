// 容器树的接收端：和后端 presales/flowtree/core.py 的 Replica 同一套规则。
// 这里只有“怎么把事件变成树”，没有任何具体工作流的业务（售前、电价预测都一样渲染）。

export type FlowStatus = "declared" | "planned" | "running" | "returned" | "done" | "failed" | "skipped" | "reused";
export type RunStatus = "declared" | "running" | "done" | "failed";

export type FlowMessage = { code: string; text: string; params?: Record<string, unknown> };

export type FlowNode = {
  id: string;
  parent: string | null;
  kind: "stage" | "group" | "task";
  label: string;
  order: number;
  layout: "row" | "column";
  origin: string;
  status: FlowStatus;
  attempt: number;
  message?: FlowMessage;
  meta?: Record<string, unknown>;
};

export type FlowEdge = { id: string; source: string; target: string };

export type FlowState = {
  schema: string;
  canvas?: unknown;
  version: number;
  status: RunStatus;
  /** 有来源事件没能投影时出现：树落后于实际执行，等后端重建。 */
  sync?: { status: string; error?: string; at?: number };
  nodes: Record<string, FlowNode>;
  edges: Record<string, FlowEdge>;
};

export type PatchOp = { op: "add" | "replace" | "remove"; path: string; value?: unknown };

export type FlowEvent =
  | { type: "STATE_SNAPSHOT"; snapshot: FlowState }
  | { type: "STATE_DELTA"; base: number; delta: PatchOp[] };

export type Envelope = { flow?: string; seq: number; event: FlowEvent };

export type Outcome = "applied" | "duplicate" | "resync";

const FORBIDDEN = new Set(["__proto__", "constructor", "prototype"]);

/** RFC 6902 补丁（add / replace / remove），应用在副本上；任何一步不合法就抛错、原文不变。 */
export function applyPatch<T>(doc: T, ops: PatchOp[]): T {
  const out = structuredClone(doc) as Record<string, unknown>;
  for (const op of ops) {
    const parts = op.path.split("/").slice(1).map((p) => p.replace(/~1/g, "/").replace(/~0/g, "~"));
    if (parts.length === 0) throw new Error("不允许替换整份文档");
    let target: Record<string, unknown> = out;
    for (const part of parts.slice(0, -1)) {
      const next = Object.hasOwn(target, part) ? target[part] : undefined;
      if (typeof next !== "object" || next === null) throw new Error(`补丁路径不存在：${op.path}`);
      target = next as Record<string, unknown>;
    }
    const last = parts[parts.length - 1]!;
    if (FORBIDDEN.has(last)) throw new Error(`补丁路径不合法：${op.path}`);
    const has = Object.hasOwn(target, last);
    if (op.op === "add") {
      if (has) throw new Error(`重复新增：${op.path}`);
      target[last] = structuredClone(op.value);
    } else if (op.op === "replace") {
      if (!has) throw new Error(`替换不存在的键：${op.path}`);
      target[last] = structuredClone(op.value);
    } else if (op.op === "remove") {
      if (!has) throw new Error(`删除不存在的键：${op.path}`);
      delete target[last];
    } else {
      throw new Error(`不支持的补丁操作：${(op as PatchOp).op}`);
    }
  }
  return out as T;
}

export type Replica = { state: FlowState | null; seq: number };

export const emptyReplica: Replica = { state: null, seq: -1 };

/**
 * 收一条带序号的事件（纯函数，返回新副本）：
 * 快照不比现有旧就整份替换；增量必须正好是下一号、基线版本对得上，否则要求重取快照；收过的丢掉。
 */
export function receive(replica: Replica, envelope: Envelope): [Replica, Outcome] {
  const { seq, event } = envelope;
  if (event.type === "STATE_SNAPSHOT") {
    if (seq < replica.seq) return [replica, "duplicate"];
    if (event.snapshot.version !== seq) return [replica, "resync"];
    return [{ state: event.snapshot, seq }, "applied"];
  }
  if (seq <= replica.seq) return [replica, "duplicate"];
  if (!replica.state || seq !== replica.seq + 1 || event.base !== replica.state.version) return [replica, "resync"];
  try {
    const next = applyPatch(replica.state, event.delta);
    next.version = event.base + 1;
    return [{ state: next, seq }, "applied"];
  } catch {
    return [replica, "resync"];
  }
}

/** 某节点的子节点，按 order 排。 */
export function childrenOf(state: FlowState, id: string | null): FlowNode[] {
  return Object.values(state.nodes)
    .filter((n) => n.parent === id)
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
}
