import { Download, History, LoaderCircle, RotateCcw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { api, type Intake, type RunDetail } from "../api";
import { clock } from "../demo/replay";
import { liveState, type LiveState } from "../run/live";
import { filesAtCursor, replayFrames } from "../flowtree/boardReplay";
import { Playback } from "../board/Playback";
import { useReplay } from "../demo/useReplay";
import { CanvasBoard } from "./CanvasBoard";
import { NodeContext } from "./NodeContext";
import { IntakeSteps } from "./BusinessBoard";
import type { FlowNode } from "../flowtree/core";
import { useFlowTree } from "../flowtree/useFlowTree";
import { RunBoardView } from "../run/RunBoardView";
import { useRunBoard } from "../run/useRunBoard";
import { Composer } from "./Composer";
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
type ParameterSource = {
  name: string; value: number; unit: string; origin: string; status?: string;
  sources: string[]; references: SourceLink[];
};

function SourceLinks({ links }: { links: SourceLink[] }) {
  return links.filter(r => /^https?:\/\//i.test(r.url)).map((r, i) =>
    <a key={i} href={r.url} target="_blank" rel="noreferrer" className="mt-1 block break-words text-xs text-primary underline">{r.title || r.url}</a>);
}

/** 资料与上下文：这一轮用了什么资料、规划把要点怎么分给各节。 */
function RunContext({ state, web, webOnly = false }: { state: LiveState; web?: FlowNode; webOnly?: boolean }) {
  const keys = Object.keys(state.sections).sort();
  const references = (web?.meta?.references ?? []) as SourceLink[];
  const parameters = (web?.meta?.parameters ?? []) as ParameterSource[];
  return (
    <>
      {!webOnly && <Section title="用户提供资料">
        <p className="text-sm leading-6 text-muted-foreground">
          {state.material.customerText ? "附件整理后确认的事实，加上整理前的客户原文，一起交给写作。" : "情景交底，直接交给写作。"}
          {state.material.facts !== null && ` 已核验事实 ${state.material.facts} 条，按节分发。`}
          {state.material.samples !== null && ` 写法样板 ${state.material.samples} 条。`}
        </p>
      </Section>}
      <Section title="网上检索补充信息">
        <p className="text-sm text-muted-foreground">{web?.message?.text ?? "本轮暂无联网补充记录。"}</p>
        <SourceLinks links={references} />
      </Section>
      {parameters.length > 0 && <Section title="交底采用的测算参数">
        <dl className="max-w-2xl divide-y divide-border">
          {parameters.map(p => <div key={p.name} className="grid grid-cols-2 gap-3 py-2 text-sm">
            <dt>{p.name}</dt>
            <dd>{p.value} {p.unit}
              <p className="mt-1 text-xs text-muted-foreground">{[p.origin, ...p.sources, p.status === "ok" ? "已核对" : p.status].filter(Boolean).join(" · ")}</p>
              <SourceLinks links={p.references} />
            </dd>
          </div>)}
        </dl>
      </Section>}
      {!webOnly && <Section title="规划给各节的要点">
        {keys.length === 0 ? (
          <p className="text-sm text-muted-foreground">规划完成后显示。</p>
        ) : (
          <div className="grid gap-x-10 gap-y-5 lg:grid-cols-2">
            {keys.map((key) => {
              const s = state.sections[key]!;
              return (
                <div key={key}>
                  <div className="flex items-baseline gap-2">
                    <span className="font-mono text-xs text-muted-foreground">{key}</span>
                    <span className="text-sm font-medium">{s.heading}</span>
                  </div>
                  <ul className="mt-2 space-y-1 text-[13px] leading-6">
                    {s.points.map((p) => <li key={p}>{p}</li>)}
                    {s.expand.map((p) => <li key={p} className="text-muted-foreground">{p}</li>)}
                  </ul>
                </div>
              );
            })}
          </div>
        )}
      </Section>}
    </>
  );
}

/** 成品：交付的 Word 和这一轮的花费。 */
function RunResult({ id, state }: { id: string; state: LiveState }) {
  if (state.run.status !== "finished") {
    return <Empty>{state.run.status === "error" ? `运行暂停：${state.run.error ?? ""}` : "写完、过闸之后，Word 会出现在这里。"}</Empty>;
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
      <div className="font-serif text-3xl font-semibold">{state.run.filename}</div>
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
        <a href={`#/runs/${id}`} className="inline-flex items-center rounded-md border border-border px-4 py-2 text-sm transition-colors hover:border-foreground/40">
          评分与诊断报告
        </a>
      </div>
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
      </header>
      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)} className="flex min-h-0 flex-1 flex-col gap-0">
        <TabsList variant="line" className="h-auto w-full justify-start gap-7 rounded-none border-b border-border bg-transparent px-8 py-0">
          <TabsTrigger value="board" className="flex-none rounded-none px-0 pb-3 text-[13px]">运行看板</TabsTrigger>
          <TabsTrigger value="context" className="flex-none rounded-none px-0 pb-3 text-[13px]">资料与上下文</TabsTrigger>
          <TabsTrigger value="result" className="flex-none rounded-none px-0 pb-3 text-[13px]">成品</TabsTrigger>
        </TabsList>
        {toolbar}
        <div className="min-h-0 flex-1 overflow-y-auto">
          <TabsContent value="board" className="h-full">{board}</TabsContent>
          <TabsContent value="context" className="pb-28">{context}</TabsContent>
          <TabsContent value="result" className="pb-28">{result}</TabsContent>
        </div>
      </Tabs>
      {/* 输入框浮在内容（拓扑图）下沿，拉长、靠下；只有输入框本身接收鼠标 */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 px-10 pb-5">
        <div className="pointer-events-auto mx-auto w-full max-w-[1120px]">{footer}</div>
      </div>
    </div>
  );
}

