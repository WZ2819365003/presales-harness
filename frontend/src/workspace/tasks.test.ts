import { describe, expect, it } from "vitest";
import type { IntakeRow, RunRow } from "../api";
import { groupTasks, mergeTasks, taskKind } from "./tasks";

const run = (id: string, status: string, created: string): RunRow => ({ id, legacy_id: null, scenario: `方案 ${id}`, status, created, experiment: null });
const intake = (id: string, status: IntakeRow["status"], created: string, run_id: string | null = null): IntakeRow => ({ id, created, status, name: `资料 ${id}`, files: [], run_id });

describe("任务列表", () => {
  it("运行和没开跑的整理单合成一张表，已开跑的整理单不重复，新的在前", () => {
    const tasks = mergeTasks(
      [run("RUN-A", "writing", "2026-12-02T09:00:00+08:00"), run("RUN-B", "delivered", "2026-12-01T09:00:00+08:00")],
      [intake("IN-1", "drafted", "2026-12-02T10:00:00+08:00"), intake("IN-2", "confirmed", "2026-12-02T08:00:00+08:00", "RUN-A")],
    );
    expect(tasks.map((t) => t.id)).toEqual(["IN-1", "RUN-A", "RUN-B"]);
    expect(tasks.map((t) => [t.label, t.tone])).toEqual([["待确认", "warn"], ["写作中", "live"], ["已交付", "ok"]]);
  });

  it("按今天 / 更早分组，搜索按名称和编号", () => {
    const tasks = mergeTasks([run("RUN-A", "delivered", "2026-12-02T09:00:00+08:00"), run("RUN-B", "failed", "2026-11-30T09:00:00+08:00")], []);
    const now = new Date("2026-12-02T12:00:00+08:00");
    expect(groupTasks(tasks, "", now).map((g) => [g.title, g.tasks.length])).toEqual([["今天", 1], ["更早", 1]]);
    expect(groupTasks(tasks, "run-b", now).flatMap((g) => g.tasks.map((t) => t.id))).toEqual(["RUN-B"]);
  });

  it("按编号分辨任务种类", () => {
    expect(taskKind("IN-20261202-X")).toBe("intake");
    expect(taskKind("RUN-20261202-X")).toBe("run");
  });
});
