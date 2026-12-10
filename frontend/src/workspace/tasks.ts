// 任务列表：运行和还没开跑的整理单合成一张表（已确认开跑的整理单只按它的运行出现一次）。

import type { Intake, IntakeRow, RunRow } from "../api";

export type Tone = "live" | "ok" | "warn" | "error" | "idle";

export type Task = {
  id: string;
  kind: "run" | "intake";
  name: string;
  status: string;
  label: string;
  tone: Tone;
  created: string;
  /** 区分同名任务的小标签：实验标签，没有就用编号末 4 位。 */
  tag: string;
  /** 同一份方案的旧版本（新到旧），挂在最新一版下面。 */
  older?: Task[];
};

const RUN_STATUS: Record<string, [string, Tone]> = {
  queued: ["排队中", "live"],
  writing: ["写作中", "live"],
  publishing: ["出件中", "live"],
  diagnosing: ["诊断中", "live"],
  delivered: ["已交付", "ok"],
  ready: ["已交付", "ok"],
  failed: ["已暂停", "error"],
  budget_halted: ["预算暂停", "warn"],
  outline_review: ["待确认大纲", "warn"],
  edit_review: ["待确认修改单", "warn"],
};

const INTAKE_STATUS: Record<string, [string, Tone]> = {
  extracted: ["待整理", "idle"],
  drafting: ["整理中", "live"],
  drafted: ["待确认", "warn"],
  failed: ["整理失败", "error"],
};

export function runTask(r: RunRow): Task {
  const [base, tone] = RUN_STATUS[r.status] ?? [r.status, "idle"];
  // 改过稿的标第几版：改一次是 v2，没改过只写“已交付”
  const label = r.version && r.version > 1 && r.status === "delivered" ? `${base} v${r.version}` : base;
  return { id: r.id, kind: "run", name: r.scenario || r.id, status: r.status, label, tone, created: r.created, tag: r.experiment || r.id.slice(-4) };
}

/** 已准备的旧任务也能用原编号重试，即使旧版本没有保存队列错误。 */
export function autoStartState(i: Pick<Intake, "status" | "auto_run" | "run_prepared" | "error">) {
  if (i.status !== "drafted" || !i.auto_run) return null;
  if (i.run_prepared) return i.error ? "retry" : "prepared";
  return i.error ? null : "starting";
}

export function intakeTask(i: IntakeRow): Task {
  const phase = autoStartState(i);
  const [label, tone]: [string, Tone] = phase === "retry" ? ["入队失败", "warn"] :
    phase === "prepared" ? ["等待入队", "live"] : phase === "starting" ? ["开写中", "live"] :
    INTAKE_STATUS[i.status] ?? [i.status, "idle"];
  return { id: i.id, kind: "intake", name: i.name || i.files[0] || "文本资料", status: i.status, label, tone, created: i.created, tag: i.id.slice(-4) };
}

/** 合并、去重、按时间倒序。 */
export function mergeTasks(runs: RunRow[], intakes: IntakeRow[]): Task[] {
  const pending = intakes.filter((i) => i.status !== "confirmed" && !i.run_id).map(intakeTask);
  return [...chainRuns(runs), ...pending].sort(newestFirst);
}

const newestFirst = (a: Task, b: Task) => Date.parse(b.created) - Date.parse(a.created);

/** 同一份方案的各版归成一组：最新一版在上，旧版本挂在它下面；没改过稿的照常一条。 */
export function chainRuns(runs: RunRow[]): Task[] {
  const byId = new Map(runs.map((r) => [r.id, r]));
  const root = (r: RunRow) => {
    let node = r;
    for (let i = 0; i < 50 && node.parent && byId.has(node.parent); i++) node = byId.get(node.parent)!;
    return node.id;
  };
  const chains = new Map<string, Task[]>();
  for (const r of runs) {
    const key = root(r);
    chains.set(key, [...(chains.get(key) ?? []), runTask(r)]);
  }
  return [...chains.values()].map((tasks) => {
    const [head, ...older] = tasks.sort(newestFirst) as [Task, ...Task[]];
    return older.length ? { ...head, older } : head;
  });
}

/** 按“今天 / 更早”分组；搜索按名称和编号。 */
export function groupTasks(tasks: Task[], query: string, now = new Date()): { title: string; tasks: Task[] }[] {
  const q = query.trim().toLowerCase();
  const match = (t: Task) => t.name.toLowerCase().includes(q) || t.id.toLowerCase().includes(q);
  const hit = tasks.filter((t) => !q || match(t) || t.older?.some(match));
  const today = now.toDateString();
  const groups = [
    { title: "今天", tasks: hit.filter((t) => new Date(t.created).toDateString() === today) },
    { title: "更早", tasks: hit.filter((t) => new Date(t.created).toDateString() !== today) },
  ];
  return groups.filter((g) => g.tasks.length > 0);
}

export function taskKind(id: string): "run" | "intake" {
  return id.startsWith("IN-") ? "intake" : "run";
}
