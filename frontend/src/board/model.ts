// 运行看板的显示模型：流程图和小节面板只认这两个结构。
// 演示页（录制数据）和实时看板（结构化事件）各自转换成它们，界面只有一份。

import type { StageState, Status } from "../demo/replay";

export type { StageState, Status };

export type BoardSection = {
  key: string;
  heading: string;
  status: Status;
  note: string;
  draft: number;
  han: number | null;
  target: number | null;
};

export type BoardModel = {
  stages: {
    material: StageState;
    plan: StageState;
    figures: StageState;
    publish: StageState;
    score: StageState & { value?: string };
  };
  sections: Record<string, BoardSection>;
};

export type PanelDraft = {
  draft: number;
  outcome: "returned" | "expand" | "passed";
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

/** 四条“章会话”泳道：每章第一批一节、第二批一节，同一会话里续写。 */
export const LANES: [string, string][] = [["11", "12"], ["21", "22"], ["31", "32"], ["41", "42"]];
export const SECTION_KEYS = LANES.flat();
