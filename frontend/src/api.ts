import { authStore, type Role, type User } from "./auth";
import { load, noteStatus } from "./runCache";
import type { ReplayData } from "./flowtree/boardReplay";
import type { FlowNode, FlowState } from "./flowtree/core";
// 与 presales serve（FastAPI）对话的薄封装和数据类型。

export type Status = "ok" | "待确认" | "用户确认" | "自动采用";

export type Block = { id: string; file: string; locator: string; kind: string; text: string };
export type Item = { text: string; sources: string[]; status: Status; note: string };
export type ResourceRow = {
  cells: string[];
  sources: string[];
  status: Status;
  note?: string;
  /** 资料里没有资源清单时联网检索或估算补的行（只在确认页显示来源）。 */
  origin?: "资料" | "联网检索" | "估算";
  references?: { title: string; url: string }[];
};
export type Figure = { caption: string; prompt: string };
export type Draft = {
  name: string;
  customer: string;
  sections: Record<string, Item[]>;
  resources: ResourceRow[];
  images: Record<string, Figure>;
};

export type Layer = "L0" | "L1" | "L2";
export type Intake = {
  id: string;
  created: string;
  status: "extracted" | "drafting" | "drafted" | "failed" | "confirmed";
  files: { name: string; bytes: number }[];
  roles: Record<string, string>;
  blocks: Block[];
  draft?: Draft;
  context?: { layers: Record<string, Layer>; chars: number };
  input_nodes?: FlowNode[];
  canvas_tree?: FlowState;
  open_items: string[];
  uncited?: string[];
  simulated?: boolean;
  error?: string | null;
  run_id?: string;
  /** 整理完直接开写初稿（不等人工确认）。 */
  auto_run?: boolean;
  run_prepared?: boolean;
};
export type IntakeRow = Pick<Intake, "auto_run" | "run_prepared" | "error"> & {
  id: string;
  created: string;
  status: Intake["status"];
  name: string;
  files: string[];
  run_id?: string | null;
};

export type Tier = { 档: string; 目标: number; 图下限: number; 参照: string[] };
export type LengthScale = {
  min: number;
  max: number;
  default: number;
  tiers: Tier[];
  beyond: string[];
  source: string;
};
export type Estimate = {
  yuan: number;
  text: number;
  images: number;
  basis: string;
  budget_per_run: number;
};

/** 结构化事件（AG-UI 格式，后端见 presales/domain/run_events.py）。 */
export type AgEvent = {
  type: string;
  timestamp?: number;
  stepName?: string;
  metadata?: Record<string, unknown>;
  name?: string;
  value?: unknown;
  message?: string;
  code?: string;
  result?: Record<string, unknown>;
};
export type RunEvent = { label: string; message: string; time: string; seq: number; detail?: string; ag?: AgEvent };
export type Stage = { stage: string; status: string; attempts: number };
export type RunDetail = {
  id: string;
  name: string;
  customer: string;
  status: string;
  created: string;
  writer: string;
  length: number;
  filename?: string;
  error?: string;
  events: RunEvent[];
  stages: Stage[];
  estimate?: { yuan: number; basis: string };
  cost: { estimate: number | null; spent: number; budget: number };
  replay?: { source: string };
  experiment?: string;
  /** 改稿轮：第几版、上一版是哪一轮。 */
  version?: number;
  parent_run?: string;
};
/** 同一份方案的一版：第一版或某一轮修改。 */
export type RunVersion = {
  id: string;
  version: number;
  status: string;
  created: string | null;
  parent_run: string | null;
  feedback: string | null;
  word: boolean;
};
/** 修改单里的一项：改哪一节、怎么改、为什么；必做项不能取消。 */
export type EditItem = { 节: string; 动作: string; 要求: string; 理由: string; 依赖: string[]; 必做?: boolean };
export type EditPlan = {
  意见: string;
  摘要: string;
  覆盖: string;
  测算: string | null;
  结构: { 章: { 标题: string; 节: string[][] }[] } | null;
  删除: string[];
  改动: EditItem[];
  建议重跑: boolean;
};
export type RunRow = {
  id: string;
  legacy_id: string | null;
  scenario: string;
  status: string;
  created: string;
  experiment: string | null;
  /** 第几版：初稿 1，改一次 2。 */
  version?: number;
  /** 上一版的运行编号；初稿为空。 */
  parent?: string | null;
  /** 属于哪份方案：初稿的运行编号。 */
  root?: string;
};

/** 三档颗粒度加 Auto；中版是默认。 */
export type Grade = "auto" | "简版" | "中版" | "详版";
export type WriteChoice = { tier: Grade; outline_gate: boolean };

