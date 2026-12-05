import { applyPatch, type FlowState, type PatchOp } from "./core";
import type { LiveState } from "../run/live";

export type ReplayData = {
  shell: FlowState;
  frames: { at: number; seq: number; label: string; delta: PatchOp[] }[];
};

export function replayFrames(data: ReplayData) {
  let tree = data.shell;
  const frames = [{ at: 0, seq: -1, label: "任务开场", tree }];
  for (const frame of data.frames) {
    if (frame.delta.length) tree = applyPatch(tree, frame.delta);
    frames.push({ at: frame.at, seq: frame.seq, label: frame.label, tree });
  }
  return frames;
}

// Archive indexes contain the whole run. Expose a file only after that draft's recorded check.
export function filesAtCursor(files: Record<string, Record<number, string>>, live: LiveState) {
  const visible: typeof files = {};
  for (const [key, section] of Object.entries(live.sections)) {
    for (const { draft } of section.drafts) {
      const filename = files[key]?.[draft];
      if (filename) (visible[key] ??= {})[draft] = filename;
    }
  }
  return visible;
}
