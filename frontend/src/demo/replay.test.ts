import { describe, expect, it } from "vitest";
import raw from "./run-c.json";
import { averageScore, clock, stateAt, type DemoData } from "./replay";

const data = raw as unknown as DemoData;

describe("回放：从真实运行记录推出状态", () => {
  it("开始时什么都没发生", () => {
    const s = stateAt(data, 0);
    expect(Object.values(s.sections).every((x) => x.status === "idle")).toBe(true);
    expect(s.counters.cost).toBe(0);
  });

  it("规划第 1 次未通过时显示重试", () => {
    expect(stateAt(data, 10).stages.plan.status).toBe("returned");
    expect(stateAt(data, 60).stages.plan.status).toBe("done");
  });

  it("第一批里 31 先通过，41 在扩写，第二批还没开始", () => {
    const s = stateAt(data, 95);
    expect(s.sections["31"]?.status).toBe("done");
    expect(s.sections["41"]?.status).toBe("expanding");
    expect(s.sections["12"]?.status).toBe("idle");
  });

  it("固定图出完后配图节点只是等待，不算在干活", () => {
    expect(stateAt(data, 2).stages.figures.status).toBe("active");
    expect(stateAt(data, 120).stages.figures.status).toBe("waiting");
    expect(stateAt(data, data.meta.duration).stages.figures.status).toBe("done");
  });

  it("41 第 2 稿退回后进入第 3 稿", () => {
    expect(stateAt(data, 139).sections["41"]?.status).toBe("returned");
    expect(stateAt(data, 158.3).sections["41"]?.draft).toBe(3);
  });

  it("结束时 8 节全部通过，费用等于账本合计", () => {
    const s = stateAt(data, data.meta.duration);
    expect(s.finished).toBe(true);
    expect(s.counters.passed).toBe(8);
    expect(s.counters.calls).toBe(data.calls.length);
    expect(s.counters.cost).toBeCloseTo(data.calls.reduce((a, c) => a + c.cost, 0), 6);
    expect(s.stages.publish.status).toBe("done");
  });

  it("时间与评分格式", () => {
    expect(clock(335)).toBe("05:35");
    expect(averageScore(data).total).toBeCloseTo(88, 5);
  });
});
