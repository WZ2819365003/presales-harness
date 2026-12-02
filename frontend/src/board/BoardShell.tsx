import type { ReactNode } from "react";
import { AnimatedGridPattern } from "@/components/ui/animated-grid-pattern";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { FlowView } from "./FlowView";
import type { BoardModel, PanelModel } from "./model";
import { SectionPanel } from "./SectionPanel";

/** 工作台里输入框浮在看板下沿，图的底部要空出这么高。 */
export const FLOATING_BAR_SPACE = 96;

export type CounterItem = { label: string; value: string; sub?: string; live?: boolean };
export type FeedRow = { time: string; label: string; message: string };

function Counter({ label, value, sub, live }: CounterItem) {
  return (
    <div className="min-w-0 border-l border-border pl-4 first:border-l-0 first:pl-0">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={cn("mt-1 font-mono text-[26px] leading-none tabular-nums", live && "text-primary")}>{value}</div>
      {sub && <div className="mt-1.5 truncate font-mono text-xs text-muted-foreground tabular-nums">{sub}</div>}
    </div>
  );
}

/** 最近的事件，最新的在最上面、越旧越淡。 */
export function EventFeed({ rows, max = 6 }: { rows: FeedRow[]; max?: number }) {
  if (rows.length === 0) return <div className="text-sm text-muted-foreground">等待第一条事件……</div>;
  return (
    <ol className="space-y-1.5" aria-live="polite">
      {rows.slice(0, max).map((e, i) => (
        <li key={`${e.time}-${i}-${e.message}`} className={cn("flex gap-4 text-sm transition-opacity", i > 0 && "opacity-60", i > 2 && "opacity-35")}>
          <span className="w-12 shrink-0 font-mono text-xs leading-5 text-muted-foreground tabular-nums">{e.time}</span>
          <span className="w-12 shrink-0 text-xs leading-5 text-muted-foreground">{e.label}</span>
          <span className="truncate">{e.message}</span>
        </li>
      ))}
    </ol>
  );
}

export type BoardBodyProps = {
  counters: CounterItem[];
  model: BoardModel;
  selected: string | null;
  onSelect: (key: string) => void;
  panel: PanelModel | null;
  /** 小节面板在点了某一节之后从右侧滑出，图占满整宽。 */
  panelOpen: boolean;
  onPanelClose: () => void;
  bottom: ReactNode;
  /** 嵌在工作台里时更紧凑：计数收成一行细条，图撑满剩下的高度。 */
  compact?: boolean;
  /** 紧凑模式下放在计数条右侧的控件（回放）。 */
  toolbar?: ReactNode;
};

/** 紧凑的计数条：一行，标签小字、数值等宽，不占位置。 */
function StatsLine({ counters, toolbar }: { counters: CounterItem[]; toolbar?: ReactNode }) {
  return (
    <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-6 gap-y-2 px-6 py-2">
      <dl className="flex flex-wrap items-baseline gap-x-6 gap-y-1">
        {counters.map((c) => (
          <div key={c.label} className="flex items-baseline gap-2" title={c.sub}>
            <dt className="text-xs text-muted-foreground">{c.label}</dt>
            <dd className={cn("font-mono text-sm tabular-nums", c.live && "text-primary")}>{c.value}</dd>
          </div>
        ))}
      </dl>
      {toolbar && <div className="flex items-center gap-2">{toolbar}</div>}
    </div>
  );
}

/** 看板本体：计数、五列流程图、底部（事件流或结束卡片）、滑出的小节面板。可以嵌进任何页面。 */
export function BoardBody({ counters, model, selected, onSelect, panel, panelOpen, onPanelClose, bottom, compact, toolbar }: BoardBodyProps) {
  const sheet = (
    <Sheet open={panelOpen} onOpenChange={(open) => !open && onPanelClose()}>
      <SheetContent side="right" className="dark w-[400px] overflow-y-auto border-border bg-background p-0 text-foreground sm:max-w-[400px]">
        <SheetTitle className="sr-only">小节详情</SheetTitle>
        <SectionPanel panel={panel} />
      </SheetContent>
    </Sheet>
  );
  if (compact) {
    return (
      <div className="flex h-full flex-col">
        <StatsLine counters={counters} toolbar={toolbar} />
        <div className="border-t border-border px-6 py-2 text-[13px]">{bottom}</div>
        <div className="min-h-0 flex-1 px-4 pt-2">
          <FlowView model={model} selected={panelOpen ? selected : null} onSelect={onSelect} bottomInset={FLOATING_BAR_SPACE} />
        </div>
        {sheet}
      </div>
    );
  }
  return (
    <>
      <div className="grid grid-cols-2 gap-y-5 px-8 pb-7 md:grid-cols-5">
        {counters.map((c) => (
          <Counter key={c.label} {...c} />
        ))}
      </div>
      <div className="h-[540px] border-t border-border px-6 pt-6">
        <FlowView model={model} selected={panelOpen ? selected : null} onSelect={onSelect} />
      </div>
      <div className="min-h-[160px] border-t border-border px-8 py-6">{bottom}</div>

      {sheet}
    </>
  );
}

/** 整页看板（#/board、#/demo）：页头 + 看板本体。 */
export function BoardShell({
  eyebrow,
  title,
  subtitle,
  controls,
  footer,
  ...body
}: BoardBodyProps & {
  eyebrow: ReactNode;
  title: string;
  subtitle: ReactNode;
  controls?: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="dark min-h-screen bg-background font-sans text-foreground antialiased">
      <header className="relative overflow-hidden">
        <AnimatedGridPattern
          numSquares={24}
          maxOpacity={0.08}
          duration={4}
          className="pointer-events-none absolute inset-0 h-full w-full fill-foreground/10 stroke-foreground/5 [mask-image:radial-gradient(60%_100%_at_80%_0%,white,transparent)] motion-reduce:hidden"
        />
        <div className="relative mx-auto flex max-w-[1600px] flex-wrap items-end justify-between gap-6 px-8 pt-8 pb-6">
          <div className="min-w-0">
            <div className="flex items-center gap-3 font-mono text-xs text-muted-foreground">{eyebrow}</div>
            <h1 className="mt-2 font-serif text-4xl leading-tight font-semibold">{title}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
          </div>
          {controls && <div className="flex items-center gap-3">{controls}</div>}
        </div>
      </header>
      <main className="mx-auto max-w-[1600px]">
        <BoardBody {...body} />
      </main>
      {footer && <footer className="mx-auto max-w-[1600px] border-t border-border px-8 py-6 text-xs leading-5 text-muted-foreground">{footer}</footer>}
    </div>
  );
}
