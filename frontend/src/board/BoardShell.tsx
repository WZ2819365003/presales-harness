import type { ReactNode } from "react";
import { AnimatedGridPattern } from "@/components/ui/animated-grid-pattern";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { FlowView } from "./FlowView";
import type { BoardModel, PanelModel } from "./model";
import { SectionPanel } from "./SectionPanel";

export type CounterItem = { label: string; value: string; sub?: string; live?: boolean };
export type FeedRow = { time: string; label: string; message: string };

function Counter({ label, value, sub, live }: CounterItem) {
  return (
    <div className="min-w-0 border-l border-border pl-4 first:border-l-0 first:pl-0">
      <div className="font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">{label}</div>
      <div className={cn("mt-1 font-mono text-[28px] leading-none tabular-nums", live && "text-primary")}>{value}</div>
      {sub && <div className="mt-1.5 truncate font-mono text-xs text-muted-foreground tabular-nums">{sub}</div>}
    </div>
  );
}

/** 最近的事件，最新的在最上面、越旧越淡。 */
export function EventFeed({ rows }: { rows: FeedRow[] }) {
  if (rows.length === 0) return <div className="text-sm text-muted-foreground">等待第一条事件……</div>;
  return (
    <ol className="space-y-1.5" aria-live="polite">
      {rows.slice(0, 6).map((e, i) => (
        <li key={`${e.time}-${i}-${e.message}`} className={cn("flex gap-4 text-sm transition-opacity", i > 0 && "opacity-60", i > 2 && "opacity-35")}>
          <span className="w-12 shrink-0 font-mono text-xs leading-5 text-muted-foreground tabular-nums">{e.time}</span>
          <span className="w-12 shrink-0 text-xs leading-5 text-muted-foreground">{e.label}</span>
          <span className="truncate">{e.message}</span>
        </li>
      ))}
    </ol>
  );
}

/** 运行看板的整页骨架：页头（标题、控件、计数）、流程图、底部（事件流或结束卡片）、小节面板。 */
export function BoardShell({
  eyebrow,
  title,
  subtitle,
  controls,
  counters,
  model,
  selected,
  onSelect,
  panel,
  panelOpen,
  onPanelClose,
  bottom,
  footer,
}: {
  eyebrow: ReactNode;
  title: string;
  subtitle: ReactNode;
  controls?: ReactNode;
  counters: CounterItem[];
  model: BoardModel;
  selected: string | null;
  onSelect: (key: string) => void;
  panel: PanelModel | null;
  /** 小节面板在点了某一节之后从右侧滑出，图占满整宽。 */
  panelOpen: boolean;
  onPanelClose: () => void;
  bottom: ReactNode;
  footer?: ReactNode;
}) {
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
            <div className="flex items-center gap-3 font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">{eyebrow}</div>
            <h1 className="mt-2 font-serif text-4xl leading-tight font-semibold">{title}</h1>
            <p className="mt-1 text-sm text-muted-foreground">{subtitle}</p>
          </div>
          {controls && <div className="flex items-center gap-3">{controls}</div>}
        </div>
        <div className="relative mx-auto grid max-w-[1600px] grid-cols-2 gap-y-6 px-8 pb-7 md:grid-cols-5">
          {counters.map((c) => (
            <Counter key={c.label} {...c} />
          ))}
        </div>
      </header>

      <main className="mx-auto max-w-[1600px]">
        <div className="h-[540px] px-6 pt-6">
          <FlowView model={model} selected={panelOpen ? selected : null} onSelect={onSelect} />
        </div>
        <div className="min-h-[160px] border-t border-border px-8 py-6">{bottom}</div>
      </main>

      <Sheet open={panelOpen} onOpenChange={(open) => !open && onPanelClose()}>
        <SheetContent side="right" className="dark w-[400px] overflow-y-auto border-border bg-background p-0 text-foreground sm:max-w-[400px]">
          <SheetTitle className="sr-only">小节详情</SheetTitle>
          <SectionPanel panel={panel} />
        </SheetContent>
      </Sheet>

      {footer && <footer className="mx-auto max-w-[1600px] px-8 py-6 text-xs leading-5 text-muted-foreground">{footer}</footer>}
    </div>
  );
}
