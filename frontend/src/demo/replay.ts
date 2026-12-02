// 回放：给定时间 t，从真实运行记录推出每个节点、计数和事件的状态。纯函数，页面只负责画。

export type DemoEvent = { t: number; label: string; message: string; detail: string };
export type DemoCall = {
  call: string;
  role: string;
  section: string | null;
  attempt: number | null;
  start: number;
  end: number;
  seconds: number;
  continued: boolean | null;
  slots: Record<string, number>;
  tokens: { input: number; output: number; cache_read: number };
  cost: number;
};
export type DemoAttempt = {
  attempt: number;
  problems: string[];
  target: number | null;
  han: number | null;
  units: string[];
  figures_required: number | null;
  figures_marked: number | null;
};
export type DemoSection = {
  key: string;
  heading: string;
  points: string[];
  expand: string[];
  skip: string[];
  units: string[];
  facts: number;
  sources: number;
  shared_chars: number;
  focus_chars: number;
  han: number;
  excerpt: string;
  attempts: DemoAttempt[];
};
export type DemoData = {
  meta: {
    id: string;
    name: string;
    customer: string;
    target: number;
    writer: string;
    budget: number;
    duration: number;
    source: string;
  };
  events: DemoEvent[];
  calls: DemoCall[];
  points: number;
  sections: Record<string, DemoSection>;
  figures: { slot: string; caption: string; placeholder: boolean }[];
  score: {
    runs: { total: number; dims: Record<string, number> }[];
    weights: Record<string, number>;
    summary: string;
    issues: { severity: string; problem: string }[];
  };
  facts_check: { kept: number; total: number; baseline_kept: number };
};

/** waiting：已开始但此刻没在干活（如固定图已出、等正文插图）。 */
export type Status = "idle" | "waiting" | "active" | "returned" | "expanding" | "done";

export type SectionState = {
  status: Status;
  draft: number;
  note: string;
  passedAt: number | null;
};

export type StageState = { status: Status; note: string };

export type ReplayState = {
  t: number;
  finished: boolean;
  sections: Record<string, SectionState>;
  stages: { material: StageState; plan: StageState; figures: StageState; publish: StageState; score: StageState };
  counters: { cost: number; han: number; passed: number; calls: number; tokens: number; cacheRead: number; figures: number };
  activeCalls: DemoCall[];
  recent: DemoEvent[];
  focus: string | null;
};

const START = /开始 (\d\d) .*第 (\d+) 稿/;
const PASS = /^(\d\d) 已通过逐节检查/;
const RETURN = /^(\d\d) 第 (\d+) 稿退回/;
const REWRITE = /^(\d\d) 第 (\d+) 稿只重写：(.*)$/;
const EXPAND = /^(\d\d) 约 (\d+) 字，目标约 (\d+) 字/;

/** 时间 t 之前的事件（含 t）。 */
export function eventsUntil(data: DemoData, t: number): DemoEvent[] {
  return data.events.filter((e) => e.t <= t);
}

function sectionStates(data: DemoData, seen: DemoEvent[]): Record<string, SectionState> {
  return textSectionStates(Object.keys(data.sections), seen);
}

/** 从事件文字推出各节状态（录制数据没有结构化事件时用；实时看板改用 run/live.ts）。 */
export function textSectionStates(
  keys: string[],
  seen: { t: number; label: string; message: string }[],
): Record<string, SectionState> {
  const states: Record<string, SectionState> = {};
  for (const key of keys) {
    states[key] = { status: "idle", draft: 0, note: "等待", passedAt: null };
  }
  for (const e of seen) {
    let m: RegExpMatchArray | null;
    const s = (key: string) => states[key];
    if (e.label === "写作" && (m = e.message.match(START)) && s(m[1]!)) {
      Object.assign(s(m[1]!)!, { status: "active", draft: Number(m[2]), note: `第 ${m[2]} 稿写作中` });
    } else if (e.label === "写作" && (m = e.message.match(REWRITE)) && s(m[1]!)) {
      Object.assign(s(m[1]!)!, { status: "active", draft: Number(m[2]), note: `第 ${m[2]} 稿只重写 ${m[3]!.split("、").length} 个单元` });
    } else if (e.label === "退改" && (m = e.message.match(RETURN)) && s(m[1]!)) {
      Object.assign(s(m[1]!)!, { status: "returned", note: `第 ${m[2]} 稿退回` });
    } else if (e.label === "篇幅" && (m = e.message.match(EXPAND)) && s(m[1]!)) {
      Object.assign(s(m[1]!)!, { status: "expanding", note: `${m[2]} / ${m[3]} 字，扩写一次` });
    } else if (e.label === "写作" && (m = e.message.match(PASS)) && s(m[1]!)) {
      Object.assign(s(m[1]!)!, { status: "done", note: "已通过逐节检查", passedAt: e.t });
    }
  }
  return states;
}

