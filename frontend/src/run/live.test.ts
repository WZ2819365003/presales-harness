import { describe, expect, it } from "vitest";
import type { RunEvent } from "../api";
import { textSectionStates } from "../demo/replay";
import { emptyState, liveState, reduce } from "./live";
import raw from "./replay-events.json";

// 一次完整回放运行的真实事件（tests/integration/test_stages_replay.py 生成）
const events = raw as unknown as RunEvent[];
const KEYS = ["11", "12", "21", "22", "31", "32", "41", "42"];

describe("实时看板只靠结构化事件还原状态", () => {
  it("逐条吃事件时，每一步的小节状态和按文字推出的完全一致", () => {
    let state = emptyState();
    events.forEach((event, i) => {
      state = reduce(state, event);
      const text = textSectionStates(KEYS, events.slice(0, i + 1).map((e) => ({ t: 0, label: e.label, message: e.message })));
      for (const key of KEYS) {
        const live = state.sections[key] ?? { status: "idle", draft: 0 };
        expect({ key, at: i, status: live.status, draft: live.draft }).toEqual({
          key, at: i, status: text[key]!.status, draft: text[key]!.draft,
        });
      }
    });
  });

  it("结束时：运行完成、8 节通过、调用和图数与事件一致", () => {
    const s = liveState(events);
    const calls = events.filter((e) => e.ag?.name === "model.call").length;
    expect(s.run.status).toBe("finished");
    expect(s.run.filename).toMatch(/\.docx$/);
    expect(s.counters.passed).toBe(8);
    expect(s.counters.calls).toBe(calls);
    expect(s.counters.figures).toBe(events.filter((e) => e.ag?.name === "figure").length);
    expect(s.stages.plan.status).toBe("done");
    expect(s.stages.publish.status).toBe("done");
    expect(s.waves).toEqual([1, 2]);
    expect(Object.values(s.sections).every((x) => x.heading)).toBe(true);
  });

  it("中途状态：41 第 1 稿退回时带着检查问题", () => {
    const at = events.findIndex((e) => e.ag?.name === "section.checked" && (e.ag.value as { section: string }).section === "41");
    const s = liveState(events.slice(0, at + 1));
    expect(s.sections["41"]?.status).toBe("returned");
    expect(s.sections["41"]?.problems.length).toBeGreaterThan(0);
    expect(s.run.status).toBe("running");
  });

  it("只有文字的旧事件被跳过，不影响状态", () => {
    const before = emptyState();
    expect(reduce(before, { ag: undefined })).toBe(before);
  });
});

it("keeps the release decision when a returned draft is accepted as a preliminary version", () => {
  let state = emptyState();
  for (const outcome of ["returned", "released"]) {
    state = reduce(state, { ag: { type: "CUSTOM", name: "section.checked",
      value: { section: "41", draft: 3, outcome, problems: ["留待修订"] } } });
  }
  state = reduce(state, { ag: { type: "STEP_FINISHED", stepName: "section:41", metadata: { draft: 3 } } });
  expect(state.sections["41"]?.drafts.map(d => [d.draft, d.outcome])).toEqual([[3, "released"]]);
});

it("assembles this draft's streamed batches and resets a retried model response", () => {
  let s = reduce(emptyState(), { ag: { type: "STEP_STARTED", stepName: "section:21", metadata: { draft: 1 } } });
  for (const [part, reset, text, draft] of [[0,true,"首",1],[0,false,"段",1],[1,true,"旧",1],[1,true,"续写",1],[1,false,"错误稿次",2]]) {
    s = reduce(s, {ag: {type: "CUSTOM", name: "section.text", value: {section:"21", part, reset, text, draft}}});
  }
  expect(s.sections["21"]?.partial?.parts).toEqual(["首段", "续写"]);
});
