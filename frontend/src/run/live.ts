// 实时运行看板的状态：只读结构化事件（AG-UI 格式），不解析文字。
// 后端事件的种类和字段见 presales/domain/run_events.py；回放和实时运行共用这一份逻辑。

import type { AgEvent, RunEvent } from "../api";
import type { SectionState, StageState, Status } from "../demo/replay";

export type LiveSection = SectionState & {
  heading: string;
  chapter: string;
  han: number | null;
  target: number | null;
  problems: string[];
};

export type LiveCall = {
  call: string;
  role: string;
  chapter: string | null;
  seconds: number;
  slots: Record<string, number>;
  tokens: { input: number; output: number; cache_read: number };
  cost: number;
  at: number;
};

export type LiveState = {
  run: { status: "idle" | "running" | "finished" | "error"; error: string | null; filename: string | null };
  stages: { material: StageState; plan: StageState; figures: StageState; publish: StageState };
  sections: Record<string, LiveSection>;
  counters: { cost: number; han: number; passed: number; calls: number; tokens: number; cacheRead: number; figures: number };
  calls: LiveCall[];
  waves: number[];
  last: number | null;
};

const idle = (note = "等待"): StageState => ({ status: "idle", note });

export function emptyState(): LiveState {
  return {
    run: { status: "idle", error: null, filename: null },
    stages: { material: idle(), plan: idle(), figures: idle(), publish: idle() },
    sections: {},
    counters: { cost: 0, han: 0, passed: 0, calls: 0, tokens: 0, cacheRead: 0, figures: 0 },
    calls: [],
    waves: [],
    last: null,
  };
}

const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
const str = (v: unknown): string => (typeof v === "string" ? v : "");

function section(state: LiveState, key: string): LiveSection {
  state.sections[key] ??= {
    status: "idle", draft: 0, note: "等待", passedAt: null,
    heading: "", chapter: key[0] ?? "", han: null, target: null, problems: [],
  };
  return state.sections[key]!;
}

function stepped(state: LiveState, ag: AgEvent, started: boolean): void {
  const name = ag.stepName ?? "";
  const meta = ag.metadata ?? {};
  if (name.startsWith("section:")) {
    const s = section(state, name.slice("section:".length));
    if (started) {
      Object.assign(s, {
        status: "active" as Status,
        draft: num(meta.draft) ?? 1,
        note: `第 ${num(meta.draft) ?? 1} 稿写作中`,
        heading: str(meta.heading),
        chapter: str(meta.chapter) || s.chapter,
        target: num(meta.target),
      });
    } else {
      Object.assign(s, { status: "done" as Status, note: "已通过逐节检查", passedAt: ag.timestamp ?? null, han: num(meta.han), problems: [] });
      state.counters.passed += 1;
      state.counters.han += num(meta.han) ?? 0;
    }
  } else if (name === "material") {
    state.stages.material = started
      ? { status: "active", note: "取材中" }
      : { status: "done", note: `${num(meta.sections) ?? "—"} 节召回 ${num(meta.samples) ?? "—"} 条写法样板` };
  } else if (name === "plan") {
    if (started) state.stages.plan = { status: "active", note: "提炼要点、分配单元" };
    else {
      const orphans = Array.isArray(meta.orphans) ? meta.orphans.length : 0;
      state.stages.plan = {
        status: "done",
        note: `${num(meta.points) ?? "—"} 个要点${meta.reused ? "（复用）" : ""}${orphans ? `，${orphans} 节按须展开写` : ""}`,
      };
    }
  } else if (name === "stage:write" && !started) {
    state.stages.figures = { ...state.stages.figures, status: "done", note: `${state.counters.figures} 张` };
  } else if (name === "stage:publish") {
    if (started) state.stages.publish = { status: "active", note: "整章检查与发布" };
  }
}

function customised(state: LiveState, ag: AgEvent): void {
  const v = (ag.value ?? {}) as Record<string, unknown>;
  switch (ag.name) {
    case "section.draft": {
      const s = section(state, str(v.section));
      const rewrite = Array.isArray(v.rewrite) ? v.rewrite.length : 0;
      Object.assign(s, { status: "active" as Status, draft: num(v.draft) ?? s.draft, note: `第 ${num(v.draft)} 稿只重写 ${rewrite} 个单元` });
      break;
    }
    case "section.checked": {
      const s = section(state, str(v.section));
      const problems = Array.isArray(v.problems) ? v.problems.map(String) : [];
      if (v.outcome === "expand") {
        Object.assign(s, { status: "expanding" as Status, note: `${num(v.han)} / ${num(v.target)} 字，扩写一次`, problems });
      } else {
        Object.assign(s, { status: "returned" as Status, note: `第 ${num(v.draft)} 稿退回`, problems });
      }
      break;
    }
    case "model.call": {
      const tokens = (v.tokens ?? {}) as LiveCall["tokens"];
      const call: LiveCall = {
        call: str(v.call), role: str(v.role), chapter: (v.chapter as string | null) ?? null,
        seconds: num(v.seconds) ?? 0, slots: (v.slots ?? {}) as Record<string, number>,
        tokens: { input: tokens.input ?? 0, output: tokens.output ?? 0, cache_read: tokens.cache_read ?? 0 },
        cost: num(v.cost) ?? 0, at: ag.timestamp ?? 0,
      };
      state.calls.push(call);
      state.counters.calls += 1;
      state.counters.cost += call.cost;
      state.counters.tokens += call.tokens.input + call.tokens.output + call.tokens.cache_read;
      state.counters.cacheRead += call.tokens.cache_read;
      break;
    }
    case "figure":
      state.counters.figures += 1;
      state.stages.figures = { status: "active", note: `${state.counters.figures} 张${v.placeholder ? "（占位图）" : ""}` };
      break;
    case "wave.done":
      state.waves.push(num(v.wave) ?? state.waves.length + 1);
      break;
    case "gate.chapter":
      state.stages.publish = { status: "active", note: `第 ${str(v.chapter)} 章写后检查通过` };
      break;
    case "delivered":
      state.stages.publish = { status: "done", note: "Word 已交付" };
      state.run.filename = str(v.filename) || null;
      break;
  }
}

/** 吃进一条事件，返回新状态（不改入参）。只有文字、没有 ag 的旧事件直接跳过。 */
export function reduce(previous: LiveState, event: Pick<RunEvent, "ag">): LiveState {
  const ag = event.ag;
  if (!ag) return previous;
  const state: LiveState = structuredClone(previous);
  state.last = ag.timestamp ?? state.last;
  // 配图只在出图那一刻算“进行中”；下一条别的事件到来时退回“等待正文插图”
  if (state.stages.figures.status === "active" && !(ag.type === "CUSTOM" && ag.name === "figure")) {
    state.stages.figures = { ...state.stages.figures, status: "waiting" };
  }
  switch (ag.type) {
    case "RUN_STARTED":
      state.run = { ...state.run, status: "running", error: null };
      if (state.stages.material.status === "idle") state.stages.material = { status: "active", note: "建档" };
      break;
    case "RUN_FINISHED":
      state.run = { ...state.run, status: "finished" };
      break;
    case "RUN_ERROR":
      state.run = { ...state.run, status: "error", error: ag.message ?? null };
      break;
    case "STEP_STARTED":
      stepped(state, ag, true);
      break;
    case "STEP_FINISHED":
      stepped(state, ag, false);
      break;
    case "CUSTOM":
      customised(state, ag);
      break;
  }
  return state;
}

/** 一串事件的最终状态。 */
export function liveState(events: Pick<RunEvent, "ag">[]): LiveState {
  return events.reduce(reduce, emptyState());
}
