import { describe, expect, it } from "vitest";
import type { RunEvent } from "../api";
import { liveBoard } from "./adapt";
import { liveState } from "./live";
import raw from "./replay-events.json";

const events = raw as unknown as RunEvent[];
const NOW = Date.now();

describe("看板五列：用户输入处理 | 统稿规划 | 写作 | 闸 | 成品", () => {
  it("规划刚结束时，第二批的小节已经有标题，网上检索显示为未启用", () => {
    const at = events.findIndex((e) => e.ag?.type === "STEP_FINISHED" && e.ag.stepName === "plan");
    const board = liveBoard(liveState(events.slice(0, at + 1)), NOW, "RUN-X");
    expect(board.plan.status).toBe("done");
    expect(board.waves[1].sections.every((s) => s.heading.length > 0)).toBe(true);
    expect(board.waves[1].status).toBe("idle");
    expect(board.input.search.disabled).toBe(true);
    expect(board.input.merge.status).toBe("done");
  });

  it("结束时：两批完成、四章过闸、成品可下载，悬停摘要有稿次和调用", () => {
    const board = liveBoard(liveState(events), NOW, "RUN-X");
    expect(board.waves.map((w) => w.status)).toEqual(["done", "done"]);
    expect(board.gate.chapters.every((c) => c.passed)).toBe(true);
    expect(board.product.status).toBe("done");
    expect(board.product.href).toBe("/api/runs/RUN-X/download");
    const s41 = board.waves[0].sections.find((s) => s.key === "41")!;
    expect(s41.summary.filter((r) => r.label.startsWith("第 ")).length).toBe(3);
    expect(s41.summary.find((r) => r.label === "模型调用")?.value).toMatch(/次/);
    // 悬停摘要不放上下文
    const labels = board.waves.flatMap((w) => w.sections.flatMap((s) => s.summary.map((r) => r.label)));
    expect(labels.some((l) => l.includes("上下文") || l.includes("交底"))).toBe(false);
  });
});
