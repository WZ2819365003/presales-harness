// 实时状态（结构化事件推出来的）→ 看板显示模型。

import { SECTION_KEYS, type BoardModel, type PanelModel } from "../board/model";
import type { LiveState } from "./live";

export function liveBoard(state: LiveState): BoardModel {
  const sections: BoardModel["sections"] = {};
  for (const key of SECTION_KEYS) {
    const s = state.sections[key];
    sections[key] = s
      ? { key, heading: s.heading, status: s.status, note: s.note, draft: s.draft, han: s.han, target: s.target }
      : { key, heading: "", status: "idle", note: "等待", draft: 0, han: null, target: null };
  }
  const finished = state.run.status === "finished";
  return {
    stages: {
      ...state.stages,
      score: finished ? { status: "waiting", note: "交付后另行评分" } : { status: "idle", note: "交付后评分" },
    },
    sections,
  };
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
