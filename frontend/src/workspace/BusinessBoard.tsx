import { Check, ChevronRight, Circle, CircleAlert, LoaderCircle, Minus, Repeat2 } from "lucide-react";
import { childrenOf, type FlowNode, type FlowState, type FlowStatus } from "../flowtree/core";
import { cn } from "@/lib/utils";

const statusText: Record<FlowStatus, string> = {
  declared: "待开始", planned: "已规划", running: "进行中", returned: "退改中",
  done: "完成", failed: "失败", skipped: "跳过", reused: "复用",
};

function Status({ value, label }: { value: FlowStatus; label?: unknown }) {
  const Icon = { declared: Circle, planned: Circle, running: LoaderCircle, returned: CircleAlert,
    done: Check, failed: CircleAlert, skipped: Minus, reused: Repeat2 }[value];
  return <span className={cn("inline-flex items-center gap-1 text-xs font-normal text-muted-foreground",
    value === "done" && "text-success", value === "running" && "text-primary",
    (value === "failed" || value === "returned") && "text-warning")}>
    <Icon className="size-3.5" aria-hidden />{typeof label === "string" ? label : statusText[value]}
  </span>;
}

function Branch({ state, node }: { state?: FlowState; node: FlowNode }) {
  const kids = state ? childrenOf(state, node.id) : [];
  const text = node.message?.text;
  const body = <>
    <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
      <span className="min-w-0 break-words text-sm font-medium">{node.label}</span>
      <Status value={node.status} label={node.meta?.statusLabel} />
    </div>
    {text && <p className="mt-1 break-words text-xs leading-5 text-muted-foreground">{text}</p>}
  </>;
  if (!kids.length) return <div className="py-3">{body}</div>;
  return <details className="group/branch py-3">
    <summary className="flex cursor-pointer list-none items-start gap-1 !text-foreground">
      <ChevronRight aria-hidden className="mt-1 size-3 shrink-0 text-muted-foreground group-open/branch:rotate-90" />
      <div className="min-w-0 flex-1">{body}</div>
    </summary>
    <div className="mt-2 divide-y divide-border/40 border-l border-border pl-3">
      {kids.map(k => <Branch key={k.id} state={state} node={k} />)}
    </div>
  </details>;
}

export function IntakeSteps({ nodes }: { nodes: FlowNode[] }) {
  return <div className="divide-y divide-border/60">{nodes.map(n => <Branch key={n.id} node={n} />)}</div>;
}

