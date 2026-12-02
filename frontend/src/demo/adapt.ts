// 演示数据（录制的 C 轮）→ 看板显示模型。

import { SECTION_KEYS, type BoardModel, type PanelModel } from "../board/model";
import { averageScore, type DemoData, type ReplayState } from "./replay";

export function demoBoard(data: DemoData, state: ReplayState): BoardModel {
  const sections: BoardModel["sections"] = {};
  for (const key of SECTION_KEYS) {
    const info = data.sections[key];
    const st = state.sections[key];
    if (!info || !st) continue;
    sections[key] = {
      key,
      heading: info.heading,
      status: st.status,
      note: st.note,
      draft: st.draft,
      han: info.han,
      target: info.attempts[0]?.target ?? null,
    };
  }
  const score = state.stages.score;
  return {
    stages: {
      ...state.stages,
      score: { ...score, value: score.status === "done" ? averageScore(data).total.toFixed(1) : undefined },
    },
    sections,
  };
}

export function demoPanel(data: DemoData, state: ReplayState, key: string | null): PanelModel | null {
  const info = key ? data.sections[key] : undefined;
  const st = key ? state.sections[key] : undefined;
  if (!info || !st) return null;
  const calls = data.calls.filter((c) => c.section === info.key);
  const ended = calls.filter((c) => c.end <= state.t);
  const live = calls.find((c) => c.start <= state.t && state.t < c.end);
  const started = info.attempts.filter((a) => calls.some((c) => c.attempt === a.attempt && c.start <= state.t));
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
    drafts: started
      .filter((a) => calls.some((c) => c.attempt === a.attempt && c.end <= state.t))
      .map((a, i, all) => ({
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
