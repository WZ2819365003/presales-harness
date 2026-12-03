import { Download, LoaderCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";
import { api, type Intake } from "../api";
import { clock } from "../demo/replay";
import type { LiveState } from "../run/live";
import { FlowTreeView } from "../flowtree/FlowTreeView";
import { useFlowTree } from "../flowtree/useFlowTree";
import { RunBoardView } from "../run/RunBoardView";
import { useRunBoard } from "../run/useRunBoard";
import { Composer } from "./Composer";
import { taskKind } from "./tasks";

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

/** 资料与上下文：这一轮用了什么资料、规划把要点怎么分给各节。 */
function RunContext({ state }: { state: LiveState }) {
  const keys = Object.keys(state.sections).sort();
  return (
    <>
      <Section title="用户提供资料">
        <p className="text-sm leading-6 text-muted-foreground">
          {state.material.customerText ? "附件整理后确认的事实，加上整理前的客户原文，一起交给写作。" : "情景交底，直接交给写作。"}
          {state.material.facts !== null && ` 已核验事实 ${state.material.facts} 条，按节分发。`}
          {state.material.samples !== null && ` 写法样板 ${state.material.samples} 条。`}
        </p>
      </Section>
      <Section title="网上检索补充信息">
        <p className="text-sm text-muted-foreground">未启用。上线后，网上找到的内容会标“外部补充，待确认”，确认后才会用上。</p>
      </Section>
      <Section title="规划给各节的要点">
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
      </Section>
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
}: {
  title: string;
  status: { label: string; tone: "live" | "ok" | "warn" | "error" | "idle" };
  tab: Tab;
  setTab: (t: Tab) => void;
  board: React.ReactNode;
  context: React.ReactNode;
  result: React.ReactNode;
  footer: React.ReactNode;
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

/** 按事件能力选渲染器：有容器树的运行用通用树视图；建树之前的老运行仍用五列看板。 */
function RunCanvas({ id, board }: { id: string; board: ReturnType<typeof useRunBoard> }) {
  const flow = useFlowTree(id);
  if (flow.replica.state) return <div className="size-full p-2"><FlowTreeView state={flow.replica.state} bottomInset={96} /></div>;
  if (flow.link === "missing") return <RunBoardView id={id} board={board} />;
  return null;
}

function RunTask({ id }: { id: string }) {
  const board = useRunBoard(id);
  const [tab, setTab] = useState<Tab>("board");
  const { meta, state } = board;
  const tone = !meta ? "idle" : state.run.status === "finished" ? "ok" : state.run.status === "error" ? "error" : "live";
  const label = !meta ? "读取中" : state.run.status === "finished" ? "已交付" : state.run.status === "error" ? "已暂停" : "进行中";
  return (
    <TaskFrame
      title={meta?.name ?? id}
      status={{ label, tone }}
      tab={tab}
      setTab={setTab}
      board={<RunCanvas id={id} board={board} />}
      context={meta ? <RunContext state={state} /> : null}
      result={meta ? <RunResult id={id} state={state} /> : null}
      footer={<Composer disabledNote="修改要求（比如“第三章写保守一点”）在第一版之后开放" />}
    />
  );
}

/** 还没开跑的任务：整理中、待确认或整理失败。 */
function IntakeTask({ id }: { id: string }) {
  const [intake, setIntake] = useState<Intake | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("board");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let stop = false;
    const load = () =>
      api.intake(id).then((i) => {
        if (stop) return;
        setIntake(i);
        if (i.run_id) window.location.hash = `#/tasks/${i.run_id}`;
        // 直接开写的任务：整理完到开跑之间还有几秒，继续等运行编号出现
        const starting = i.status === "drafted" && i.auto_run && !i.error && !i.run_id;
        if (i.status === "drafting" || starting) window.setTimeout(load, 3000);
      }).catch((e: Error) => !stop && setError(e.message));
    void load();
    return () => { stop = true; };
  }, [id, attempt]);
  const startDraft = () => api.startDraft(id, "doubao", undefined, true).then(() => setAttempt((n) => n + 1)).catch((e: Error) => setError(e.message));
  if (error) return <Empty>读取任务失败：{error}</Empty>;
  if (!intake) return <Empty>正在读取任务……</Empty>;
  const facts = Object.values(intake.draft?.sections ?? {}).flat();
  const open = intake.open_items.length;
  const status =
    intake.status === "drafting" ? { label: "整理中", tone: "live" as const } :
    intake.status === "extracted" ? { label: "待整理", tone: "idle" as const } :
    intake.status === "drafted" && intake.auto_run && !intake.error ? { label: "开写中", tone: "live" as const } :
    intake.status === "drafted" ? { label: open ? `待确认 ${open} 项` : "待确认", tone: "warn" as const } :
    { label: "整理失败", tone: "error" as const };
  return (
    <TaskFrame
      title={intake.draft?.name || intake.files[0]?.name || "新任务"}
      status={status}
      tab={tab}
      setTab={setTab}
      board={
        <div className="px-8 py-10">
          {intake.status === "extracted" ? (
            <div className="max-w-xl rounded-lg border border-border p-5">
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
              <LoaderCircle className="size-4 animate-spin motion-reduce:animate-none" /> 正在整理资料：读附件、提炼事实、核对数字……
            </p>
          ) : intake.status === "drafted" && intake.auto_run && !intake.error ? (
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
      }
      context={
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

export function TaskView({ id }: { id: string }) {
  return taskKind(id) === "intake" ? <IntakeTask key={id} id={id} /> : <RunTask key={id} id={id} />;
}
