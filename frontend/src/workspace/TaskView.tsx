import { Download, History, LoaderCircle, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { api, type EditPlan, type Intake, type RunDetail, type RunVersion } from "../api";
import { stored } from "../runCache";
import { clock } from "../demo/replay";
import { liveState, type LiveState } from "../run/live";
import { filesAtCursor, replayFrames } from "../flowtree/boardReplay";
import { Playback } from "../board/Playback";
import { useReplay } from "../demo/useReplay";
import { CanvasBoard } from "./CanvasBoard";
import { NodeContext } from "./NodeContext";
import { OutputTree } from "./OutputTree";
import { IntakeSteps } from "./BusinessBoard";
import type { FlowNode } from "../flowtree/core";
import { useFlowTree } from "../flowtree/useFlowTree";
import { RunBoardView } from "../run/RunBoardView";
import { useRunBoard } from "../run/useRunBoard";
import { authStore } from "../auth";
import { Composer } from "./Composer";
import { WordPreview } from "./WordPreview";
import { RunDiagnosis } from "./RunDiagnosis";
import { autoStartState, taskKind } from "./tasks";

type Tab = "board" | "context" | "result";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-border px-8 py-6 last:border-b-0">
      <h3 className="mb-3 text-sm font-medium">{title}</h3>
      {children}
    </section>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="px-8 py-10 text-sm leading-6 text-muted-foreground">{children}</p>;
}

type SourceLink = { title: string; url: string };

function SourceLinks({ links }: { links: SourceLink[] }) {
  return links.filter(r => /^https?:\/\//i.test(r.url)).map((r, i) =>
    <a key={i} href={r.url} target="_blank" rel="noreferrer" className="mt-1 block break-words text-xs text-primary underline">{r.title || r.url}</a>);
}

/** 版本链：v1 → v2 …，点哪一版就看哪一版的 Word；只有一版时不显示。 */
// 同一份方案的各轮：按编号记在内存里，切版本时先显示已知的一份
const families = new Map<string, RunVersion[]>();
// 切版本时带着当前标签过去：看成品时切到 v1，看的还是 v1 的成品
let carriedTab: Tab | null = null;

const busyStatus = (s: string) => s !== "delivered" && s !== "failed";

/** 这份方案的各轮：先给内存里的，再向服务器核对（新的一轮改稿会让它变）。 */
function useFamily(id: string, status: string | undefined) {
  const [rows, setRows] = useState<RunVersion[]>(() => families.get(id) ?? []);
  useEffect(() => {
    let live = true;
    api.versions(id).then((r) => {
      for (const v of r) families.set(v.id, r);
      if (live) setRows(r);
    }).catch(() => {});
    return () => { live = false; };
  }, [id, status]);
  const delivered = rows.filter((r) => r.status === "delivered" && r.word);
  const latest = delivered.reduce<RunVersion | null>((a, b) => (!a || b.version > a.version ? b : a), null);
  const busy = rows.find((r) => r.version > 1 && busyStatus(r.status)) ?? null;
  return { rows, latest, busy };
}

