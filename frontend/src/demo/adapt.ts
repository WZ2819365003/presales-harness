// 演示数据（录制的 C 轮，只有文字事件）→ 看板显示模型。悬停摘要只放执行情况。

import {
  CHAPTERS,
  duration,
  WAVES,
  waveStatus,
  type BoardModel,
  type BoardSection,
  type PanelModel,
  type SummaryRow,
} from "../board/model";
import { averageScore, type DemoData, type ReplayState } from "./replay";

const sec = (s: number) => duration(s * 1000);
const yuan = (n: number) => `¥${n.toFixed(2)}`;

function firstAt(data: DemoData, t: number, test: (label: string, message: string) => boolean): number | null {
  const e = data.events.find((x) => x.t <= t && test(x.label, x.message));
  return e ? e.t : null;
}

function section(data: DemoData, state: ReplayState, key: string): BoardSection {
  const info = data.sections[key];
  const st = state.sections[key];
  if (!info || !st) return { key, heading: "", status: "idle", note: "等待", draft: 0, han: null, target: null, summary: [] };
  const calls = data.calls.filter((c) => c.section === key && c.end <= state.t);
  const started = firstAt(data, state.t, (l, m) => l === "写作" && m.includes(`开始 ${key} `));
  const ended = info.attempts.filter((a) => data.calls.some((c) => c.section === key && c.attempt === a.attempt && c.end <= state.t));
  const summary: SummaryRow[] = [
    { label: "状态", value: st.note, tone: st.status === "done" ? "ok" : st.status === "active" ? "live" : st.status === "idle" ? undefined : "warn" },
    { label: "已用时", value: started === null ? "—" : sec((st.passedAt ?? state.t) - started) },
    ...ended.map((a, i) => ({
      label: `第 ${a.attempt} 稿`,
      value: `${a.problems.length ? "退回" : i === ended.length - 1 && st.status === "done" ? "通过" : "扩写"}${a.han ? ` · ${a.han.toLocaleString()} 字` : ""}`,
      tone: (a.problems.length ? "warn" : "ok") as SummaryRow["tone"],
    })),
    { label: "模型调用", value: calls.length ? `${calls.length} 次 · ${yuan(calls.reduce((n, c) => n + c.cost, 0))}` : "—" },
    { label: "篇幅", value: info.attempts[0]?.target ? `目标 ${info.attempts[0].target.toLocaleString()} 字` : "测算表由引擎插入" },
  ];
  return {
    key,
    heading: info.heading,
    status: st.status,
    note: st.note,
    draft: st.draft,
    han: info.han,
    target: info.attempts[0]?.target ?? null,
    summary,
  };
}