function stageStates(data: DemoData, seen: DemoEvent[], t: number): ReplayState["stages"] {
  const has = (label: string, text = "") => seen.some((e) => e.label === label && e.message.includes(text));
  const planFailed = seen.filter((e) => e.label === "规划" && e.message.includes("未通过")).length;
  const planned = seen.find((e) => e.label === "规划" && e.message.startsWith("提炼"));
  const figures = seen.filter((e) => e.label === "生图").length;
  const writeDone = has("阶段", "write阶段完成");
  const hooks = seen.filter((e) => e.label === "Hook").length;
  const delivered = has("交付");
  const finished = t >= data.meta.duration;
  return {
    material: has("取材")
      ? { status: has("上下文") ? "done" : "active", note: has("上下文") ? "原文 + 已核验事实分到 8 节" : "召回 22 条写法样板" }
      : { status: has("建档") ? "active" : "idle", note: "建档" },
    plan: planned
      ? { status: "done", note: `${data.points} 个要点${planFailed ? `，重试 ${planFailed} 次` : ""}` }
      : { status: has("取材") ? (planFailed ? "returned" : "active") : "idle", note: planFailed ? "第 1 次未通过校验，重试" : "提炼要点、分配单元" },
    figures: {
      status: writeDone
        ? "done"
        : seen.some((e) => e.label === "生图" && t - e.t < 3)
          ? "active"
          : figures
            ? "waiting"
            : "idle",
      note: figures ? `${figures} 张（占位图）${writeDone ? "" : "，等正文插图"}` : "等待",
    },
    publish: {
      status: delivered ? "done" : writeDone ? "active" : "idle",
      note: delivered ? "Word 已交付" : hooks ? `${hooks} / 4 章写后检查通过` : "等待",
    },
    score: { status: finished ? "done" : "idle", note: finished ? "3 次评分平均" : "交付后评分" },
  };
}

/** 回放的核心：t 时刻的全部状态。 */
export function stateAt(data: DemoData, t: number): ReplayState {
  const seen = eventsUntil(data, t);
  const sections = sectionStates(data, seen);
  const ended = data.calls.filter((c) => c.end <= t);
  const started = data.calls.filter((c) => c.start <= t);
  const activeCalls = data.calls.filter((c) => c.start <= t && t < c.end);
  const passed = Object.values(sections).filter((s) => s.status === "done").length;
  const han = Object.entries(sections)
    .filter(([, s]) => s.status === "done")
    .reduce((sum, [key]) => sum + (data.sections[key]?.han ?? 0), 0);
  const focus =
    [...activeCalls].reverse().find((c) => c.section)?.section ??
    [...seen].reverse().map((e) => e.message.match(/(\d\d)/)?.[1]).find((k) => k && data.sections[k]) ??
    null;
  return {
    t,
    finished: t >= data.meta.duration,
    sections,
    stages: stageStates(data, seen, t),
    counters: {
      cost: ended.reduce((s, c) => s + c.cost, 0),
      han,
      passed,
      calls: started.length,
      tokens: ended.reduce((s, c) => s + c.tokens.input + c.tokens.output + c.tokens.cache_read, 0),
      cacheRead: ended.reduce((s, c) => s + c.tokens.cache_read, 0),
      figures: seen.filter((e) => e.label === "生图").length,
    },
    activeCalls,
    recent: seen.slice(-6).reverse(),
    focus,
  };
}

/** 秒数 → mm:ss。 */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

/** 三次评分的平均（总分与各维度）。 */
export function averageScore(data: DemoData): { total: number; dims: Record<string, number> } {
  const runs = data.score.runs;
  const dims: Record<string, number> = {};
  for (const key of Object.keys(data.score.weights)) {
    dims[key] = runs.reduce((s, r) => s + (r.dims[key] ?? 0), 0) / runs.length;
  }
  return { total: runs.reduce((s, r) => s + r.total, 0) / runs.length, dims };
}
