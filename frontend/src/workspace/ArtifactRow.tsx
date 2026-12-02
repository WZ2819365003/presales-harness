import { ChevronDown, ChevronUp, Download, Eye, FileText } from "lucide-react";
import { useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import type { LiveState } from "../run/live";

/** 进度：按五列加权（用户输入 10%、规划 10%、写作 60%、闸 15%、成品 5%），并给出当前在做什么。 */
export function progressOf(state: LiveState | null, intakeStatus?: string): { ratio: number; label: string } {
  if (!state) {
    if (intakeStatus === "drafting") return { ratio: 0.04, label: "整理资料中" };
    if (intakeStatus === "drafted") return { ratio: 0.08, label: "等你确认后开写" };
    return { ratio: 0, label: "未开始" };
  }
  if (state.run.status === "finished") return { ratio: 1, label: "已交付，可以下载 Word" };
  const plan = state.stages.plan.status === "done" ? 1 : 0;
  const writing = state.counters.passed / 8;
  const gate = state.gates.length / 4;
  const ratio = 0.1 + 0.1 * plan + 0.6 * writing + 0.15 * gate;
  const label =
    state.run.status === "error" ? "已暂停" :
    gate > 0 ? `闸：${state.gates.length}/4 章` :
    plan ? `写作：${state.counters.passed}/8 节` :
    state.stages.plan.status !== "idle" ? "统稿规划中" : "合并上下文";
  return { ratio: Math.min(ratio, 0.99), label };
}

function Chip({ name, state, onClick, note }: { name: string; state: "ready" | "pending" | "off"; onClick?: () => void; note?: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={state !== "ready"}
      title={note}
      className={cn(
        "inline-flex min-w-0 items-center gap-1.5 rounded-md border px-2 py-1 font-mono text-xs transition-colors",
        state === "ready" && "border-border text-foreground hover:border-foreground/40",
        state === "pending" && "border-border text-muted-foreground",
        state === "off" && "border-dashed border-border text-muted-foreground/60",
      )}
    >
      <FileText className="size-3.5 shrink-0" />
      <span className="max-w-[260px] truncate">{name}</span>
    </button>
  );
}

/**
 * 任务页底部（原型的下半截）：
 * 一行细条——“补充要求”开关（点开才出输入框）和产出文件；
 * 最底下一行——进度条，满了右端的“下载 Word”才亮。
 */
export function TaskFooter({
  state,
  intakeStatus,
  downloadHref,
  onOpen,
  composer,
}: {
  state: LiveState | null;
  intakeStatus?: string;
  downloadHref: string | null;
  onOpen: (tab: "context" | "result") => void;
  composer: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const { ratio, label } = progressOf(state, intakeStatus);
  const delivered = state?.run.status === "finished";
  const ready = delivered && downloadHref !== null;
  return (
    <footer className="border-t border-border bg-background">
      <div className="flex flex-wrap items-center gap-2.5 px-8 py-2">
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          className="mr-2 inline-flex items-center gap-1 text-sm text-muted-foreground transition-colors hover:text-foreground"
        >
          {open ? <ChevronDown className="size-4" /> : <ChevronUp className="size-4" />} 补充要求
        </button>
        <Chip name="用户提供资料.md" state={state || intakeStatus === "drafted" ? "ready" : "pending"} onClick={() => onOpen("context")} />
        <Chip name="网上检索补充信息.md" state="off" note="网上检索还没上线（改版第 4 步）" />
        <Chip name={state?.run.filename ?? "结果.docx"} state={delivered ? "ready" : "pending"} onClick={() => onOpen("result")} note="打开成品" />
        {delivered && (
          <button type="button" onClick={() => onOpen("result")} className="inline-flex items-center gap-1 text-sm text-muted-foreground transition-colors hover:text-foreground">
            <Eye className="size-4" /> 预览
          </button>
        )}
      </div>
      {open && <div className="px-8 pb-3">{composer}</div>}
      <div className="flex items-center gap-4 border-t border-border px-8 py-3">
        <div
          className="h-2 flex-1 overflow-hidden rounded-full bg-muted"
          role="progressbar"
          aria-valuenow={Math.round(ratio * 100)}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-label="任务进度"
        >
          <div
            className={cn("h-full rounded-full transition-[width] duration-700", delivered ? "bg-success" : state?.run.status === "error" ? "bg-destructive" : "bg-primary")}
            style={{ width: `${ratio * 100}%` }}
          />
        </div>
        <span className="shrink-0 text-sm whitespace-nowrap text-muted-foreground tabular-nums">
          <span className="font-mono text-foreground">{Math.round(ratio * 100)}%</span> {label}
        </span>
        {ready ? (
          <a href={downloadHref} className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
            <Download className="size-4" /> 下载 Word
          </a>
        ) : (
          <span className="inline-flex shrink-0 cursor-not-allowed items-center gap-1.5 rounded-md border border-border px-3.5 py-1.5 text-sm text-muted-foreground opacity-50" title="进度满了就可以下载">
            <Download className="size-4" /> 下载 Word
          </span>
        )}
      </div>
    </footer>
  );
}