export function demoBoard(data: DemoData, state: ReplayState): BoardModel {
  const { stages } = state;
  const planEnd = firstAt(data, state.t, (l, m) => l === "规划" && m.startsWith("提炼"));
  const planFailed = data.events.filter((e) => e.t <= state.t && e.label === "规划" && e.message.includes("未通过")).length;
  const waveEnd = (n: number) => firstAt(data, state.t, (l, m) => l === "状态板" && m.startsWith(`第 ${n} 批`));
  const units = Object.entries(data.sections)
    .filter(([, s]) => s.units.length)
    .map(([k, s]) => [k, s.units.length] as [string, number]);
  const hooks = data.events.filter((e) => e.t <= state.t && e.label === "Hook").map((e) => e.message.match(/第 (\d+) 章/)?.[1] ?? "");
  const finished = state.finished;
  const avg = averageScore(data);

  const waves = WAVES.map((keys, i) => {
    const sections = keys.map((k) => section(data, state, k));
    const done = waveEnd(i + 1) !== null;
    const passed = sections.filter((s) => s.status === "done").length;
    const status = waveStatus(sections, done);
    const begin = i === 0 ? planEnd : waveEnd(1);
    return {
      status,
      title: i === 0 ? "第一批" : "第二批",
      note: `${passed}/4 节通过`,
      sections,
      summary: [
        { label: "状态", value: done ? "4 节定稿，摘要卡已更新" : status === "idle" ? "等待上一步" : `${passed}/4 节通过`, tone: done ? "ok" : status === "active" ? "live" : undefined },
        { label: "耗时", value: begin === null ? "—" : sec((waveEnd(i + 1) ?? state.t) - begin) },
        { label: "写法", value: i === 0 ? "各章第一节并行，每章一个会话" : "带着第一批的摘要卡续写同章会话" },
      ],
    } satisfies BoardModel["waves"][number];
  }) as BoardModel["waves"];

  return {
    input: {
      process: {
        status: "done", title: "处理用户输入", note: "附件已整理，客户原文随运行带入", output: "用户提供资料.md",
        summary: [{ label: "状态", value: "开跑前已完成", tone: "ok" }, { label: "来源", value: "长材料资料包（8 个附件）" }],
      },
      search: {
        status: "idle", title: "检索缺失信息", note: "未启用，改版第 4 步接入", output: "网上检索补充信息.md", disabled: true,
        summary: [{ label: "状态", value: "未启用：网上检索步骤还没上线" }],
      },
      merge: {
        status: stages.material.status, title: "合并项目上下文", note: stages.material.note, output: "项目上下文.md",
        summary: [
          { label: "状态", value: stages.material.note, tone: stages.material.status === "done" ? "ok" : "live" },
          { label: "写法样板", value: "8 节召回 22 条" },
        ],
      },
    },
    plan: {
      status: stages.plan.status, title: "统稿规划", note: stages.plan.note, units: planEnd !== null ? units : [],
      output: planEnd !== null ? `${data.points} 个要点 · ${units.reduce((n, [, u]) => n + u, 0)} 个单元` : undefined,
      summary: [
        { label: "状态", value: stages.plan.note, tone: stages.plan.status === "done" ? "ok" : stages.plan.status === "returned" ? "warn" : "live" },
        { label: "耗时", value: planEnd !== null ? sec(planEnd - 1.1) : "—" },
        { label: "校验", value: planFailed ? `重试 ${planFailed} 次后通过` : "—", tone: planFailed ? "warn" : undefined },
      ],
    },
    waves,
    figures: {
      status: stages.figures.status, title: "配图", note: stages.figures.note,
      summary: [{ label: "状态", value: stages.figures.note }, { label: "占位图", value: "本轮未调用生图", tone: "warn" }],
    },
    gate: {
      status: stages.publish.status, title: "闸", note: hooks.length ? `${hooks.length}/4 章通过` : "等待成稿",
      chapters: CHAPTERS.map((key) => ({ key, passed: hooks.includes(key) })),
      summary: [{ label: "整章检查", value: `${hooks.length}/4 章写后钩子放行`, tone: hooks.length === 4 ? "ok" : undefined }],
    },
    product: {
      status: finished ? "done" : "idle", title: "成品", note: finished ? "Word 已交付" : "等待交付",
      output: finished ? `${data.meta.name}.docx` : undefined,
      value: finished ? `${avg.total.toFixed(1)} 分` : undefined,
      summary: [
        { label: "状态", value: finished ? "已交付" : "进行中", tone: finished ? "ok" : undefined },
        { label: "总耗时", value: sec(Math.min(state.t, data.meta.duration)) },
        { label: "费用（估）", value: yuan(state.counters.cost) },
        { label: "评分", value: finished ? `${avg.total.toFixed(1)}（交付后 3 次平均）` : "交付后评分" },
      ],
    },
  };
}

export function demoPanel(data: DemoData, state: ReplayState, key: string | null): PanelModel | null {
  const info = key ? data.sections[key] : undefined;
  const st = key ? state.sections[key] : undefined;
  if (!info || !st) return null;
  const calls = data.calls.filter((c) => c.section === info.key);
  const ended = calls.filter((c) => c.end <= state.t);
  const live = calls.find((c) => c.start <= state.t && state.t < c.end);
  const started = info.attempts.filter((a) => calls.some((c) => c.attempt === a.attempt && c.end <= state.t));
  return {
    key: info.key,
    heading: info.heading,
    status: st.status,
    note: st.note,
    points: info.points,
    expand: info.expand,
    slots: Object.entries(calls[0]?.slots ?? {}),
    usage: {
      input: ended.reduce((s, c) => s + c.tokens.input + c.tokens.cache_read, 0),
      cacheRead: ended.reduce((s, c) => s + c.tokens.cache_read, 0),
    },
    // 录制数据里，扩写那一稿没有问题清单；最后一稿在通过后才算“通过”
    drafts: started.map((a, i, all) => ({
      draft: a.attempt,
      outcome: a.problems.length ? "returned" : i === all.length - 1 && st.status === "done" ? "passed" : "expand",
      han: a.han,
      target: a.target,
      problems: a.problems,
    })),
    working: live ? { draft: live.attempt ?? st.draft, seconds: Math.floor(state.t - live.start) } : null,
    excerpt: info.excerpt,
  };
}
