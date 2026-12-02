import type { ReactNode } from "react";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/hover-card";
import { cn } from "@/lib/utils";
import type { SummaryRow } from "./model";

const TONE = { live: "text-primary", ok: "text-success", warn: "text-warning" } as const;

/**
 * 悬停（或键盘聚焦）时显示的执行摘要：状态、耗时、稿次、调用和费用。不放上下文。
 * 内容渲染在 body 下，离开了看板的深色容器，所以自己带 dark。
 */
export function Summary({ title, rows, children }: { title: string; rows: SummaryRow[]; children: ReactNode }) {
  return (
    <HoverCard openDelay={120} closeDelay={60}>
      <HoverCardTrigger asChild>{children}</HoverCardTrigger>
      <HoverCardContent side="bottom" align="start" className="dark w-72 border-0 bg-popover p-0 text-popover-foreground shadow-[0_12px_40px_-12px_rgb(0_0_0/0.7)] ring-1 ring-border">
        <div className="border-b border-border px-3.5 py-2.5 text-sm font-medium">{title}</div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 px-3.5 py-3 text-[13px] leading-5">
          {rows.map((row, i) => (
            <div key={`${row.label}-${i}`} className="contents">
              <dt className="whitespace-nowrap text-muted-foreground">{row.label}</dt>
              <dd className={cn("min-w-0 text-right tabular-nums", row.tone && TONE[row.tone])}>{row.value}</dd>
            </div>
          ))}
        </dl>
      </HoverCardContent>
    </HoverCard>
  );
}
