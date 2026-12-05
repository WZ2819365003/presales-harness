import { expect, it } from "vitest";
import { emptyState, reduce } from "../run/live";
import { filesAtCursor, replayFrames } from "./boardReplay";
import type { FlowState } from "./core";

it("seeking backward restores the shell and hides future outputs", () => {
  const shell: FlowState = { schema: "flowtree/1", version: 1, status: "declared", nodes: {}, edges: {} };
  const frames = replayFrames({ shell, frames: [{ seq: 1, at: 2, label: "执行", delta: [
    { op: "replace", path: "/status", value: "running" },
  ] }] });
  expect(frames[1]!.tree.status).toBe("running");
  expect(frames[0]!.tree.status).toBe("declared");
  const files = { "11": { 1: "first.md", 2: "second.md" } };
  const before = emptyState();
  const after = reduce(before, { ag: { type: "CUSTOM", name: "section.checked", value: {
    section: "11", draft: 1, outcome: "expand",
  } } });
  expect(filesAtCursor(files, after)).toEqual({ "11": { 1: "first.md" } });
  expect(filesAtCursor(files, before)).toEqual({});
});