export type RunOptions = {
  length: number;
  writer: "doubao" | "deepseek";
  images: "cache-first" | "cache-only" | "generate" | "placeholder";
  budget_yuan: number | null;
};

export class ApiError extends Error {
  constructor(message: string, readonly status = 0) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = { ...authStore.header(), ...(init?.headers as Record<string, string> | undefined) };
  const response = await fetch(path, { cache: "no-store", ...init, headers });
  const body = await response.json().catch(() => ({}));
  // 令牌过期或被吊销：回到未登录（只能看）
  if (response.status === 401 && authStore.get().token && !path.startsWith("/api/auth/login")) authStore.signedOut();
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    throw new ApiError(detail || `请求失败（${response.status}）`, response.status);
  }
  return body as T;
}

const json = (method: string, data: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(data),
});

/** Tab 2 节点树的一个节点：层级编号、父编号、标题、最终原文和取自哪个文件。 */
export type NodeOutput = {
  node: string;
  parent: string | null;
  title: string;
  text: string | null;
  source: string | null;
  /** 看板上对应的卡片 id，卡片“详情”按它定位。 */
  card: string | null;
};

export type Purpose = "writer" | "image";
export type ProbeResult = { ok: boolean; message: string; ms: number; model?: string };
/** 一组（文字或图片）给网页看的样子：密钥只有末 4 位。 */
export type ConfGroup = { base_url: string; model: string; tail: string; host?: string; configured?: boolean; reuses_writer?: boolean };
/** 一套 LLM 配置。默认配置 id 为 null、locked 为 true（网页上谁都改不了）。 */
export type LlmConf = { id: string | null; name: string; locked: boolean; writer: ConfGroup; image: ConfGroup; error?: string };
export type LlmOverview = { default: LlmConf; mine: LlmConf[]; active: string | null; limit: number; created?: string };
/** 表单里的一组：编辑时 key 留空 = 不改；图片组整组留空 = 沿用文字组。 */
export type EndpointIn = { base_url: string; key: string; model: string };
export type ConfIn = { name: string; writer: EndpointIn; image: EndpointIn };
export type ConfProbe = Record<Purpose, ProbeResult>;
export type CliTokenRow = { id: string; label: string | null; created: string; last_used: string | null };
export type AccountRow = { username: string; role: Role; created: string };

export const auth = {
  /** 打开页面时核实浏览器里存的令牌还有没有效。 */
  restore: () =>
    call<{ user: User | null; demo?: boolean }>("/api/auth/me").then(
      (r) => authStore.restored(authStore.get().token ? r.user : null, r.demo === true),
      () => authStore.restored(null),
    ),
  login: (username: string, password: string) =>
    call<{ token: string; user: User }>("/api/auth/login", json("POST", { username, password })).then((r) => {
      authStore.signedIn(r.token, r.user);
      return r.user;
    }),
  logout: () => call("/api/auth/logout", json("POST", {})).catch(() => null).finally(() => authStore.signedOut()),
  cliToken: (label: string) => call<{ token: string }>("/api/auth/cli-token", json("POST", { label })),
  cliTokens: () => call<CliTokenRow[]>("/api/auth/tokens"),
  revokeCliToken: (id: string) => call(`/api/auth/tokens/${encodeURIComponent(id)}`, { method: "DELETE" }),
  accounts: () => call<AccountRow[]>("/api/admin/accounts"),
  addAccount: (username: string, password: string) =>
    call<User>("/api/admin/accounts", json("POST", { username, password })),
  removeAccount: (username: string) => call(`/api/admin/accounts/${encodeURIComponent(username)}`, { method: "DELETE" }),
};

/** LLM 配置：锁定的默认配置 + 每人最多 3 套个人配置。 */
export const llm = {
  overview: () => call<LlmOverview>("/api/llm/confs"),
  create: (form: ConfIn) => call<LlmOverview>("/api/llm/confs", json("POST", form)),
  update: (id: string, form: ConfIn) => call<LlmOverview>(`/api/llm/confs/${encodeURIComponent(id)}`, json("PUT", form)),
  remove: (id: string) => call<LlmOverview>(`/api/llm/confs/${encodeURIComponent(id)}`, { method: "DELETE" }),
  /** conf："default" 测默认配置；个人配置编号 + 表单 = 没填的密钥用已存的；只给表单 = 测还没存的。 */
  test: (conf: string | null, form?: ConfIn) => call<ConfProbe>("/api/llm/test", json("POST", { conf, ...form })),
  /** 切换在用的配置（null = 默认）；个人配置要两组都跑通才切得过去。 */
  activate: (conf: string | null) => call<LlmOverview>("/api/llm/active", json("PUT", { conf })),
};

