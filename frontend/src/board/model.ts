// 运行看板的显示模型：流程图和小节面板只认这两个结构。
// 演示页（录制数据）和实时看板（结构化事件）各自转换成它们，界面只有一份。
// 版式按用户手绘原型：用户输入处理 | 统稿规划 | 写作（一批 → 二批，配图在下） | 闸 | 成品。

import type { StageState, Status } from "../demo/replay";

export type { StageState, Status };

/** 悬停摘要里的一行：执行情况（状态、耗时、稿次、费用、产出），不放上下文。 */
export type SummaryRow = { label: string; value: string; tone?: "live" | "ok" | "warn" };

export type Card = {
  status: Status;
  title: string;
  note: string;
  /** 这一步的产出文件或结果，显示在卡片底部。 */
  output?: string;
  summary: SummaryRow[];
  /** 还没开放的步骤（如网上检索，第 4 步接入）：虚线、不参与流转。 */
  disabled?: boolean;
};

export type BoardSection = {
  key: string;
  heading: string;
  status: Status;
  note: string;
  draft: number;
  han: number | null;
  target: number | null;
  summary: SummaryRow[];
};

export type Wave = Card & { sections: BoardSection[] };

export type BoardModel = {
  input: { process: Card; merge: Card; search: Card };
  plan: Card & { units: [string, number][] };
  waves: [Wave, Wave];
  figures: Card;
  gate: Card & { chapters: { key: string; passed: boolean }[] };
  product: Card & { href?: string; value?: string };
};

export type PanelDraft = {
  draft: number;
  outcome: "returned" | "expand" | "passed" | "released";
  han: number | null;
  target: number | null;
  problems: string[];
};

export type PanelModel = {
  key: string;
  heading: string;
  status: Status;
  note: string;
  points: string[];
  expand: string[];
  /** 本节第一次调用时各上下文槽位的字数（没有调用时为空）。 */
  slots: [string, number][];
  /** 本节已结束调用的输入 token（含缓存命中）与缓存命中 token。 */
  usage: { input: number; cacheRead: number };
  drafts: PanelDraft[];
  /** 正在写的那一稿，及已经写了多少秒；没在写时为空。 */
  working: { draft: number; seconds: number } | null;
  excerpt: string;
};

/** 每章一个会话：第一批写各章第一节，第二批写各章第二节。 */
export const WAVES: [string[], string[]] = [["11", "21", "31", "41"], ["12", "22", "32", "42"]];
export const SECTION_KEYS = [...WAVES[0], ...WAVES[1]];
export const CHAPTERS = ["01", "02", "03", "04"];

const LIVE: Status[] = ["active", "returned", "expanding"];

/** 一批的整体状态：有节在写就算进行中，全部通过才算完成。 */
export function waveStatus(sections: BoardSection[], done: boolean): Status {
  if (done || (sections.length > 0 && sections.every((s) => s.status === "done"))) return "done";
  if (sections.some((s) => LIVE.includes(s.status))) return "active";
  if (sections.some((s) => s.status === "done")) return "waiting";
  return "idle";
}

/** 秒数 → “1 分 05 秒”这样的耗时。 */
export function duration(ms: number | null): string {
  if (ms === null || ms < 0) return "—";
  const s = Math.round(ms / 1000);
  return s < 60 ? `${s} 秒` : `${Math.floor(s / 60)} 分 ${String(s % 60).padStart(2, "0")} 秒`;
}
