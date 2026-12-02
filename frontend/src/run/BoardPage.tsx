import { Download, RotateCcw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { BoardShell, EventFeed } from "@/board/BoardShell";
import { Playback } from "@/board/Playback";
import { api, type RunDetail, type RunEvent } from "../api";
import { clock } from "../demo/replay";
import { useReplay } from "../demo/useReplay";
import { focusOf, liveBoard, livePanel } from "./adapt";
import { eventTime, liveState, type LiveState } from "./live";

const TERMINAL = ["delivered", "failed", "budget_halted"];

function fmt(at: number, first: number | null): string {
  return clock(first ? (at - first) / 1000 : 0);
}

function Notice({ children }: { children: React.ReactNode }) {
  return (
    <div className="dark flex min-h-screen items-center justify-center bg-background px-8 text-foreground">
      <div className="max-w-md text-center text-sm leading-6 text-muted-foreground">{children}</div>
    </div>
  );
}

function Finish({ id, state, replay }: { id: string; state: LiveState; replay: () => void }) {
  const seconds = state.first && state.last ? (state.last - state.first) / 1000 : 0;
  return (
    <div className="flex flex-wrap items-end justify-between gap-6">
      <div>
        <div className="font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">已交付</div>
        <div className="mt-1 font-serif text-2xl font-semibold">{state.run.filename ?? "Word"}</div>
        <div className="mt-1 font-mono text-xs text-muted-foreground tabular-nums">
          用时 {clock(seconds)} · ¥{state.counters.cost.toFixed(2)} · {state.counters.calls} 次模型调用 · {state.counters.figures} 张图
        </div>
      </div>
      <div className="flex gap-3">
        <button type="button" onClick={replay} className="inline-flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm transition-colors hover:border-foreground/40">
          <RotateCcw className="size-4" /> 从头回放
        </button>
        <a href={`/api/runs/${id}/download`} className="inline-flex items-center gap-2 rounded-md bg-primary px-3 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
          <Download className="size-4" /> 下载 Word
        </a>
      </div>
    </div>
  );
}

/** 运行看板：进行中的运行实时跟随，已结束的运行可以回放。只吃结构化事件。 */
export function BoardPage({ id }: { id: string }) {
  const [meta, setMeta] = useState<RunDetail | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const refresh = useCallback(() => api.run(id).then(setMeta).catch((e: Error) => setError(e.message)), [id]);
  useEffect(() => {
    void refresh();
  }, [refresh]);

  // 先收历史，再接实时；运行结束时服务端发 complete
  useEffect(() => {
    setEvents([]);
    const source = new EventSource(`/api/runs/${id}/events`);
    source.addEventListener("progress", (message) => {
      const entry = JSON.parse((message as MessageEvent).data) as RunEvent;
      setEvents((old) => (old.some((e) => e.seq === entry.seq) ? old : [...old, entry]));
    });
    source.addEventListener("complete", () => {
      source.close();
      void refresh();
    });
    return () => source.close();
  }, [id, refresh]);

  const terminal = meta ? TERMINAL.includes(meta.status) : false;
  useEffect(() => {
    if (terminal) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [terminal]);

  const first = events.length ? eventTime(events[0]!) : null;
  const last = events.length ? eventTime(events[events.length - 1]!) : null;
  const duration = first && last ? Math.max(1, (last - first) / 1000) : 1;
  const replay = useReplay(duration, 8, true);
  const { seek } = replay;
  // 已结束的运行打开时停在终点（事件是陆续收到的，时长要等收齐才定）
  useEffect(() => {
    if (terminal) seek(duration);
  }, [terminal, duration, seek]);
  // 回放时只取截止时刻之前的事件；实时运行取全部
  const cutoff = terminal && first ? first + replay.t * 1000 : Number.POSITIVE_INFINITY;
  const shown = useMemo(() => events.filter((e) => eventTime(e) <= cutoff), [events, cutoff]);
  const count = shown.length;
  // 只在纳入的事件条数变化时重算（回放时每帧都会生成新的 shown 数组）
  const state = useMemo(() => liveState(shown), [count, events]); // eslint-disable-line
  const clockNow = terminal ? cutoff : now;

  if (error) return <Notice>读取运行失败：{error}</Notice>;
  if (!meta) return <Notice>正在读取运行……</Notice>;
  if (events.length && !events.some((e) => e.ag)) {
    return (
      <Notice>
        这一轮运行早于结构化事件（2026-12-02 之前），没有看板数据。<br />
        <a className="text-primary underline-offset-4 hover:underline" href={`#/runs/${id}`}>回到运行详情</a>
      </Notice>
    );
  }

  const selected = picked ?? focusOf(state) ?? "21";
  const elapsed = terminal ? replay.t : first ? (now - first) / 1000 : 0;
  const cacheShare = state.counters.tokens ? Math.round((state.counters.cacheRead / state.counters.tokens) * 100) : 0;
  const live = !terminal;
  const inProgress = Object.values(state.sections).filter((s) => s.status !== "idle" && s.status !== "done").length;
  const atEnd = terminal && replay.t >= duration;

  return (
    <BoardShell
      eyebrow={
        <>
          <span className="inline-flex items-center gap-2">
            {live && <span className="size-1.5 animate-pulse rounded-full bg-primary motion-reduce:animate-none" />}
            {live ? "实时运行" : "运行回放"}
          </span>
          <span className="h-px w-6 bg-border" />
          <a href={`#/runs/${id}`} className="hover:text-foreground">{id}</a>
        </>
      }
      title={meta.name}
      subtitle={`${meta.customer} · ${meta.writer === "doubao" ? "豆包 Seed 2.1 Pro" : meta.writer} · 目标 ${meta.length.toLocaleString()} 字${meta.experiment ? ` · 实验 ${meta.experiment}` : ""}`}
      controls={terminal ? <Playback {...replay} duration={duration} /> : undefined}
      counters={[
        { label: "用时", value: clock(elapsed), sub: terminal ? `全程 ${clock(duration)}` : "进行中", live: live || replay.playing },
        { label: "费用（估）", value: `¥${state.counters.cost.toFixed(2)}`, sub: `预算 ¥${meta.cost.budget.toFixed(2)}` },
        { label: "已定稿", value: state.counters.han.toLocaleString(), sub: `目标 ${meta.length.toLocaleString()} 字` },
        { label: "小节通过", value: `${state.counters.passed}/8`, sub: `${inProgress} 节进行中` },
        { label: "模型调用", value: String(state.counters.calls), sub: `${(state.counters.tokens / 1000).toFixed(0)}k token · 缓存 ${cacheShare}%` },
      ]}
      model={liveBoard(state, clockNow, id)}
      selected={selected}
      onSelect={setPicked}
      panelOpen={picked !== null}
      onPanelClose={() => setPicked(null)}
      panel={livePanel(state, selected, clockNow)}
      bottom={
        state.run.status === "error" ? (
          <div className="text-sm">
            <div className="font-mono text-[11px] tracking-[0.14em] text-destructive uppercase">运行暂停</div>
            <p className="mt-2 leading-6 text-foreground/90">{state.run.error}</p>
            <p className="mt-1 text-muted-foreground">修好原因或提高预算后，在运行详情里续跑，会从检查点接着跑。</p>
          </div>
        ) : state.run.status === "finished" && (atEnd || live) ? (
          <Finish id={id} state={state} replay={() => { setPicked(null); replay.restart(); }} />
        ) : (
          <EventFeed rows={state.feed.map((e) => ({ time: fmt(e.at, state.first), label: e.label, message: e.message }))} />
        )
      }
      footer="看板只读结构化事件：每个步骤、每稿检查结论、每次模型调用的上下文和用量都由后端在发生时推送；已结束的运行按同一份事件回放。"
    />
  );
}
