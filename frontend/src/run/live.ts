// 实时运行看板的状态：只读结构化事件（AG-UI 格式），不解析文字。
// 后端事件的种类和字段见 presales/domain/run_events.py；回放和实时运行共用这一份逻辑。

import type { AgEvent, RunEvent } from "../api";
import type { SectionState, StageState, Status } from "../demo/replay";

export type LiveDraft = {
  draft: number;
  outcome: "returned" | "expand" | "passed" | "released";
  han: number | null;
  target: number | null;
  problems: string[];
};

export type LiveSection = SectionState & {
  heading: string;
  chapter: string;
  han: number | null;
  target: number | null;
  problems: string[];
  points: string[];
  expand: string[];
  drafts: LiveDraft[];
  activeSince: number | null;
  startedAt: number | null;
  excerpt: string;
  partial?: { draft: number; parts: string[] };
};

export type Span = { start: number | null; end: number | null };

export type LiveCall = {
  call: string;
  role: string;
  section: string | null;
  draft: number | null;
  continued: boolean;
  seconds: number;
  slots: Record<string, number>;
  tokens: { input: number; output: number; cache_read: number };
  cost: number;
  at: number;
};

export type FeedItem = { at: number; label: string; message: string };

export type LiveState = {
  run: { status: "idle" | "running" | "finished" | "error"; error: string | null; filename: string | null };
  stages: { material: StageState; plan: StageState; figures: StageState; publish: StageState };
  sections: Record<string, LiveSection>;
  counters: { cost: number; han: number; passed: number; calls: number; tokens: number; cacheRead: number; figures: number };
  calls: LiveCall[];
  waves: number[];
  feed: FeedItem[];
  first: number | null;
  last: number | null;
  structured: number;
  /** 各步骤起止时间（毫秒），给悬停摘要算耗时。 */
  timing: { material: Span; plan: Span; write: Span; publish: Span; waves: Record<number, number> };
  plan: { points: number | null; units: Record<string, number>; planned: number | null; orphans: string[]; rejected: number; reused: boolean };
  material: { sections: number | null; samples: number | null; facts: number | null; customerText: boolean | null };
  figures: { floor: number | null; fixedPlanned: number | null; fixed: number; inline: number; placeholder: number; reused: number };
  gates: string[];
  publishSteps: { step: string; exit: number }[];
};

const FEED_SIZE = 8;
const idle = (note = "等待"): StageState => ({ status: "idle", note });

export function emptyState(): LiveState {
  return {
    run: { status: "idle", error: null, filename: null },
    stages: { material: idle(), plan: idle(), figures: idle(), publish: idle() },
    sections: {},
    counters: { cost: 0, han: 0, passed: 0, calls: 0, tokens: 0, cacheRead: 0, figures: 0 },
    calls: [],
    waves: [],
    feed: [],
    first: null,
    last: null,
    structured: 0,
    timing: { material: span(), plan: span(), write: span(), publish: span(), waves: {} },
    plan: { points: null, units: {}, planned: null, orphans: [], rejected: 0, reused: false },
    material: { sections: null, samples: null, facts: null, customerText: null },
    figures: { floor: null, fixedPlanned: null, fixed: 0, inline: 0, placeholder: 0, reused: 0 },
    gates: [],
    publishSteps: [],
  };
}

function span(): Span {
  return { start: null, end: null };
}

const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
const str = (v: unknown): string => (typeof v === "string" ? v : "");
const strings = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);

function section(state: LiveState, key: string): LiveSection {
  state.sections[key] ??= {
    status: "idle", draft: 0, note: "等待", passedAt: null,
    heading: "", chapter: key[0] ?? "", han: null, target: null, problems: [],
    points: [], expand: [], drafts: [], activeSince: null, startedAt: null, excerpt: "",
  };
  return state.sections[key]!;
}

