// 实时状态（结构化事件推出来的）→ 看板显示模型。悬停摘要只放执行情况，不放上下文。

import {
  CHAPTERS,
  duration,
  WAVES,
  waveStatus,
  type BoardModel,
  type BoardSection,
  type Card,
  type PanelModel,
  type SummaryRow,
} from "../board/model";
import type { LiveSection, LiveState } from "./live";

const OUTCOME = { returned: "退回", expand: "扩写", passed: "通过", released: "按初稿放行" } as const;

function yuan(n: number): string {
  return `¥${n.toFixed(2)}`;
}

function since(start: number | null, end: number | null, now: number): string {
  return start === null ? "—" : duration((end ?? now) - start);
}

function sectionRow(state: LiveState, key: string, now: number): BoardSection {
  const s: LiveSection | undefined = state.sections[key];
  if (!s) {
    return { key, heading: "", status: "idle", note: "等待", draft: 0, han: null, target: null, summary: [{ label: "状态", value: "等待规划后开写" }] };
  }
  const calls = state.calls.filter((c) => c.section === key);
  const summary: SummaryRow[] = [
    { label: "状态", value: s.note, tone: s.status === "done" ? "ok" : s.status === "active" ? "live" : s.status === "idle" ? undefined : "warn" },
    { label: "已用时", value: since(s.startedAt, s.passedAt, now) },
    ...s.drafts.map((d) => ({
      label: `第 ${d.draft} 稿`,
      value: `${OUTCOME[d.outcome]}${d.han ? ` · ${d.han.toLocaleString()} 字` : ""}${d.problems[0] ? ` · ${d.problems.length} 个问题` : ""}`,
      tone: (d.outcome === "passed" ? "ok" : "warn") as SummaryRow["tone"],
    })),
    { label: "模型调用", value: calls.length ? `${calls.length} 次 · ${yuan(calls.reduce((n, c) => n + c.cost, 0))}` : "—" },
    { label: "篇幅", value: s.target ? `目标 ${s.target.toLocaleString()} 字` : "测算表由引擎插入" },
  ];
  return { key, heading: s.heading, status: s.status, note: s.note, draft: s.draft, han: s.han, target: s.target, summary };
}

