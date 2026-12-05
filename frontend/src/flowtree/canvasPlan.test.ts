import { expect, it } from "vitest";
import { stageBoxes, visibleStageBoxes } from "./canvasPlan";
import type { FlowNode, FlowState } from "./core";

function node(id: string, parent: string | null): FlowNode {
  return {
    id,
    parent,
    label: id,
    order: 0,
    kind: "group",
    layout: "column",
    origin: "test",
    status: "declared",
    attempt: 0,
  };
}
function fixture(items: string[], reserve = 2): FlowState {
  const nodes = [
    node("experiment", null),
    ...items.map((id) => node(id, "experiment")),
    node("chart", "experiment"),
  ];
  return {
    schema: "flowtree/1",
    version: 1,
    status: "running",
    edges: {},
    nodes: Object.fromEntries(nodes.map((n) => [n.id, n])),
    canvas: {
      schema: "canvas/1",
      stages: {
        experiment: { mode: "lanes", items, reserve, footer: "chart" },
      },
    },
  };
}
it("reserves stage width before tasks arrive and grows for a third branch", () => {
  expect(stageBoxes(fixture([]))[0]?.columns).toBe(2);
  const full = fixture(["A", "B", "C"]);
  const [box] = stageBoxes(full);
  expect(box?.columns).toBe(3);
  expect(box?.footer?.id).toBe("chart");
  full.nodes.A!.status = "returned";
  expect(stageBoxes(full)[0]?.columns).toBe(3);
});
it("bounds reservations and falls back for an invalid member", () => {
  expect(stageBoxes(fixture([], 100))[0]?.columns).toBe(4);
  const state = fixture(["A"]);
  delete state.nodes.A;
  expect(stageBoxes(state)[0]?.mode).toBe("stack");
});

it("keeps the shell empty until work begins and never invents a second lane", () => {
  const tree = fixture(["A"]);
  expect(visibleStageBoxes(tree)[0]).toMatchObject({
    columns: 2,
    items: [],
    footer: undefined,
  });
  tree.nodes.A!.status = "planned";
  expect(visibleStageBoxes(tree)[0]?.items.map((n) => n.id)).toEqual(["A"]);
  tree.nodes.figure = { ...node("figure", "chart"), status: "planned" };
  expect(visibleStageBoxes(tree)[0]?.footer?.id).toBe("chart");
});

it("reveals a merge target after its inputs, without drawing future tasks", () => {
  const tree = fixture(["input", "brief", "web"]);
  tree.canvas = {
    schema: "canvas/1",
    stages: {
      experiment: { mode: "merge", items: ["input", "brief", "web"] },
    },
  };
  for (const source of ["input", "web"]) {
    tree.edges[source] = { id: source, source, target: "brief" };
  }
  tree.nodes.brief!.status = "planned";
  const ids = () => visibleStageBoxes(tree)[0]?.items.map((n) => n.id);
  expect(ids()).toEqual([]);
  tree.nodes.input!.status = "running";
  expect(ids()).toEqual(["input"]);
  tree.nodes.input!.status = "done";
  tree.nodes.web!.status = "skipped";
  expect(ids()).toEqual(["input", "brief", "web"]);
});
