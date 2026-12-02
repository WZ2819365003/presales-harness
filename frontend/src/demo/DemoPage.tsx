import { Pause, Play, RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import { AnimatedGridPattern } from "@/components/ui/animated-grid-pattern";
import { NumberTicker } from "@/components/ui/number-ticker";
import { cn } from "@/lib/utils";
import { FlowView } from "./FlowView";
import { averageScore, clock, stateAt, type DemoData, type ReplayState } from "./replay";
import raw from "./run-c.json";
import { SectionPanel } from "./SectionPanel";
import { useReplay } from "./useReplay";

const data = raw as unknown as DemoData;
const SPEEDS = [1, 4, 8, 16];
const DIMS: [string, string][] = [
  ["facts", "事实"],
  ["decision", "决策"],
  ["delivery", "交付"],
  ["finance", "财务"],
  ["visuals", "图表"],
  ["writing", "文字"],
];

function Counter({ label, value, sub, live }: { label: string; value: string; sub?: string; live?: boolean }) {
  return (
    <div className="min-w-0 border-l border-border pl-4 first:border-l-0 first:pl-0">
      <div className="font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">{label}</div>
      <div className={cn("mt-1 font-mono text-[28px] leading-none tabular-nums", live && "text-primary")}>{value}</div>
      {sub && <div className="mt-1.5 truncate font-mono text-xs text-muted-foreground tabular-nums">{sub}</div>}
    </div>
  );
}

function EventFeed({ state }: { state: ReplayState }) {
  return (
    <ol className="space-y-1.5" aria-live="polite">
      {state.recent.map((e, i) => (
        <li key={`${e.t}-${e.message}`} className={cn("flex gap-4 text-sm transition-opacity", i > 0 && "opacity-60", i > 2 && "opacity-35")}>
          <span className="w-12 shrink-0 font-mono text-xs leading-5 text-muted-foreground tabular-nums">{clock(e.t)}</span>
          <span className="w-12 shrink-0 text-xs leading-5 text-muted-foreground">{e.label}</span>
          <span className="truncate">{e.message}</span>
        </li>
      ))}
    </ol>
  );
}

function Finish({ restart }: { restart: () => void }) {
  const avg = averageScore(data);
  const { kept, total, baseline_kept } = data.facts_check;
  return (
    <div className="grid gap-8 md:grid-cols-[auto_1fr_auto] md:items-end">
      <div>
        <div className="font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">评分 · 3 次平均</div>
        <div className="mt-1 font-serif text-6xl leading-none font-semibold tabular-nums">
          <NumberTicker value={avg.total} decimalPlaces={1} className="text-foreground" />
        </div>
      </div>
      <div className="grid grid-cols-3 gap-x-6 gap-y-3 sm:grid-cols-6">
        {DIMS.map(([key, name]) => {
          const value = avg.dims[key] ?? 0;
          const weight = data.score.weights[key] ?? 1;
          return (
            <div key={key}>
              <div className="flex justify-between text-xs"><span>{name}</span><span className="font-mono tabular-nums text-muted-foreground">{value.toFixed(1)}/{weight}</span></div>
              <div className="mt-1.5 h-1 rounded-full bg-muted"><div className="h-full rounded-full bg-foreground/80" style={{ width: `${(value / weight) * 100}%` }} /></div>
            </div>
          );
        })}
      </div>
      <div className="flex items-end gap-6">
        <div className="text-sm">
          <div className="font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">关键事实保留</div>
          <div className="mt-1 font-mono text-2xl tabular-nums">{kept}/{total}</div>
          <div className="text-xs text-muted-foreground">只给整理摘要时 {baseline_kept}/{total}</div>
        </div>
        <button type="button" onClick={restart} className="inline-flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm transition-colors hover:border-foreground/40">
          <RotateCcw className="size-4" /> 重新回放
        </button>
      </div>
    </div>
  );
}

export function DemoPage() {
  const { t, playing, speed, setSpeed, seek, toggle, restart } = useReplay(data.meta.duration);
  const state = useMemo(() => stateAt(data, t), [t]);
  const [picked, setPicked] = useState<string | null>(null);
  const selected = picked ?? state.focus ?? "21";
  const target = data.meta.target;
  const cacheShare = state.counters.tokens ? Math.round((state.counters.cacheRead / state.counters.tokens) * 100) : 0;

  return (
    <div className="dark min-h-screen bg-background font-sans text-foreground antialiased">
      <header className="relative overflow-hidden border-b border-border">
        <AnimatedGridPattern
          numSquares={24}
          maxOpacity={0.08}
          duration={4}
          className="pointer-events-none absolute inset-0 h-full w-full fill-foreground/10 stroke-foreground/5 [mask-image:radial-gradient(60%_100%_at_80%_0%,white,transparent)] motion-reduce:hidden"
        />
        <div className="relative mx-auto flex max-w-[1600px] flex-wrap items-end justify-between gap-6 px-8 pt-8 pb-6">
          <div className="min-w-0">
            <div className="flex items-center gap-3 font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">
              <span>运行现场</span>
              <span className="h-px w-6 bg-border" />
              <span>{data.meta.id}</span>
            </div>
            <h1 className="mt-2 font-serif text-4xl leading-tight font-semibold">{data.meta.name}</h1>
            <p className="mt-1 text-sm text-muted-foreground">
              {data.meta.customer} · 豆包 Seed 2.1 Pro · 目标 {target.toLocaleString()} 字 · {data.meta.source}
            </p>
          </div>
          <div className="flex items-center gap-3">
            <button type="button" onClick={toggle} aria-label={playing ? "暂停" : "播放"} className="inline-flex size-9 items-center justify-center rounded-md border border-border transition-colors hover:border-foreground/40">
              {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
            </button>
            <div className="flex rounded-md border border-border p-0.5" role="group" aria-label="回放倍速">
              {SPEEDS.map((s) => (
                <button key={s} type="button" onClick={() => setSpeed(s)} aria-pressed={speed === s} className={cn("rounded px-2.5 py-1 font-mono text-xs tabular-nums transition-colors", speed === s ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}>
                  {s}×
                </button>
              ))}
            </div>
            <input type="range" min={0} max={data.meta.duration} step={0.5} value={t} onChange={(e) => seek(Number(e.target.value))} aria-label="回放进度" className="w-44 accent-[var(--primary)]" />
          </div>
        </div>
        <div className="relative mx-auto grid max-w-[1600px] grid-cols-2 gap-y-6 px-8 pb-7 md:grid-cols-5">
          <Counter label="用时" value={clock(t)} sub={`全程 ${clock(data.meta.duration)}`} live={playing} />
          <Counter label="费用（估）" value={`¥${state.counters.cost.toFixed(2)}`} sub={`预算 ¥${data.meta.budget.toFixed(2)}`} />
          <Counter label="已定稿" value={state.counters.han.toLocaleString()} sub={`目标 ${target.toLocaleString()} 字`} />
          <Counter label="小节通过" value={`${state.counters.passed}/8`} sub={`${Object.values(state.sections).filter((s) => s.status !== "idle" && s.status !== "done").length} 节进行中`} />
          <Counter label="模型调用" value={String(state.counters.calls)} sub={`${(state.counters.tokens / 1000).toFixed(0)}k token · 缓存 ${cacheShare}%`} />
        </div>
      </header>

      <main className="mx-auto grid max-w-[1600px] gap-0 2xl:grid-cols-[1fr_380px]">
        <div className="flex min-w-0 flex-col border-border 2xl:border-r">
          <div className="h-[560px] px-4">
            <FlowView data={data} state={state} selected={selected} onSelect={setPicked} />
          </div>
          <div className="min-h-[188px] border-t border-border px-8 py-6">
            {state.finished ? <Finish restart={() => { setPicked(null); restart(); }} /> : <EventFeed state={state} />}
          </div>
        </div>
        <aside className="border-t border-border 2xl:max-h-[calc(560px+188px)] 2xl:overflow-y-auto 2xl:border-t-0">
          <SectionPanel data={data} state={state} sectionKey={selected} />
        </aside>
      </main>

      <footer className="mx-auto max-w-[1600px] px-8 py-6 text-xs leading-5 text-muted-foreground">
        回放的是一次真实运行的完整记录：事件、21 次模型调用的上下文与用量、各节稿次与检查结果都取自运行日志，时间轴按倍速压缩。本轮配图为占位图；评分为交付后另行评的 3 次平均。
      </footer>
    </div>
  );
}
