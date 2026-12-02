import { Download, RotateCcw } from "lucide-react";
import { useState } from "react";
import { BoardBody, EventFeed, type BoardBodyProps } from "@/board/BoardShell";
import { Playback } from "@/board/Playback";
import { clock } from "../demo/replay";
import { focusOf, liveBoard, livePanel } from "./adapt";
import type { LiveState } from "./live";
import { useRunBoard } from "./useRunBoard";

function Finish({ id, state, replay, download }: { id: string; state: LiveState; replay: () => void; download: boolean }) {
  const seconds = state.first && state.last ? (state.last - state.first) / 1000 : 0;
  return (
    <div className="flex flex-wrap items-end justify-between gap-6">
      <div>
        <div className="text-xs text-success">已交付</div>
        <div className="mt-1 font-serif text-2xl font-semibold">{state.run.filename ?? "Word"}</div>
        <div className="mt-1 font-mono text-xs text-muted-foreground tabular-nums">
          用时 {clock(seconds)}，{state.counters.calls} 次模型调用，{state.counters.figures} 张图，¥{state.counters.cost.toFixed(2)}
        </div>
      </div>
      <div className="flex gap-3">
        <button type="button" onClick={replay} className="inline-flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm transition-colors hover:border-foreground/40">
          <RotateCcw className="size-4" /> 从头回放
        </button>
        {download && (
          <a href={`/api/runs/${id}/download`} className="inline-flex items-center gap-2 rounded-md bg-primary px-3 py-2 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
            <Download className="size-4" /> 下载 Word
          </a>
        )}
      </div>
    </div>
  );
}

/** 工作台里看板底部只留一行：进行中显示最新一条事件，结束显示交付结果，暂停显示原因。 */
function StatusLine({ state, fmt }: { state: LiveState; fmt: (at: number) => string }) {
  const seconds = state.first && state.last ? (state.last - state.first) / 1000 : 0;
  if (state.run.status === "error") {
    return <p className="truncate text-destructive">运行暂停：{state.run.error}</p>;
  }
  if (state.run.status === "finished") {
    return (
      <p className="truncate text-muted-foreground">
        <span className="text-success">已交付</span>
        <span className="mx-2 text-border">/</span>
        <span className="text-foreground">{state.run.filename}</span>
        <span className="mx-2 text-border">/</span>
        用时 {clock(seconds)}，{state.counters.calls} 次模型调用，{state.counters.figures} 张图
      </p>
    );
  }
  const latest = state.feed[0];
  return latest ? (
    <p className="truncate text-muted-foreground">
      <span className="font-mono tabular-nums">{fmt(latest.at)}</span>
      <span className="mx-2">{latest.label}</span>
      <span className="text-foreground">{latest.message}</span>
    </p>
  ) : (
    <p className="text-muted-foreground">等待第一条事件……</p>
  );
}

/** 由运行数据算出看板本体要的全部内容（独立看板页和工作台共用）。 */
export function useBoardProps(id: string, board: ReturnType<typeof useRunBoard>, compact = false): BoardBodyProps | null {
  const [picked, setPicked] = useState<string | null>(null);
  const { meta, state, terminal, replay, duration, clockNow, elapsed } = board;
  if (!meta) return null;
  const selected = picked ?? focusOf(state) ?? "21";
  const cacheShare = state.counters.tokens ? Math.round((state.counters.cacheRead / state.counters.tokens) * 100) : 0;
  const inProgress = Object.values(state.sections).filter((s) => s.status !== "idle" && s.status !== "done").length;
  const atEnd = terminal && replay.t >= duration;
  const fmt = (at: number) => clock(state.first ? (at - state.first) / 1000 : 0);
  return {
    compact,
    counters: [
      { label: "用时", value: clock(elapsed), sub: terminal ? `全程 ${clock(duration)}` : "进行中", live: !terminal || replay.playing },
      { label: "费用（估）", value: `¥${state.counters.cost.toFixed(2)}`, sub: `预算 ¥${meta.cost.budget.toFixed(2)}` },
      { label: "已定稿", value: state.counters.han.toLocaleString(), sub: `目标 ${meta.length.toLocaleString()} 字` },
      { label: "小节通过", value: `${state.counters.passed}/8`, sub: `${inProgress} 节进行中` },
      { label: "模型调用", value: String(state.counters.calls), sub: `${(state.counters.tokens / 1000).toFixed(0)}k token，缓存 ${cacheShare}%` },
    ],
    model: liveBoard(state, clockNow, id),
    selected,
    onSelect: setPicked,
    panel: livePanel(state, selected, clockNow),
    panelOpen: picked !== null,
    onPanelClose: () => setPicked(null),
    bottom: compact ? (
      <StatusLine state={state} fmt={fmt} />
    ) :
      state.run.status === "error" ? (
        <div className="text-sm">
          <div className="text-xs text-destructive">运行暂停</div>
          <p className="mt-2 leading-6 text-foreground/90">{state.run.error}</p>
          <p className="mt-1 text-muted-foreground">修好原因或提高预算后续跑，会从检查点接着跑。</p>
        </div>
      ) : state.run.status === "finished" && (atEnd || !terminal) ? (
        // 工作台里下载按钮在最底下的进度条右端，这里不重复
        <Finish id={id} state={state} download={!compact} replay={() => { setPicked(null); replay.restart(); }} />
      ) : (
        <EventFeed max={compact ? 3 : 6} rows={state.feed.map((e) => ({ time: fmt(e.at), label: e.label, message: e.message }))} />
      ),
  };
}

/** 工作台“运行看板”标签里的看板：自带回放控件。数据由任务页传进来，标签和底部进度条共用一份。 */
export function RunBoardView({ id, board }: { id: string; board: ReturnType<typeof useRunBoard> }) {
  const props = useBoardProps(id, board, true);
  if (board.error) return <p className="p-8 text-sm text-destructive">读取运行失败：{board.error}</p>;
  if (!props) return <p className="p-8 text-sm text-muted-foreground">正在读取运行……</p>;
  if (!board.structured) {
    return <p className="p-8 text-sm text-muted-foreground">这一轮运行早于结构化事件（2026-12-02 之前），没有看板数据。</p>;
  }
  return <BoardBody {...props} toolbar={board.terminal ? <Playback {...board.replay} duration={board.duration} /> : undefined} />;
}