export function liveBoard(state: LiveState, now: number, runId: string): BoardModel {
  const t = state.timing;
  const { material, plan, figures } = state;
  const contextNote = material.facts !== null ? `${material.facts} 条事实分到 8 节` : "情景交底直接使用";

  const process: Card = {
    status: state.run.status === "idle" ? "idle" : "done",
    title: "处理用户输入",
    note: material.customerText ? "附件已整理，客户原文随运行带入" : "交底已就绪",
    output: "用户提供资料.md",
    summary: [
      { label: "状态", value: "开跑前已完成", tone: "ok" },
      { label: "来源", value: material.customerText ? "附件整理（确认后冻结）" : "情景交底" },
    ],
  };
  const search: Card = {
    status: "idle",
    title: "检索缺失信息",
    note: "未启用，改版第 4 步接入",
    output: "网上检索补充信息.md",
    disabled: true,
    summary: [{ label: "状态", value: "未启用：网上检索步骤还没上线" }],
  };
  const merge: Card = {
    status: state.stages.material.status,
    title: "合并项目上下文",
    note: state.stages.material.status === "done" ? contextNote : state.stages.material.note,
    output: "项目上下文.md",
    summary: [
      { label: "状态", value: state.stages.material.note, tone: state.stages.material.status === "done" ? "ok" : "live" },
      { label: "耗时", value: since(t.material.start, t.material.end, now) },
      { label: "写法样板", value: material.samples !== null ? `${material.sections} 节召回 ${material.samples} 条` : "—" },
      { label: "事实分发", value: contextNote },
    ],
  };

  const units = Object.entries(plan.units);
  const planCard: BoardModel["plan"] = {
    status: state.stages.plan.status,
    title: "统稿规划",
    note: state.stages.plan.note,
    output: plan.points !== null ? `${plan.points} 个要点 · ${units.reduce((n, [, u]) => n + u, 0)} 个单元` : undefined,
    units,
    summary: [
      { label: "状态", value: state.stages.plan.note, tone: state.stages.plan.status === "done" ? "ok" : state.stages.plan.status === "returned" ? "warn" : state.stages.plan.status === "active" ? "live" : undefined },
      { label: "耗时", value: since(t.plan.start, t.plan.end, now) },
      { label: "校验", value: plan.rejected ? `重试 ${plan.rejected} 次后通过` : plan.points !== null ? "一次通过" : "—", tone: plan.rejected ? "warn" : undefined },
      { label: "预计篇幅", value: plan.planned ? `${plan.planned.toLocaleString()} 字` : "—" },
      ...(plan.orphans.length ? [{ label: "按须展开写", value: `${plan.orphans.join("、")} 节` }] : []),
    ],
  };

  const waves = WAVES.map((keys, i) => {
    const sections = keys.map((k) => sectionRow(state, k, now));
    const done = state.waves.includes(i + 1);
    const passed = sections.filter((s) => s.status === "done").length;
    const status = waveStatus(sections, done);
    const prevEnd = i === 0 ? t.plan.end : (t.waves[1] ?? null);
    return {
      status,
      title: i === 0 ? "第一批" : "第二批",
      note: `${passed}/4 节通过`,
      sections,
      summary: [
        { label: "状态", value: done ? "4 节定稿，摘要卡已更新" : status === "idle" ? "等待上一步" : `${passed}/4 节通过`, tone: done ? "ok" : status === "active" ? "live" : undefined },
        { label: "耗时", value: since(prevEnd, t.waves[i + 1] ?? null, now) },
        { label: "写法", value: i === 0 ? "各章第一节并行，每章一个会话" : "带着第一批的摘要卡续写同章会话" },
      ],
    } satisfies BoardModel["waves"][number];
  }) as BoardModel["waves"];

  const figureCard: Card = {
    status: state.stages.figures.status,
    title: "配图",
    note: state.counters.figures ? `${state.counters.figures} 张${figures.floor ? ` / 下限 ${figures.floor}` : ""}` : "等待",
    summary: [
      { label: "状态", value: state.stages.figures.note },
      { label: "固定图", value: `${figures.fixed} 张` },
      { label: "正文插图", value: `${figures.inline} 张` },
      ...(figures.placeholder ? [{ label: "占位图", value: `${figures.placeholder} 张（本轮未调用生图）`, tone: "warn" as const }] : []),
      ...(figures.reused ? [{ label: "复用缓存", value: `${figures.reused} 张` }] : []),
    ],
  };

  const gate: BoardModel["gate"] = {
    status: state.stages.publish.status,
    title: "闸",
    note: state.gates.length ? `${state.gates.length}/4 章通过` : "等待成稿",
    chapters: CHAPTERS.map((key) => ({ key, passed: state.gates.includes(key) })),
    summary: [
      { label: "整章检查", value: `${state.gates.length}/4 章写后钩子放行`, tone: state.gates.length === 4 ? "ok" : undefined },
      ...state.publishSteps.map((p) => ({ label: `发布 ${p.step}`, value: p.exit === 0 ? "通过" : `退出码 ${p.exit}（提示级）` })),
      { label: "耗时", value: since(t.publish.start, t.publish.end, now) },
    ],
  };

  const finished = state.run.status === "finished";
  const total = state.first && state.last ? state.last - state.first : null;
  const product: BoardModel["product"] = {
    status: finished ? "done" : state.run.status === "error" ? "returned" : "idle",
    title: "成品",
    note: finished ? "Word 已交付" : state.run.status === "error" ? "运行暂停" : "等待交付",
    output: state.run.filename ?? undefined,
    href: finished ? `/api/runs/${runId}/download` : undefined,
    value: finished ? yuan(state.counters.cost) : undefined,
    summary: [
      { label: "状态", value: finished ? "已交付" : state.run.error ?? "进行中", tone: finished ? "ok" : state.run.error ? "warn" : undefined },
      { label: "总耗时", value: finished ? duration(total) : since(state.first, null, now) },
      { label: "费用（估）", value: yuan(state.counters.cost) },
      { label: "模型调用", value: `${state.counters.calls} 次` },
      { label: "已定稿", value: `${state.counters.han.toLocaleString()} 字` },
    ],
  };

  return { input: { process, merge, search }, plan: planCard, waves, figures: figureCard, gate, product };
}

/** now：当前时刻（毫秒），用来算“正在写的那一稿已经写了多少秒”。 */
export function livePanel(state: LiveState, key: string | null, now: number): PanelModel | null {
  if (!key) return null;
  const s = state.sections[key];
  if (!s) return null;
  const calls = state.calls.filter((c) => c.section === key);
  const first = calls.find((c) => c.draft === 1 && !c.continued) ?? calls[0];
  const writing = s.status === "active" && s.activeSince !== null;
  return {
    key,
    heading: s.heading,
    status: s.status,
    note: s.note,
    points: s.points,
    expand: s.expand,
    slots: Object.entries(first?.slots ?? {}),
    usage: {
      input: calls.reduce((n, c) => n + c.tokens.input + c.tokens.cache_read, 0),
      cacheRead: calls.reduce((n, c) => n + c.tokens.cache_read, 0),
    },
    drafts: s.drafts,
    working: writing ? { draft: s.draft, seconds: Math.max(0, Math.floor((now - (s.activeSince ?? now)) / 1000)) } : null,
    excerpt: s.excerpt,
  };
}

/** 现在最值得看的小节：正在写的里面最新开始的一个，否则最近有动静的一个。 */
export function focusOf(state: LiveState): string | null {
  const active = Object.entries(state.sections)
    .filter(([, s]) => s.status === "active" || s.status === "returned" || s.status === "expanding")
    .sort((a, b) => (b[1].activeSince ?? 0) - (a[1].activeSince ?? 0));
  if (active[0]) return active[0][0];
  const passed = Object.entries(state.sections).sort((a, b) => (b[1].passedAt ?? 0) - (a[1].passedAt ?? 0));
  return passed[0]?.[0] ?? null;
}