/** 任务顶部的版本切换：正式版本 v1、v2……，正在改的一轮也列出；没跑完的尝试不占版本号，收在后面。 */
function VersionSwitch({ id, tab, rows }: { id: string; tab: Tab; rows: RunVersion[] }) {
  const formal = rows.filter((r) => r.status === "delivered" || busyStatus(r.status));
  const failed = rows.filter((r) => r.status === "failed");
  if (rows.length < 2) return null;
  const go = (to: string) => {
    if (to === id) return;
    carriedTab = tab;
    window.location.hash = `#/tasks/${to}`;
  };
  return (
    <nav aria-label="版本" className="ml-auto flex shrink-0 items-center gap-1 text-xs">
      {formal.map((r) => (
        <button
          key={r.id}
          type="button"
          onClick={() => go(r.id)}
          aria-current={r.id === id ? "true" : undefined}
          title={r.feedback ?? (r.version === 1 ? "初稿" : undefined)}
          className={cn(
            "rounded-md px-2.5 py-1 font-mono transition-colors",
            r.id === id ? "bg-primary/15 text-foreground" : "text-muted-foreground hover:bg-white/[0.06] hover:text-foreground",
          )}
        >
          v{r.version}{busyStatus(r.status) && <span className="ml-1 font-sans text-warning">修改中</span>}
        </button>
      ))}
      {failed.length > 0 && (
        <details className="relative">
          <summary className={cn("cursor-pointer list-none rounded-md px-2 py-1 text-muted-foreground hover:bg-white/[0.06]", failed.some((r) => r.id === id) && "bg-destructive/10 text-destructive")}>
            {failed.length} 次未完成
          </summary>
          <ul className="absolute right-0 z-30 mt-1 w-56 rounded-md border border-border bg-popover p-1 shadow-lg">
            {failed.map((r) => (
              <li key={r.id}>
                <button type="button" onClick={() => go(r.id)} className="w-full rounded px-2 py-1.5 text-left text-muted-foreground hover:bg-muted">
                  <span className="font-mono">{r.id.slice(-4)}</span>
                  <span className="ml-2">想改成 v{r.version}，没跑完</span>
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </nav>
  );
}

/** 成品：交付的 Word 和这一轮的花费。 */
function RunResult({ id, state: own, delivered, filename }: { id: string; state: LiveState; delivered?: boolean; filename?: string | null }) {
  const state = own;
  // 早期运行的事件流里没有收尾事件：以服务端的交付状态为准
  if (own.run.status !== "finished" && !delivered) {
    return <Empty>{own.run.status === "error" ? `这一轮没有完成：${own.run.error ?? ""}` : "写完、过闸之后，Word 会出现在这里。"}</Empty>;
  }
  const seconds = state.first && state.last ? (state.last - state.first) / 1000 : 0;
  const stats: [string, string][] = [
    ["定稿字数", `${state.counters.han.toLocaleString()} 字`],
    ["用时", clock(seconds)],
    ["费用（估）", `¥${state.counters.cost.toFixed(2)}`],
    ["模型调用", `${state.counters.calls} 次`],
    ["图", `${state.counters.figures} 张`],
  ];
  return (
    <div className="px-8 py-8">
      <div className="flex flex-col-reverse gap-6 lg:flex-row lg:items-start lg:justify-between">
      <div className="min-w-0">
      <div className="font-serif text-3xl font-semibold">{state.run.filename ?? filename}</div>
      <dl className="mt-6 grid max-w-2xl grid-cols-2 gap-x-10 gap-y-3 text-sm sm:grid-cols-5">
        {stats.map(([k, v]) => (
          <div key={k}>
            <dt className="text-xs text-muted-foreground">{k}</dt>
            <dd className="mt-1 font-mono tabular-nums">{v}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-8 flex gap-3">
        <a href={`/api/runs/${id}/download`} className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
          <Download className="size-4" /> 下载 Word
        </a>
      </div>
      </div>
      </div>
      <WordPreview runId={id} />
      <RunDiagnosis runId={id} />
    </div>
  );
}

function TaskFrame({
  title,
  status,
  tab,
  setTab,
  board,
  context,
  result,
  footer,
  toolbar,
  versions,
}: {
  title: string;
  status: { label: string; tone: "live" | "ok" | "warn" | "error" | "idle" };
  tab: Tab;
  setTab: (t: Tab) => void;
  board: React.ReactNode;
  context: React.ReactNode;
  result: React.ReactNode;
  footer?: React.ReactNode;
  toolbar?: React.ReactNode;
  versions?: React.ReactNode;
}) {
  const pill = {
    live: "bg-primary/10 text-primary",
    ok: "bg-success/10 text-success",
    warn: "bg-warning/10 text-warning",
    error: "bg-destructive/10 text-destructive",
    idle: "bg-white/[0.05] text-muted-foreground",
  }[status.tone];
  const dot = { live: "bg-primary animate-pulse motion-reduce:animate-none", ok: "bg-success", warn: "bg-warning", error: "bg-destructive", idle: "bg-muted-foreground" }[status.tone];
  return (
    <div className="relative flex h-full min-w-0 flex-col">
      <header className="flex items-center gap-3 px-8 pt-6 pb-4">
        <h1 className="min-w-0 truncate font-serif text-[22px] leading-tight font-semibold" title={title}>{title}</h1>
        <span className={cn("inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs", pill)}>
          <span className={cn("size-1.5 rounded-full", dot)} aria-hidden />
          {status.label}
        </span>
        {versions}
      </header>
      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} className="flex min-h-0 flex-1 flex-col gap-0">
        <TabsList variant="line" className="h-auto w-full justify-start gap-7 rounded-none border-b border-border bg-transparent px-8 py-0">
          <TabsTrigger value="board" className="flex-none rounded-none px-0 pb-3 text-[13px]">运行看板</TabsTrigger>
          <TabsTrigger value="context" className="flex-none rounded-none px-0 pb-3 text-[13px]">资料与上下文</TabsTrigger>
          <TabsTrigger value="result" className="flex-none rounded-none px-0 pb-3 text-[13px]">成品</TabsTrigger>
        </TabsList>
        {toolbar}
        <div className="min-h-0 flex-1 overflow-y-auto">
          {/* 三个标签打开任务就都挂上、切走也不卸：后台先加载好，切回来不重新渲染 */}
          <TabsContent value="board" forceMount className="h-full data-[state=inactive]:hidden">{board}</TabsContent>
          <TabsContent value="context" forceMount className="pb-28 data-[state=inactive]:hidden">{context}</TabsContent>
          <TabsContent value="result" forceMount className="pb-28 data-[state=inactive]:hidden">{result}</TabsContent>
        </div>
      </Tabs>
      {/* 输入框浮在内容（拓扑图）下沿，拉长、靠下；只有输入框本身接收鼠标 */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 z-20 px-10 pb-5">
        <div className="pointer-events-auto mx-auto w-full max-w-[1120px]">{footer}</div>
      </div>
    </div>
  );
}

/** 大纲确认闸停住时的输入框：同意直接开写；写了意见就按意见改一次大纲再开写。 */
function OutlineAnswer({ id, onSent }: { id: string; onSent: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const answer = (text: string) => {
    setBusy(true);
    setError("");
    api.retry(id, null, text).then(onSent, (e: Error) => { setError(e.message); setBusy(false); });
  };
  return (
    <>
      {error && <p role="alert" className="mb-2 text-sm text-destructive">没有提交：{error}</p>}
      <Composer
        busy={busy}
        placeholder="大纲待确认：点看板上红色的“统稿规划”看大纲。有意见写在这里，不填直接开写"
        approve={{ label: "同意并开写", onClick: () => answer("") }}
        onSend={(text) => answer(text)}
      />
    </>
  );
}

/** 已交付的一版：写修改意见，开一轮改稿（AI 先拟修改单，确认后才改）。 */
function EditFeedback({ id, base, viewing }: { id: string; base: number; viewing: number | null }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = (text: string) => {
    if (!text.trim()) return;
    setBusy(true);
    setError("");
    api.edit(id, text.trim()).then(
      (r) => { window.location.hash = `#/tasks/${r.id}`; },
      (e: Error) => { setError(e.message); setBusy(false); },
    );
  };
  return (
    <>
      {error && <p role="alert" className="mb-2 text-sm text-destructive">没有提交：{error}</p>}
      <p className={cn("mb-2 text-xs", viewing !== base ? "text-warning" : "text-muted-foreground")}>
        将基于 v{base}（最新交付版）修改{viewing !== base && viewing !== null ? `；你正在看的是 v${viewing}` : ""}
      </p>
      <Composer
        busy={busy}
        textOnly
        maxLength={4000}
        placeholder="写修改意见，比如“投资改成 100 万”“第三章写保守一点”“加一节安全防护”。AI 先列出要改的节给你确认"
        onSend={(text) => send(text)}
      />
    </>
  );
}

/** 修改单待确认：列出要改的节，用户可以取消勾选（必做项除外），确认后开始改稿。 */
function EditAnswer({ id, onSent }: { id: string; onSent: () => void }) {
  const [plan, setPlan] = useState<EditPlan | null>(null);
  const [dropped, setDropped] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    api.editPlan(id).then(setPlan, (e: Error) => setError(e.message));
  }, [id]);
  const toggle = (key: string) =>
    setDropped((d) => (d.includes(key) ? d.filter((k) => k !== key) : [...d, key]));
  const confirm = () => {
    setBusy(true);
    setError("");
    api.retry(id, null, undefined, dropped).then(onSent, (e: Error) => { setError(e.message); setBusy(false); });
  };
  // 取消一节，依赖它的节也跟着取消（与后端 dropped_with_dependents 一致）
  const gone = new Set<string>();
  if (plan) {
    for (const k of dropped) if (plan.改动.some((i) => i.节 === k && !i.必做)) gone.add(k);
    let changed = true;
    while (changed) {
      changed = false;
      for (const i of plan.改动) {
        if (!gone.has(i.节) && !i.必做 && i.依赖.some((d) => gone.has(d))) { gone.add(i.节); changed = true; }
      }
    }
  }
  const kept = plan ? plan.改动.length - gone.size : 0;
  const empty = plan !== null && kept === 0 && !plan.测算 && !plan.结构;
  return (
    <div className="rounded-2xl border border-border bg-card/95 p-5 shadow-lg backdrop-blur">
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <h2 className="text-sm font-medium">修改单</h2>
        {plan && <span className="text-xs text-muted-foreground">要改 {kept} 节{plan.删除.length > 0 && `，删去 ${plan.删除.join("、")}`}</span>}
      </div>
      {!plan && !error && <p className="text-sm text-muted-foreground">正在读取修改单……</p>}
      {plan && (
        <>
          <p className="text-sm">{plan.摘要 || plan.意见}</p>
          {plan.覆盖 && <p className="mt-1 text-xs text-muted-foreground">与之前的意见冲突处按这次的为准：{plan.覆盖}</p>}
          {plan.测算 && <p className="mt-1 text-xs text-muted-foreground">测算口径按意见重算：{plan.测算}</p>}
          {plan.结构 && (
            <p className="mt-1 text-xs text-muted-foreground">
              结构调整后：{plan.结构.章.map((c) => c.标题).join(" / ")}
            </p>
          )}
          {plan.建议重跑 && (
            <p className="mt-2 rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
              这次改动超过原方案一半的节，整份重新生成可能更省事；仍可以确认按修改单局部改。
            </p>
          )}
          <ul className="mt-3 max-h-56 space-y-1.5 overflow-y-auto pr-1">
            {plan.改动.map((item) => (
              <li key={item.节}>
                <label className={cn("flex items-start gap-2.5 rounded-lg px-2 py-1.5 text-sm", !item.必做 && "cursor-pointer hover:bg-white/[0.04]")}>
                  <input
                    type="checkbox"
                    className="mt-1 accent-[var(--color-primary)]"
                    checked={!gone.has(item.节)}
                    disabled={item.必做 || busy || (gone.has(item.节) && !dropped.includes(item.节))}
                    onChange={() => toggle(item.节)}
                  />
                  <span className="min-w-0">
                    <span className="font-medium">{item.节} {item.动作}</span>
                    {item.依赖.length > 0 && <span className="ml-2 text-xs text-muted-foreground">等 {item.依赖.join("、")} 改完</span>}
                    {item.必做 && <span className="ml-2 text-xs text-muted-foreground">必做</span>}
                    {gone.has(item.节) && !dropped.includes(item.节) && (
                      <span className="ml-2 text-xs text-warning">它要等的节取消了，这一节也不改</span>
                    )}
                    <span className="block text-muted-foreground">{item.要求}</span>
                    {item.理由 && <span className="block text-xs text-muted-foreground/80">{item.理由}</span>}
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-destructive">{error}</p>}
      <div className="mt-4 flex justify-end">
        <button
          type="button"
          disabled={!plan || busy || empty}
          title={empty ? "全部取消后什么都不改；至少保留一项" : undefined}
          onClick={confirm}
          className="rounded-full bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50"
        >
          {busy ? "提交中……" : "确认修改"}
        </button>
      </div>
    </div>
  );
}

function RunTask({ id }: { id: string }) {
  const [round, setRound] = useState(0);
  const board = useRunBoard(id, round);
  const flow = useFlowTree(id, "business", round);
  const tree = flow.replica.state;
  const [tab, setTab] = useState<Tab>(() => { const t = carriedTab ?? "board"; carriedTab = null; return t; });
  const [selected, setSelected] = useState("intake");
  const [files, setFiles] = useState<Record<string, Record<number, string>>>({});
  const family = useFamily(id, board.meta?.status);
  const finishedDrafts = Object.values(board.state.sections).reduce((sum, s) => sum + s.drafts.length, 0);
  useEffect(() => {
    let active = true;
    void stored<Record<string, Record<number, string>>>(`drafts:${id}`).then((d) => {
      if (active && d) setFiles((f) => (Object.keys(f).length ? f : d));
    });
    const timer = window.setTimeout(() => {
      api.draftFiles(id).then((result) => { if (active) setFiles(result); }).catch(() => {});
    }, 100);
    return () => { active = false; window.clearTimeout(timer); };
  }, [id, finishedDrafts, board.terminal]);
  const detail = (n: FlowNode) => { setSelected(n.id); setTab("context"); };
  const { meta, state } = board;
  // 每批小节定稿后端都会把节点结果存一次；详情页跟着刷新
  const saved = board.events.filter((e) => e.ag?.name === "wave.done").length;
  // 每出一张图刷新一次，配图节点的缩略图逐张出现
  const drawn = board.events.filter((e) => e.ag?.name === "figure").length;
  // 规划、大纲等步骤一结束就把结果存好了；不等写作批次，步骤结束就刷新
  const steps = board.events.filter((e) => e.ag?.type === "STEP_FINISHED" || e.ag?.name === "plan.reused").length;
  const reviewing = meta?.status === "outline_review";
  const editing = meta?.status === "edit_review";
  const delivered = meta?.status === "delivered" || state.run.status === "finished";
  const tone = !meta ? "idle" : reviewing || editing ? "warn" : delivered ? "ok" : state.run.status === "error" ? "error" : "live";
  const label = !meta ? "读取中" : reviewing ? "待确认大纲" : editing ? "待确认修改单" : delivered ? "已交付" : state.run.status === "error" ? "未完成" : "进行中";
  const title = meta?.name ?? id;
  const mine = family.rows.find((r) => r.id === id);
  const viewing = mine && mine.status !== "failed" ? mine.version : null;
  return (
    <TaskFrame
      toolbar={board.terminal && meta?.events.some(e => e.ag) && tab === "board" && (
        <div className="canvas-replay-entry">
          <a href={`#/tasks/${id}/replay`}><History size={15} />从头回放</a>
        </div>
      )}
      title={title}
      status={{ label, tone }}
      versions={<VersionSwitch id={id} tab={tab} rows={family.rows} />}
      tab={tab}
      setTab={setTab}
      board={tree ? <CanvasBoard runId={id} state={tree} sections={state.sections} files={files} detail={detail} /> : flow.link === "missing" ? <RunBoardView id={id} board={board} /> : <Empty>正在读取运行看板……</Empty>}
      context={<OutputTree runId={id} focus={selected} refresh={`${state.run.status}|${meta?.stages.map(s => s.status).join() ?? ""}|${saved}|${drawn}|${steps}`} />}
      result={meta ? <RunResult id={id} state={state} delivered={meta.status === "delivered"} filename={meta.filename} /> : null}
      footer={reviewing
        ? <OutlineAnswer id={id} onSent={() => setRound((r) => r + 1)} />
        : editing
          ? <EditAnswer id={id} onSent={() => setRound((r) => r + 1)} />
          : family.busy && family.busy.id !== id
            ? <Composer disabledNote={`v${family.busy.version} 正在修改，改完后可以继续提意见`} />
            : family.latest && !meta?.replay && !(family.busy && family.busy.id === id)
              ? <EditFeedback id={id} base={family.latest.version} viewing={viewing} />
              : <Composer disabledNote="修改意见在这一版交付后开放（比如“第三章写保守一点”）" />}
    />
  );
}

type Recording = {
  frames: ReturnType<typeof replayFrames>;
  meta: RunDetail;
  files: Record<string, Record<number, string>>;
};

function ReplayTask({ id }: { id: string }) {
  const [recording, setRecording] = useState<Recording | null>(null);
  const [error, setError] = useState("");
  const [request, setRequest] = useState(0);
  useEffect(() => {
    let active = true;
    setError("");
    Promise.all([api.boardReplay(id), api.run(id), api.draftFiles(id)])
      .then(([data, meta, files]) => {
        if (active) setRecording({ frames: replayFrames(data), meta, files });
      })
      .catch((e: Error) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [id, request]);
  if (recording) return <RecordedTask id={id} recording={recording} />;
  return <div className="space-y-3 p-7 text-sm">
    <a className="text-primary" href={`#/tasks/${id}`}>返回任务</a>
    <p role="status">{error || "正在读取回放记录…"}</p>
    {error && <button onClick={() => setRequest(n => n + 1)}>重新读取</button>}
  </div>;
}

function RecordedTask({ id, recording }: { id: string; recording: Recording }) {
  const { frames, meta, files } = recording;
  const duration = frames[frames.length - 1]!.at;
  const player = useReplay(duration, 1);
  const [tab, setTab] = useState<Tab>("board");
  const [selection, select] = useState<{ id: string; draft?: number }>({ id: "intake" });
  let frame = frames[0]!;
  for (const candidate of frames) {
    if (candidate.at > player.t) break;
    frame = candidate;
  }
  const tree = frame.tree;
  const state = useMemo(() => liveState(meta.events.filter((e, i) => (e.seq ?? i) <= frame.seq)), [meta, frame.seq]);
  const available = useMemo(() => filesAtCursor(files, state), [files, state]);
  function changeTab(next: Tab) {
    if (next !== "board") player.pause();
    setTab(next);
  }
  const detail = (n: FlowNode, draft?: number) => { select({ id: n.id, draft }); changeTab("context"); };
  return <TaskFrame title={meta.name ?? id} tab={tab} setTab={changeTab}
    status={{ label: "历史回放", tone: "idle" }}
    toolbar={<div className="canvas-playback">
      <div className="canvas-playback-status"><History size={15} />
        <strong>{frame.label}</strong><time>{clock(player.t)} / {clock(duration)}</time>
      </div>
      <div className="canvas-playback-controls">
        <Playback {...player} duration={duration} seek={t => { player.pause(); setTab("board"); player.seek(t); }}
          toggle={player.toggle} />
        <button type="button" aria-label="从头重播" title="从头重播" onClick={() => { setTab("board"); player.restart(); }}><RotateCcw size={15} /></button>
        <a href={`#/tasks/${id}`}>退出回放</a>
      </div>
    </div>}
    board={<CanvasBoard runId={id} state={tree} sections={state.sections} files={available} detail={detail} />}
    context={<OutputTree runId={id} focus={selection.id} />}
    result={<RunResult id={id} state={state} />} />;
}

/** 还没开跑的任务：整理中、待确认或整理失败。 */
export type IntakeLaunch = { intake: Intake; pending: boolean; error?: string };

function IntakeTask({ id, launch }: { id: string; launch: IntakeLaunch | null }) {
  const [selected,setSelected] = useState("intake");
  const [intake, setIntake] = useState<Intake | null>(launch?.intake ?? null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("board");
  const [attempt, setAttempt] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const [retryError, setRetryError] = useState("");
  async function retryStart() {
    setRetrying(true);
    setRetryError("");
    try {
      const run = await api.confirm(id);
      window.location.hash = `#/tasks/${run.id}`;
    } catch (e) {
      setRetryError(e instanceof Error ? e.message : "开写失败，请重试。");
    } finally {
      setRetrying(false);
    }
  }
  const pending = launch?.pending === true;
  useEffect(() => {
    if (pending) return;
    let stop = false;
    let timer: number | undefined;
    const load = () =>
      api.intake(id).then((i) => {
        if (stop) return;
        setIntake(i);
        setError(null);
        if (i.run_id) window.location.hash = `#/tasks/${i.run_id}`;
        // 直接开写的任务：整理完到开跑之间还有几秒，继续等运行编号出现
        const phase = autoStartState(i);
        if (i.status === "drafting" || phase === "starting" || phase === "prepared") timer = window.setTimeout(load, 1000);
      }).catch((e: Error) => !stop && setError(e.message));
    void load();
    return () => { stop = true; window.clearTimeout(timer); };
  }, [id, attempt, pending]);
  const startDraft = () => api.startDraft(id, "doubao", undefined, true).then(() => setAttempt((n) => n + 1)).catch((e: Error) => setError(e.message));
  if (error) return <Empty>读取任务失败：{error}</Empty>;
  if (!intake) return <Empty>正在读取任务……</Empty>;
  const facts = Object.values(intake.draft?.sections ?? {}).flat();
  const open = intake.open_items.length;
  const phase = autoStartState(intake);
  const prepared = phase === "retry" || phase === "prepared";
  const status =
    prepared ? { label: intake.error || retryError ? "入队失败" : "等待入队", tone: "warn" as const } :
    intake.status === "drafting" ? { label: "整理中", tone: "live" as const } :
    pending ? { label: "正在启动", tone: "live" as const } :
    intake.status === "extracted" ? { label: "待整理", tone: "idle" as const } :
    phase === "starting" ? { label: "开写中", tone: "live" as const } :
    intake.status === "drafted" ? { label: open ? `待确认 ${open} 项` : "待确认", tone: "warn" as const } :
    { label: "整理失败", tone: "error" as const };
  return (
    <TaskFrame
      title={intake.draft?.name || intake.files[0]?.name || "新任务"}
      status={status}
      tab={tab}
      setTab={setTab}
      board={
        <div className="flex h-full flex-col"><div className="px-6 pt-4">
          {!intake.canvas_tree && intake.input_nodes && <section className="mb-6"><h2 className="border-b border-border pb-3 font-serif text-lg font-semibold">消化素材</h2><IntakeSteps nodes={intake.input_nodes} /></section>}
          {pending ? (
            <p role="status" className="text-sm text-muted-foreground">正在提交资料整理任务…</p>
          ) : intake.status === "extracted" ? (
            <div className="max-w-xl rounded-lg border border-border p-5">
              {launch?.error && <p role="alert" className="mb-2 text-sm text-destructive">{launch.error}</p>}
              <div className="text-sm font-medium">资料已提取，还没开始整理</div>
              <p className="mt-2 text-sm leading-6 text-muted-foreground">
                已读入 {intake.files.length} 个附件{intake.blocks.length ? `、${intake.blocks.length} 段原文` : ""}。整理会调用模型提炼事实并核对数字，约 0.2 元。
              </p>
              <button type="button" onClick={() => (authStore.get().user ? startDraft() : authStore.askLogin())} className="mt-4 inline-flex rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
                开始整理
              </button>
            </div>
          ) : intake.status === "drafting" ? (
            <p className="flex items-center gap-2 text-sm text-primary">
              <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" /> 正在消化素材
            </p>
          ) : prepared ? (
            <div className="max-w-xl space-y-3">
              <p role="status" className="text-sm">{retryError || intake.error || "写作任务已准备好，正在等待入队。"}</p>
              <button type="button" disabled={retrying} onClick={() => (authStore.get().user ? retryStart() : authStore.askLogin())}
                className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-60">
                {retrying ? "正在重试……" : "重试开写"}
              </button>
            </div>
          ) : phase === "starting" ? (
            <p className="flex items-center gap-2 text-sm text-primary">
              <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" /> 资料整理好了，正在开写初稿……
            </p>
          ) : intake.status === "drafted" ? (
            <div className="max-w-xl rounded-lg border border-warning/50 p-5">
              <div className="text-sm font-medium">资料整理好了，确认后开写</div>
              {intake.error && <p className="mt-2 text-sm text-destructive">{intake.error}</p>}
              <p className="mt-2 text-sm leading-6 text-muted-foreground">
                整理出 {facts.length} 条事实{open ? `，其中 ${open} 项待你确认` : ""}。确认后冻结事实、开始写作，运行看板会在这里实时显示。
              </p>
              <a href={`#/intakes/${id}`} className="mt-4 inline-flex rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
                去确认
              </a>
            </div>
          ) : (
            <p className="text-sm text-destructive">整理失败：{intake.error}。可以在整理页重试。</p>
          )}
        </div>
        {intake.canvas_tree && <div className="min-h-0 flex-1"><CanvasBoard state={intake.canvas_tree} runId={id} detail={n=>{setSelected(n.id); setTab("context");}} /></div>}
        </div>
      }
      context={
        intake.canvas_tree ? <NodeContext tree={intake.canvas_tree} runId={id} intake={intake}
          selected={selected} select={setSelected} sources={<Section title="公开参考"><SourceLinks links={(intake.draft?.resources ?? []).flatMap(r=>r.references ?? [])} /></Section>} /> :
        facts.length ? (
          <Section title={`整理出的事实（${facts.length} 条）`}>
            <ul className="space-y-1.5 text-[13px] leading-6">
              {facts.map((f, i) => (
                <li key={`${f.text}-${i}`} className={cn(f.status === "待确认" && "text-warning")}>{f.text}</li>
              ))}
            </ul>
          </Section>
        ) : (
          <Empty>资料整理好之后，这里显示整理出的事实和资料文件。</Empty>
        )
      }
      result={<Empty>确认开写、写完之后，Word 会出现在这里。</Empty>}
      footer={<Composer disabledNote="确认开写后，可以在这里提修改要求（第一版之后开放）" />}
    />
  );
}

export function TaskView({ id, launch, replay }: { id: string; launch: IntakeLaunch | null; replay?: boolean }) {
  if (replay && taskKind(id) === "run") return <ReplayTask key={id} id={id} />;
  return taskKind(id) === "intake" ? <IntakeTask key={id} id={id} launch={launch} /> : <RunTask key={id} id={id} />;
}