function stepped(state: LiveState, ag: AgEvent, at: number, started: boolean): void {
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
        activeSince: at,
        startedAt: s.startedAt ?? at,
      });
    } else {
      const han = num(meta.han);
      const draft = num(meta.draft) ?? s.draft;
      if (!s.drafts.some(d => d.draft === draft && d.outcome === "released"))
        s.drafts.push({ draft, outcome: "passed", han, target: num(meta.target), problems: [] });
      Object.assign(s, {
        status: "done" as Status, note: "已通过逐节检查", passedAt: at, han, problems: [],
        excerpt: str(meta.excerpt), activeSince: null,
      });
      state.counters.passed += 1;
      state.counters.han += han ?? 0;
    }
  } else if (name === "material") {
    state.timing.material[started ? "start" : "end"] = at;
    if (!started) Object.assign(state.material, { sections: num(meta.sections), samples: num(meta.samples) });
    state.stages.material = started
      ? { status: "active", note: "取材中" }
      : { status: "done", note: `${num(meta.sections) ?? "—"} 节召回 ${num(meta.samples) ?? "—"} 条写法样板` };
  } else if (name === "plan") {
    state.timing.plan[started ? "start" : "end"] = at;
    if (!started) {
      Object.assign(state.plan, {
        points: num(meta.points),
        units: (meta.units ?? {}) as Record<string, number>,
        planned: num(meta.planned_chars),
        orphans: strings(meta.orphans),
        reused: Boolean(meta.reused),
      });
    }
    if (started) state.stages.plan = { status: "active", note: "提炼要点、分配单元" };
    else {
      const orphans = Array.isArray(meta.orphans) ? meta.orphans.length : 0;
      state.stages.plan = {
        status: "done",
        note: `${num(meta.points) ?? "—"} 个要点${meta.reused ? "（复用）" : ""}${orphans ? `，${orphans} 节按须展开写` : ""}`,
      };
      const plan = (meta.sections ?? {}) as Record<string, { heading?: unknown; points?: unknown; expand?: unknown }>;
      for (const [key, row] of Object.entries(plan)) {
        const s = section(state, key);
        Object.assign(s, { points: strings(row.points), expand: strings(row.expand) });
        if (!s.heading) s.heading = str(row.heading);
      }
    }
  } else if (name === "stage:write" && started) {
    state.timing.write.start ??= at;
  } else if (name === "stage:write" && !started) {
    state.timing.write.end = at;
    state.stages.figures = { ...state.stages.figures, status: "done", note: `${state.counters.figures} 张` };
  } else if (name === "stage:publish" && started) {
    state.timing.publish.start ??= at;
    state.stages.publish = { status: "active", note: "整章检查与发布" };
  }
}

