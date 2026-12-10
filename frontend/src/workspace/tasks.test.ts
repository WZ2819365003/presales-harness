import { describe, expect, it } from "vitest";
import type { IntakeRow, RunRow } from "../api";
import { autoStartState, chainRuns, groupTasks, intakeTask, mergeTasks, taskKind } from "./tasks";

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

it("已准备的自动任务可以重试入队，旧版未留错误时也有恢复入口", () => {
  const drafted = {...intake("IN-1", "drafted", ""), auto_run: true};
  expect(autoStartState(drafted)).toBe("starting");
  const prepared = {...drafted, run_prepared: true};
  expect(autoStartState(prepared)).toBe("prepared");
  const failed = {...prepared, error: "入队失败"};
  expect(autoStartState(failed)).toBe("retry");
  expect(intakeTask(failed).label).toBe("入队失败");
  expect(autoStartState({...failed, status: "confirmed"})).toBeNull();
});

describe("chainRuns", () => {
  const row = (id: string, created: string, parent: string | null = null, version = 1, status = "delivered") =>
    ({ id, legacy_id: null, scenario: "北岚", status, created, experiment: null, parent, version });
  it("shows one row per proposal: the latest delivered version, failed tries never take a version", () => {
    const tasks = chainRuns([
      row("A", "2026-12-09T01:00"),
      row("F", "2026-12-09T01:30", "A", 2, "failed"),
      row("B", "2026-12-09T02:00", "A", 2),
      row("C", "2026-12-09T03:00", "B", 3),
      row("D", "2026-12-09T00:30"),
    ]);
    expect(tasks.map((t) => t.id)).toEqual(["C", "D"]);
    expect(tasks[0]!.label).toBe("已交付 v3");
    expect(tasks[0]!.members?.sort()).toEqual(["A", "B", "C", "F"]);
    expect(tasks[1]!.members).toBeUndefined();
  });
  it("a revision in progress is shown instead of the last delivered version", () => {
    const tasks = chainRuns([row("A", "2026-12-09T01:00"), row("B", "2026-12-09T02:00", "A", 2, "edit_review")]);
    expect(tasks[0]!.id).toBe("B");
    expect(tasks[0]!.label).toBe("待确认修改单 v2");
  });
});