export const api = {
  lengthScale: () => call<LengthScale>("/api/length-scale"),
  estimate: (o: RunOptions) =>
    call<Estimate>("/api/runs/estimate", json("POST", { length: o.length, writer: o.writer, images: o.images })),
  createIntake: (text: string, files: File[]) => {
    const form = new FormData();
    form.append("text", text);
    files.forEach((f) => form.append("files", f, f.name));
    return call<Intake>("/api/intakes", { method: "POST", body: form });
  },
  intakes: () => call<IntakeRow[]>("/api/intakes"),
  intake: (id: string) => call<Intake>(`/api/intakes/${id}`),
  setRoles: (id: string, roles: Record<string, string>) =>
    call<Intake>(`/api/intakes/${id}/roles`, json("PUT", { roles })),
  /** autoRun：整理完直接开写初稿（待确认的条目按原样采用），不停下来等人工确认；choice 是档位和大纲确认闸。 */
  startDraft: (id: string, writer: string, simulated?: string, autoRun = false, choice?: WriteChoice) =>
    call<{ status: string }>(
      `/api/intakes/${id}/draft`,
      json("POST", { writer, simulated_reply: simulated || null, auto_run: autoRun, ...choice }),
    ),
  saveDraft: (id: string, draft: Draft) => call<Intake>(`/api/intakes/${id}/draft`, json("PUT", draft)),
  confirm: (id: string, o?: RunOptions, replay?: string) =>
    call<{ id: string }>(
      `/api/intakes/${id}/confirm`,
      json("POST", { ...o, replay: replay ? { source: replay, nearest: true } : null }),
    ),
  runs: () => call<RunRow[]>("/api/runs"),
  boardReplay: (id: string) => call<ReplayData>(`/api/runs/${id}/board-replay`),
  draftFiles: (id: string) =>
    load(`drafts:${id}`, () => call<Record<string, Record<number, string>>>(`/api/runs/${id}/draft-files`)),
  nodeContext: (id: string, node: string, draft?: number) =>
    call<{ records: { title: string; text: string }[]; output?: { title: string; text: string } | null }>(`/api/runs/${id}/node-context/${encodeURIComponent(node)}${draft ? "?draft=" + draft : ""}`),
  outputs: (id: string) => load(`outputs:${id}`, () => call<{ nodes: NodeOutput[] }>(`/api/runs/${id}/outputs`)),
  run: (id: string) =>
    load(`run:${id}`, () => call<RunDetail>(`/api/runs/${id}`).then((d) => (noteStatus(id, d.status), d))),
  /** 同一份方案的各轮；新的一轮改稿会让它变，所以每次都向服务器要。 */
  versions: (id: string) => call<RunVersion[]>(`/api/runs/${id}/versions`),
  diagnosis: (id: string) => call<{ markdown: string }>(`/api/runs/${encodeURIComponent(id)}/diagnosis`),
  /** 续跑。等大纲确认时 feedback 是对大纲的意见，空 = 照原大纲开写；等修改单确认时 dropped 是取消勾选的节。 */
  retry: (id: string, budget: number | null, feedback?: string, dropped?: string[]) =>
    call<{ status: string }>(`/api/runs/${id}/retry`, json("POST", { budget_yuan: budget, feedback: feedback || null, dropped: dropped ?? [] })),
  /** 对已交付的一版提修改意见：开一轮改稿，AI 先拟修改单。 */
  edit: (id: string, feedback: string) =>
    call<{ id: string; status: string; version: number; base: string; base_version: number; note: string }>(`/api/runs/${id}/edits`, json("POST", { feedback })),
  editPlan: (id: string) => call<EditPlan>(`/api/runs/${id}/edit-plan`),
};

// 每个整理单提交时选的篇幅、模型等，确认开跑时要用；存在浏览器里（读写失败就用默认值）。
const OPTIONS_KEY = "presales:intake-options:";
export function saveOptions(intakeId: string, options: RunOptions): void {
  try {
    localStorage.setItem(OPTIONS_KEY + intakeId, JSON.stringify(options));
  } catch {
    /* 隐私模式等情况下存不了，确认时用默认值 */
  }
}
export function loadOptions(intakeId: string, fallback: RunOptions): RunOptions {
  try {
    const raw = localStorage.getItem(OPTIONS_KEY + intakeId);
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
  } catch {
    return fallback;
  }
}