function customised(state: LiveState, ag: AgEvent, at: number): void {
  const v = (ag.value ?? {}) as Record<string, unknown>;
  switch (ag.name) {
    case "section.text": {
      const s = section(state, str(v.section));
      const draft = num(v.draft);
      const part = num(v.part);
      if (!draft || draft !== s.draft || part === null || part < 0 || !Number.isInteger(part)) break;
      if (s.partial?.draft !== draft) s.partial = { draft, parts: [] };
      const parts = s.partial.parts;
      parts[part] = (v.reset ? "" : parts[part] ?? "") + str(v.text);
      break;
    }
    case "section.draft": {
      const s = section(state, str(v.section));
      const rewrite = Array.isArray(v.rewrite) ? v.rewrite.length : 0;
      Object.assign(s, {
        status: "active" as Status, draft: num(v.draft) ?? s.draft, activeSince: at,
        note: `第 ${num(v.draft)} 稿只重写 ${rewrite} 个单元`,
      });
      break;
    }
    case "section.checked": {
      const s = section(state, str(v.section));
      const problems = strings(v.problems);
      const expand = v.outcome === "expand";
      const draft = num(v.draft) ?? s.draft;
      s.drafts = s.drafts.filter(d => d.draft !== draft);
      s.drafts.push({ draft, outcome: v.outcome === "released" ? "released" : expand ? "expand" : "returned", han: num(v.han), target: num(v.target), problems });
      Object.assign(s, expand
        ? { status: "expanding" as Status, note: `${num(v.han)} / ${num(v.target)} 字，扩写一次`, problems }
        : { status: "returned" as Status, note: `第 ${num(v.draft)} 稿退回`, problems });
      break;
    }
    case "model.call": {
      const tokens = (v.tokens ?? {}) as Partial<LiveCall["tokens"]>;
      const call: LiveCall = {
        call: str(v.call), role: str(v.role), section: (v.section as string | null) ?? null,
        draft: num(v.draft), continued: Boolean(v.continued), seconds: num(v.seconds) ?? 0,
        slots: (v.slots ?? {}) as Record<string, number>,
        tokens: { input: tokens.input ?? 0, output: tokens.output ?? 0, cache_read: tokens.cache_read ?? 0 },
        cost: num(v.cost) ?? 0, at,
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
      state.figures[v.inline ? "inline" : "fixed"] += 1;
      if (v.placeholder) state.figures.placeholder += 1;
      if (v.reused) state.figures.reused += 1;
      state.stages.figures = { status: "active", note: `${state.counters.figures} 张${v.placeholder ? "（占位图）" : ""}` };
      break;
    case "wave.done": {
      const wave = num(v.wave) ?? state.waves.length + 1;
      state.waves.push(wave);
      state.timing.waves[wave] = at;
      break;
    }
    case "figures.planned":
      Object.assign(state.figures, { floor: num(v.floor), fixedPlanned: num(v.fixed) });
      break;
    case "context.routed":
      Object.assign(state.material, { facts: num(v.facts), customerText: Boolean(v.customer_text) });
      break;
    case "plan.rejected":
      state.plan.rejected += 1;
      state.stages.plan = { status: "returned", note: `第 ${num(v.attempt)} 次规划未通过校验，重试` };
      break;
    case "gate.chapter":
      state.gates.push(str(v.chapter));
      state.stages.publish = { status: "active", note: `第 ${str(v.chapter)} 章写后检查通过` };
      break;
    case "publish.step":
      state.publishSteps.push({ step: str(v.step), exit: num(v.exit) ?? 0 });
      break;
    case "delivered":
      state.timing.publish.end = at;
      state.stages.publish = { status: "done", note: "Word 已交付" };
      state.run.filename = str(v.filename) || null;
      break;
  }
}

/** 事件发生的毫秒时间：结构化事件用它的 timestamp，旧事件用文字时间。 */
export function eventTime(event: Pick<RunEvent, "ag" | "time">): number {
  return event.ag?.timestamp ?? (event.time ? Date.parse(event.time) : 0);
}

/** 吃进一条事件，返回新状态（不改入参）。只有文字的事件只进事件流，不改流程状态。 */
export function reduce(previous: LiveState, event: Partial<RunEvent>): LiveState {
  if (!event.ag && !event.message) return previous;
  return applyRunEvent(structuredClone(previous), event);
}

function applyRunEvent(state: LiveState, event: Partial<RunEvent>): LiveState {
  const ag = event.ag;
  const at = eventTime({ ag, time: event.time ?? "" });

  if (event.message) state.feed = [{ at, label: event.label ?? "", message: event.message }, ...state.feed].slice(0, FEED_SIZE);
  if (at) {
    state.first ??= at;
    state.last = at;
  }
  if (!ag) return state;
  state.structured += 1;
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
      stepped(state, ag, at, true);
      break;
    case "STEP_FINISHED":
      stepped(state, ag, at, false);
      break;
    case "CUSTOM":
      customised(state, ag, at);
      break;
  }
  return state;
}

/** 一串事件的最终状态。 */
export function liveState(events: Partial<RunEvent>[]): LiveState {
  return events.reduce(applyRunEvent, emptyState());
}
