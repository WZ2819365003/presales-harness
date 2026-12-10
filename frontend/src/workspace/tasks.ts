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
  /** 同一份方案的各轮编号（含这一条）；侧栏只列一条，点开后在任务顶部切版本。 */
  members?: string[];
};

const RUN_STATUS: Record<string, [string, Tone]> = {
  queued: ["排队中", "live"],
  writing: ["写作中", "live"],
  publishing: ["出件中", "live"],
  diagnosing: ["诊断中", "live"],
  delivered: ["已交付", "ok"],
  ready: ["已交付", "ok"],
  failed: ["未完成", "error"],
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
  const label = r.version && r.version > 1 && r.status !== "failed" ? `${base} v${r.version}` : base;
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

const LIVE = (status: string) => status !== "delivered" && status !== "ready" && status !== "failed";

/** 同一份方案的各版合成一条：正在改的那轮优先，否则最新交付版，都没有就最新一轮。
 *  排序按这份方案最近一次动作的时间，刚改过的方案排到上面。 */
export function chainRuns(runs: RunRow[]): Task[] {
  const byId = new Map(runs.map((r) => [r.id, r]));
  const rootOf = (r: RunRow) => {
    if (r.root) return r.root;
    let node = r;
    for (let i = 0; i < 50 && node.parent && byId.has(node.parent); i++) node = byId.get(node.parent)!;
    return node.id;
  };
  const chains = new Map<string, RunRow[]>();
  for (const r of runs) chains.set(rootOf(r), [...(chains.get(rootOf(r)) ?? []), r]);
  return [...chains.values()].map((rows) => {
    const rank = (r: RunRow): [number, number, number] =>
      [LIVE(r.status) ? 2 : r.status === "failed" ? 0 : 1, r.version ?? 1, Date.parse(r.created)];
    const shown = rows.reduce((a, b) => (cmp(rank(b), rank(a)) > 0 ? b : a));
    const created = rows.reduce((a, b) => (Date.parse(b.created) > Date.parse(a.created) ? b : a)).created;
    const task = runTask(shown);
    return rows.length > 1 ? { ...task, created, members: rows.map((r) => r.id) } : task;
  });
}

function cmp(a: number[], b: number[]): number {
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i]! - b[i]!;
  return 0;
}

/** 按“今天 / 更早”分组；搜索按名称和编号。 */
export function groupTasks(tasks: Task[], query: string, now = new Date()): { title: string; tasks: Task[] }[] {
  const q = query.trim().toLowerCase();
  const match = (t: Task) => t.name.toLowerCase().includes(q) || t.id.toLowerCase().includes(q);
  const hit = tasks.filter((t) => !q || match(t) || t.members?.some((id) => id.toLowerCase().includes(q)));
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