function RunTask({ id }: { id: string }) {
  const board = useRunBoard(id);
  const flow = useFlowTree(id, "business");
  const tree = flow.replica.state;
  const [tab, setTab] = useState<Tab>("board");
  const [selected, setSelected] = useState("intake");
  const [selectedDraft, setSelectedDraft] = useState<number>();
  const [files, setFiles] = useState<Record<string, Record<number, string>>>({});
  const finishedDrafts = Object.values(board.state.sections).reduce((sum, s) => sum + s.drafts.length, 0);
  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      api.draftFiles(id).then((result) => { if (active) setFiles(result); }).catch(() => {});
    }, 100);
    return () => { active = false; window.clearTimeout(timer); };
  }, [id, finishedDrafts, board.terminal]);
  const detail = (n: FlowNode, draft?: number) => { setSelected(n.id); setSelectedDraft(draft); setTab("context"); };
  const select = (key: string) => { setSelected(key); setSelectedDraft(undefined); };
  const sectionKey = selected.startsWith("sec:") ? selected.slice(4) : "";
  const archived = Object.keys(files[sectionKey] ?? {}).map(Number);
  const draft = selectedDraft ?? (sectionKey ? board.state.sections[sectionKey]?.draft || Math.max(0, ...archived) || undefined : undefined);
  const { meta, state } = board;
  const tone = !meta ? "idle" : state.run.status === "finished" ? "ok" : state.run.status === "error" ? "error" : "live";
  const label = !meta ? "读取中" : state.run.status === "finished" ? "已交付" : state.run.status === "error" ? "已暂停" : "进行中";
  return (
    <TaskFrame
      toolbar={board.terminal && meta?.events.some(e => e.ag) && tab === "board" && (
        <div className="canvas-replay-entry">
          <a href={`#/tasks/${id}/replay`}><History size={15} />从头回放</a>
        </div>
      )}
      title={meta?.name ?? id}
      status={{ label, tone }}
      tab={tab}
      setTab={setTab}
      board={tree ? <CanvasBoard runId={id} state={tree} sections={state.sections} files={files} detail={detail} /> : flow.link === "missing" ? <RunBoardView id={id} board={board} /> : <Empty>正在读取运行看板……</Empty>}
      context={tree ? <NodeContext runId={id} tree={tree} selected={selected} select={select} draft={draft} draftFile={draft && files[sectionKey]?.[draft] || undefined} live={state} sources={<RunContext state={state} web={tree.nodes.web} webOnly />} /> : meta ? <RunContext state={state} /> : null}
      result={meta ? <RunResult id={id} state={state} /> : null}
      footer={<Composer disabledNote="修改要求（比如“第三章写保守一点”）在第一版之后开放" />}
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
  const sectionKey = selection.id.startsWith("sec:") ? selection.id.slice(4) : "";
  const draft = selection.draft ?? state.sections[sectionKey]?.draft;
  const draftFile = draft ? available[sectionKey]?.[draft] : undefined;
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
    context={<NodeContext key={selection.id} runId={id} tree={tree} selected={selection.id}
      select={key => select({ id: key })} draft={draft} draftFile={draftFile} historical
      live={state} sources={<RunContext state={state} web={tree.nodes.web} webOnly />} />}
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
              <button type="button" onClick={startDraft} className="mt-4 inline-flex rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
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
              <button type="button" disabled={retrying} onClick={retryStart}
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
          selected={selected} select={setSelected} sources={<Section title="公开参考"><SourceLinks links={[...Object.values(intake.draft?.financial ?? {}).flatMap(p=>p.references ?? []), ...intake.financial_references ?? []]} /></Section>} /> :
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
