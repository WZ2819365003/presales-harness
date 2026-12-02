import { Pause, Play, RotateCcw, SkipForward } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { cn } from "@/lib/utils";
import { emptyReplica, receive, type Envelope, type Outcome, type Replica } from "./core";
import { FlowTreeView } from "./FlowTreeView";
import power from "./fixtures/power-price.json";
import presales from "./fixtures/presales-replay.json";
import { useFlowTree, type FlowLink } from "./useFlowTree";

const SAMPLES: Record<string, { name: string; events: Envelope[] }> = {
  presales: presales as { name: string; events: Envelope[] },
  power: power as { name: string; events: Envelope[] },
};

const LINK_TEXT: Record<FlowLink, string> = {
  connecting: "连接中",
  live: "实时",
  complete: "已完成",
  missing: "没有这棵树",
  retrying: "断线重连中",
};

function Shell({ title, aside, children }: { title: string; aside: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="dark flex h-screen flex-col bg-background font-sans text-foreground antialiased">
      <header className="flex h-14 shrink-0 items-center gap-4 border-b border-border px-6">
        <h1 className="truncate text-[15px] font-semibold">{title}</h1>
        <div className="ml-auto flex items-center gap-3 text-xs text-muted-foreground">{aside}</div>
      </header>
      <main className="min-h-0 flex-1 p-4">{children}</main>
    </div>
  );
}

function Count({ label, value }: { label: string; value: number }) {
  return (
    <span className="tabular-nums">
      {label} <span className="text-foreground">{value}</span>
    </span>
  );
}

/** 实时：订阅后端容器树（售前运行或模拟工作流都一样）。 */
export function FlowLivePage({ id }: { id: string }) {
  const { replica, link, counters } = useFlowTree(id);
  return (
    <Shell
      title={id}
      aside={
        <>
          <Count label="序号" value={replica.seq} />
          <Count label="丢弃重复" value={counters.duplicate} />
          <Count label="重取快照" value={counters.resync} />
          <Count label="重连" value={counters.reconnect} />
          <span className={cn("rounded-full px-2 py-0.5", link === "live" ? "bg-primary/15 text-primary" : "bg-white/[0.06]")}>
            {LINK_TEXT[link]}
          </span>
        </>
      }
    >
      {replica.state ? <FlowTreeView state={replica.state} /> : <p className="p-6 text-sm text-muted-foreground">{LINK_TEXT[link]}</p>}
    </Shell>
  );
}

/**
 * 样例回放：把录好的事件一条条喂给同一个接收端和同一个视图。
 * 可以故意重复投递、丢一条、模拟断线重连，看树是否始终一致。
 */
export function FlowSamplePage({ sample }: { sample: string }) {
  const data = SAMPLES[sample] ?? SAMPLES.presales!;
  const events = data.events;
  const [cursor, setCursor] = useState(0);
  const [replica, setReplica] = useState<Replica>(emptyReplica);
  const [playing, setPlaying] = useState(true);
  const [log, setLog] = useState<string[]>([]);
  const [dropNext, setDropNext] = useState(false);

  const truth = useMemo(() => {
    let r = emptyReplica;
    for (const e of events.slice(0, cursor)) [r] = receive(r, e);
    return r;
  }, [events, cursor]);

  const deliver = (e: Envelope, note = "") => {
    let outcome: Outcome = "applied";
    setReplica((r) => {
      const [next, o] = receive(r, e);
      outcome = o;
      return next;
    });
    setLog((l) => [`#${e.seq} ${outcome}${note}`, ...l].slice(0, 8));
  };

  const step = () => {
    if (cursor >= events.length) return setPlaying(false);
    const e = events[cursor]!;
    setCursor(cursor + 1);
    if (dropNext) {
      setDropNext(false);
      setLog((l) => [`#${e.seq} 丢失（模拟）`, ...l].slice(0, 8));
      return;
    }
    deliver(e);
  };

  useEffect(() => {
    if (!playing) return;
    const timer = window.setTimeout(step, 450);
    return () => window.clearTimeout(timer);
  });

  const resync = () => {
    // 模拟断线重连：服务端先给当前快照
    if (!truth.state) return;
    deliver({ seq: truth.seq, event: { type: "STATE_SNAPSHOT", snapshot: truth.state } }, "（重连快照）");
  };
  const behind = replica.seq !== truth.seq;
  const button = "flex h-8 items-center gap-1.5 rounded-md px-2.5 text-foreground/90 hover:bg-white/[0.06] disabled:opacity-40";

  return (
    <Shell
      title={data.name}
      aside={
        <>
          <span className="tabular-nums">
            {cursor} / {events.length}
          </span>
          <button type="button" className={button} onClick={() => setPlaying(!playing)}>
            {playing ? <Pause className="size-3.5" /> : <Play className="size-3.5" />} {playing ? "暂停" : "播放"}
          </button>
          <button type="button" className={button} onClick={step} disabled={playing}>
            <SkipForward className="size-3.5" /> 下一条
          </button>
          <button type="button" className={button} onClick={() => cursor > 0 && deliver(events[cursor - 1]!, "（重复投递）")}>
            重复上一条
          </button>
          <button type="button" className={cn(button, dropNext && "text-warning")} onClick={() => setDropNext(true)}>
            丢下一条
          </button>
          <button type="button" className={cn(button, behind && "text-primary")} onClick={resync}>
            断线重连
          </button>
          <button type="button" className={button} onClick={() => { setCursor(0); setReplica(emptyReplica); setLog([]); setPlaying(true); }}>
            <RotateCcw className="size-3.5" /> 重来
          </button>
        </>
      }
    >
      <div className="relative size-full">
        {replica.state && <FlowTreeView state={replica.state} />}
        <ol className="absolute bottom-2 left-2 space-y-0.5 rounded-md bg-background/80 px-3 py-2 font-mono text-[11px] text-muted-foreground" aria-label="接收记录">
          {behind && <li className="text-warning">落后：本地 #{replica.seq}，应为 #{truth.seq}（点“断线重连”取快照）</li>}
          {log.map((line, i) => (
            <li key={i}>{line}</li>
          ))}
        </ol>
      </div>
    </Shell>
  );
}
