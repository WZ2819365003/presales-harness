import { RotateCcw } from "lucide-react";
import { useMemo, useState } from "react";
import { BoardShell, EventFeed } from "@/board/BoardShell";
import { Playback } from "@/board/Playback";
import { NumberTicker } from "@/components/ui/number-ticker";
import { demoBoard, demoPanel } from "./adapt";
import { averageScore, clock, stateAt, type DemoData } from "./replay";
import raw from "./run-c.json";
import { useReplay } from "./useReplay";

const data = raw as unknown as DemoData;
const DIMS: [string, string][] = [
  ["facts", "事实"],
  ["decision", "决策"],
  ["delivery", "交付"],
  ["finance", "财务"],
  ["visuals", "图表"],
  ["writing", "文字"],
];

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
  const replay = useReplay(data.meta.duration);
  const { t, playing, restart } = replay;
  const state = useMemo(() => stateAt(data, t), [t]);
  const [picked, setPicked] = useState<string | null>(null);
  const selected = picked ?? state.focus ?? "21";
  const target = data.meta.target;
  const cacheShare = state.counters.tokens ? Math.round((state.counters.cacheRead / state.counters.tokens) * 100) : 0;

  return (
    <BoardShell
      eyebrow={<><span>运行现场</span><span className="h-px w-6 bg-border" /><span>{data.meta.id}</span></>}
      title={data.meta.name}
      subtitle={`${data.meta.customer} · 豆包 Seed 2.1 Pro · 目标 ${target.toLocaleString()} 字 · ${data.meta.source}`}
      controls={<Playback {...replay} duration={data.meta.duration} />}
      counters={[
        { label: "用时", value: clock(t), sub: `全程 ${clock(data.meta.duration)}`, live: playing },
        { label: "费用（估）", value: `¥${state.counters.cost.toFixed(2)}`, sub: `预算 ¥${data.meta.budget.toFixed(2)}` },
        { label: "已定稿", value: state.counters.han.toLocaleString(), sub: `目标 ${target.toLocaleString()} 字` },
        { label: "小节通过", value: `${state.counters.passed}/8`, sub: `${Object.values(state.sections).filter((s) => s.status !== "idle" && s.status !== "done").length} 节进行中` },
        { label: "模型调用", value: String(state.counters.calls), sub: `${(state.counters.tokens / 1000).toFixed(0)}k token · 缓存 ${cacheShare}%` },
      ]}
      model={demoBoard(data, state)}
      selected={selected}
      onSelect={setPicked}
      panelOpen={picked !== null}
      onPanelClose={() => setPicked(null)}
      panel={demoPanel(data, state, selected)}
      bottom={
        state.finished ? (
          <Finish restart={() => { setPicked(null); restart(); }} />
        ) : (
          <EventFeed rows={state.recent.map((e) => ({ time: clock(e.t), label: e.label, message: e.message }))} />
        )
      }
      footer="回放的是一次真实运行的完整记录：事件、21 次模型调用的上下文与用量、各节稿次与检查结果都取自运行日志，时间轴按倍速压缩。本轮配图为占位图；评分为交付后另行评的 3 次平均。"
    />
  );
}
