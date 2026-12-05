import type { ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card";
import type { FlowNode } from "../flowtree/core";

/** 悬停卡默认显示的执行摘要；探针的容器配置（canvas.card.hover）可以改顺序或删减。 */
export const DEFAULT_HOVER = ["status", "elapsed", "drafts", "check", "cost"];

const statusText: Record<FlowNode["status"], string> = {
  declared: "未开始",
  planned: "未开始",
  running: "执行中",
  returned: "退改中",
  done: "已完成",
  failed: "失败",
  skipped: "已跳过",
  reused: "已复用",
};

function duration(seconds: number): string {
  if (seconds < 60) return `${seconds} 秒`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return s ? `${m} 分 ${s} 秒` : `${m} 分`;
}

/** 一项摘要；没有数据的项不显示。 */
function row(field: string, node: FlowNode): [string, string] | null {
  const meta = node.meta ?? {};
  switch (field) {
    case "status":
      return [
        "状态",
        typeof meta.statusLabel === "string"
          ? meta.statusLabel
          : statusText[node.status],
      ];
    case "elapsed":
      return typeof meta.elapsed_s === "number" && meta.finished
        ? ["用时", duration(meta.elapsed_s)]
        : null;
    case "drafts": {
      const draft =
        typeof meta.draft === "number"
          ? meta.draft
          : node.id.startsWith("sec:")
            ? node.attempt
            : 0;
      if (draft) return ["稿次", `第 ${draft} 稿`];
      return node.attempt > 1 ? ["尝试", `第 ${node.attempt} 次`] : null;
    }
    case "check":
      return typeof meta.check === "string" && meta.check
        ? ["检查", meta.check]
        : null;
    case "cost":
      return typeof meta.cost_yuan === "number" && meta.cost_yuan > 0
        ? ["花费", `¥${meta.cost_yuan.toFixed(2)}`]
        : null;
    default:
      return null;
  }
}

/** 卡片悬停：只放执行摘要（状态、用时、稿次、检查结论、花费），不放上下文。 */
export function SummaryHover({
  node,
  fields = DEFAULT_HOVER,
  onDetail,
  children,
}: {
  node: FlowNode;
  fields?: string[];
  onDetail: () => void;
  children: ReactNode;
}) {
  const rows = fields
    .map((f) => row(f, node))
    .filter((r): r is [string, string] => r !== null);
  return (
    <HoverCard openDelay={160} closeDelay={200}>
      <HoverCardTrigger asChild>{children}</HoverCardTrigger>
      <HoverCardContent
        side="top"
        collisionPadding={12}
        className="dark space-y-2 border border-border p-4 text-sm"
      >
        <strong>{node.label}</strong>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <button
          className="inline-flex items-center gap-1 text-primary"
          onClick={onDetail}
        >
          查看详情 <ChevronRight size={14} />
        </button>
      </HoverCardContent>
    </HoverCard>
  );
}

/** 探针容器配置里的悬停字段（canvas.card.hover），没有就用默认。 */
export function hoverFields(canvas: unknown): string[] {
  const card = (canvas as { card?: { hover?: unknown } } | null)?.card;
  return Array.isArray(card?.hover) ? card.hover.map(String) : DEFAULT_HOVER;
}
