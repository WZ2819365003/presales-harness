import { childrenOf, type FlowNode, type FlowState } from "./core";

type Mode = "stack" | "merge" | "lanes" | "summary";
export type StageBox = {
  root: FlowNode;
  mode: Mode;
  items: FlowNode[];
  footer?: FlowNode;
  columns: number;
  rows?: string[];
};

function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

/** Only direct members and the stage itself can appear in a stage. Unusable proposals fall back locally. */
export function stageBoxes(state: FlowState): StageBox[] {
  const plan = record(state.canvas);
  const proposals = plan.schema === "canvas/1" ? record(plan.stages) : {};
  return childrenOf(state, null).map((root) => {
    const kids = childrenOf(state, root.id);
    const fallback: StageBox = {
      root,
      mode: "stack",
      items: kids.length ? kids : [root],
      columns: 1,
    };
    const p = record(proposals[root.id]);
    if (
      !["stack", "merge", "lanes", "summary"].includes(String(p.mode)) ||
      !Array.isArray(p.items)
    )
      return fallback;
    const members = new Map([root, ...kids].map((n) => [n.id, n]));
    if (
      new Set(p.items).size !== p.items.length ||
      p.items.some((id) => !members.has(id))
    )
      return fallback;
    const items = p.items.map((id) => members.get(id)!);
    if (p.mode === "merge") {
      if (items.length !== 3) return fallback;
      const edges = Object.values(state.edges);
      if (
        ![items[0]!, items[2]!].every((source) =>
          edges.some(
            (edge) => edge.source === source.id && edge.target === items[1]!.id,
          ),
        )
      )
        return fallback;
    }
    if (p.mode === "summary" && items.length !== 1) return fallback;
    if (p.mode !== "lanes" && !items.length) return fallback;
    const footer =
      typeof p.footer === "string" ? members.get(p.footer) : undefined;
    if (p.footer !== undefined && (!footer || p.mode !== "lanes"))
      return fallback;
    if (footer && (footer.id === root.id || items.includes(footer)))
      return fallback;
    const reserve =
      typeof p.reserve === "number" && Number.isInteger(p.reserve)
        ? Math.min(4, Math.max(1, p.reserve))
        : 1;
    return {
      root,
      mode: p.mode as Mode,
      items,
      footer,
      columns: p.mode === "lanes" ? Math.max(items.length, reserve) : 1,
    };
  });
}

// A merge target can be declared "planned" in the baseline before its inputs exist.
// Keep its position reserved until those inputs have actually produced their results.
export function visibleStageBoxes(state: FlowState): StageBox[] {
  const edges = Object.values(state.edges);
  const finished = new Set(["done", "reused", "skipped"]);
  function visible(node: FlowNode): boolean {
    if (node.status !== "declared") return true;
    return childrenOf(state, node.id).some(visible);
  }
  return stageBoxes(state).map((box) => ({
    ...box,
    rows: box.mode === "merge" ? box.items.map(n => n.id) : undefined,
    items: box.items.filter((node) => {
      if (box.mode === "merge" && node.status === "planned") {
        return edges
          .filter((e) => e.target === node.id)
          .every((e) => finished.has(state.nodes[e.source]?.status ?? ""));
      }
      // A stage used as its own summary card needs a real status of its own.
      return node.id === box.root.id
        ? node.status !== "declared"
        : visible(node);
    }),
    footer: box.footer && visible(box.footer) ? box.footer : undefined,
  }));
}
