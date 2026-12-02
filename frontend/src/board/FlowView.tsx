import {
  Handle,
  Position,
  ReactFlow,
  useNodesState,
  type Node,
  type NodeProps,
  type BuiltInEdge,
  type ReactFlowInstance,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Check, CornerDownLeft, Download, FileText, PenLine, RotateCw } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { BorderBeam } from "@/components/ui/border-beam";
import { cn } from "@/lib/utils";
import type { BoardModel, BoardSection, Card, Status, Wave } from "./model";
import { Summary } from "./Summary";

// 版式（流程图坐标）：五列等高对齐，卡片顶边都落在同一条线上。
const TOP = 56;
const COL = {
  input: { x: 0, w: 216 },
  plan: { x: 280, w: 216 },
  wave1: { x: 560, w: 272 },
  wave2: { x: 872, w: 272 },
  gate: { x: 1208, w: 168 },
  product: { x: 1440, w: 216 },
};
const INPUT_GAP = 36;
const CARD_H = 124;
const WAVE_H = 46 + 4 * 62 + 10; // 标题 + 4 行小节 + 上下留白
const LIVE: Status[] = ["active", "returned", "expanding"];

function frame(status: Status, disabled = false) {
  return cn(
    "relative overflow-hidden rounded-lg border bg-card text-card-foreground transition-[opacity,border-color,box-shadow] duration-200",
    disabled && "border-dashed border-border/80 bg-transparent opacity-60",
    !disabled && status === "idle" && "border-border opacity-50",
    status === "active" && "border-primary/60 shadow-[0_0_28px_-8px_var(--primary)]",
    (status === "returned" || status === "expanding") && "border-warning/60 shadow-[0_0_28px_-10px_var(--warning)]",
    (status === "done" || status === "waiting") && "border-border",
  );
}

function StatusMark({ status, disabled }: { status: Status; disabled?: boolean }) {
  if (disabled) return <span className="text-[11px] text-muted-foreground">未启用</span>;
  if (status === "done") return <Check className="size-3.5 text-success" aria-label="已完成" />;
  if (status === "returned") return <CornerDownLeft className="size-3.5 text-warning" aria-label="退回" />;
  if (status === "expanding") return <PenLine className="size-3.5 text-warning" aria-label="扩写" />;
  if (status === "active")
    return (
      <span className="relative flex size-2" aria-label="进行中">
        <span className="absolute inline-flex size-full animate-ping rounded-full bg-primary opacity-60 motion-reduce:hidden" />
        <span className="relative inline-flex size-2 rounded-full bg-primary" />
      </span>
    );
  if (status === "waiting") return <span className="size-2 rounded-full border border-muted-foreground" aria-label="等待中" />;
  return <span className="size-2 rounded-full bg-muted-foreground/40" aria-label="等待" />;
}

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";
function Handles() {
  return (
    <>
      <Handle id="l" type="target" position={Position.Left} className={HANDLE} />
      <Handle id="r" type="source" position={Position.Right} className={HANDLE} />
      <Handle id="t" type="target" position={Position.Top} className={HANDLE} />
      <Handle id="tb" type="source" position={Position.Top} className={HANDLE} />
      <Handle id="b" type="source" position={Position.Bottom} className={HANDLE} />
      <Handle id="bt" type="target" position={Position.Bottom} className={HANDLE} />
    </>
  );
}

function Beam({ status }: { status: Status }) {
  return status === "active" ? <BorderBeam size={64} duration={4} colorFrom="var(--primary)" colorTo="transparent" /> : null;
}

/** 列标题：序号是真实的先后顺序。 */
function HeaderNode({ data }: NodeProps<Node<{ index: number; title: string; w: number }>>) {
  return (
    <div className="flex items-baseline gap-2 border-b border-border pb-2" style={{ width: data.w }}>
      <span className="font-mono text-xs text-muted-foreground tabular-nums">{data.index}</span>
      <span className="text-[15px] font-medium">{data.title}</span>
    </div>
  );
}

function Output({ name }: { name?: string }) {
  if (!name) return null;
  return (
    <div className="mt-3 flex items-center justify-between border-t border-border pt-2.5">
      <span className="flex min-w-0 items-center gap-1.5 font-mono text-xs text-muted-foreground">
        <FileText className="size-3.5 shrink-0" />
        <span className="truncate">{name}</span>
      </span>
      <span title="单步重跑会在任务工作台里开放" className="text-muted-foreground/40">
        <RotateCw className="size-3.5" aria-label="重跑此步（暂未开放）" />
      </span>
    </div>
  );
}

function StepNode({ data }: NodeProps<Node<Card & { w: number; extra?: React.ReactNode }>>) {
  return (
    <Summary title={data.title} rows={data.summary}>
      <div tabIndex={0} className={cn(frame(data.status, data.disabled), "px-4 py-3.5 outline-none focus-visible:ring-2 focus-visible:ring-ring")} style={{ width: data.w }}>
        <Handles />
        <Beam status={data.status} />
        <div className="flex items-center justify-between gap-2">
          <span className="text-[16px] font-medium">{data.title}</span>
          <StatusMark status={data.status} disabled={data.disabled} />
        </div>
        <div className={cn("mt-1 text-[13px] leading-5 text-muted-foreground", data.status === "returned" && "text-warning")}>{data.note}</div>
        {data.extra}
        <Output name={data.output} />
      </div>
    </Summary>
  );
}

function Units({ units }: { units: [string, number][] }) {
  if (!units.length) return null;
  const max = Math.max(...units.map(([, n]) => n), 1);
  return (
    <div className="mt-3 grid grid-cols-[auto_1fr_auto] items-center gap-x-2 gap-y-1">
      {units.map(([key, n]) => (
        <div key={key} className="contents">
          <span className="font-mono text-[11px] text-muted-foreground">{key}</span>
          <span className="block h-1 rounded-full bg-muted"><span className="block h-full rounded-full bg-foreground/45" style={{ width: `${(n / max) * 100}%` }} /></span>
          <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{n}</span>
        </div>
      ))}
    </div>
  );
}

function Drafts({ draft }: { draft: number }) {
  return (
    <span className="flex gap-1" aria-label={`第 ${draft} 稿`}>
      {[1, 2, 3].map((n) => (
        <span key={n} className={cn("size-1.5 rounded-full", n <= draft ? (n > 1 ? "bg-warning" : "bg-foreground/70") : "bg-muted-foreground/25")} />
      ))}
    </span>
  );
}

function SectionRow({ s, selected, onSelect }: { s: BoardSection; selected: boolean; onSelect: (key: string) => void }) {
  const live = LIVE.includes(s.status);
  return (
    <Summary title={`${s.key} ${s.heading || "等待规划"}`} rows={s.summary}>
      <button
        type="button"
        onClick={() => onSelect(s.key)}
        className={cn(
          "nodrag block h-[62px] w-full border-l-2 px-3.5 py-2.5 text-left leading-5 transition-colors outline-none hover:bg-accent/60 focus-visible:bg-accent/60",
          s.status === "active" ? "border-primary" : live ? "border-warning" : "border-transparent",
          selected && "bg-accent",
          s.status === "idle" && "opacity-50",
        )}
      >
        <span className="flex items-center gap-2">
          <span className="font-mono text-xs text-muted-foreground tabular-nums">{s.key}</span>
          <span className="min-w-0 flex-1 truncate text-sm">{s.heading || "等待规划"}</span>
          <Drafts draft={s.draft} />
          <StatusMark status={s.status} />
        </span>
        <span className={cn("mt-1 block truncate pl-7 text-xs leading-4 text-muted-foreground", live && s.status !== "active" && "text-warning")}>
          {s.status === "done" && s.han ? `${s.han.toLocaleString()} 字 · ${s.note}` : s.note}
        </span>
      </button>
    </Summary>
  );
}

function WaveNode({ data }: NodeProps<Node<Wave & { w: number; selected: string | null; onSelect: (key: string) => void }>>) {
  return (
    <div className={cn(frame(data.status), "pt-0.5")} style={{ width: data.w, height: WAVE_H }}>
      <Handles />
      <Beam status={data.status} />
      <Summary title={data.title} rows={data.summary}>
        <div tabIndex={0} className="flex h-[44px] items-center justify-between px-3.5 outline-none focus-visible:bg-accent/60">
          <span className="text-[16px] font-medium">{data.title}</span>
          <span className="flex items-center gap-2 text-xs text-muted-foreground">
            {data.note}
            <StatusMark status={data.status} />
          </span>
        </div>
      </Summary>
      <div className="border-t border-border">
        {data.sections.map((s) => (
          <SectionRow key={s.key} s={s} selected={data.selected === s.key} onSelect={data.onSelect} />
        ))}
      </div>
    </div>
  );
}

function GateNode({ data }: NodeProps<Node<BoardModel["gate"] & { w: number }>>) {
  return (
    <Summary title="闸：整章检查与发布" rows={data.summary}>
      <div tabIndex={0} className={cn(frame(data.status), "px-4 py-3.5 outline-none focus-visible:ring-2 focus-visible:ring-ring")} style={{ width: data.w, minHeight: WAVE_H }}>
        <Handles />
        <Beam status={data.status} />
        <div className="flex items-center justify-between">
          <span className="text-[16px] font-medium">整章检查</span>
          <StatusMark status={data.status} />
        </div>
        <ul className="mt-3 space-y-2.5">
          {data.chapters.map((c) => (
            <li key={c.key} className="flex items-center justify-between text-sm">
              <span className={cn(!c.passed && "text-muted-foreground")}>第 {Number(c.key)} 章</span>
              {c.passed ? <Check className="size-3.5 text-success" aria-label="通过" /> : <span className="size-1.5 rounded-full bg-muted-foreground/40" aria-label="未检查" />}
            </li>
          ))}
        </ul>
        <div className="mt-4 border-t border-border pt-2.5 text-[13px] text-muted-foreground">{data.note}</div>
      </div>
    </Summary>
  );
}

function ProductNode({ data }: NodeProps<Node<BoardModel["product"] & { w: number }>>) {
  return (
    <Summary title="成品" rows={data.summary}>
      <div tabIndex={0} className={cn(frame(data.status), "px-4 py-3.5 outline-none focus-visible:ring-2 focus-visible:ring-ring")} style={{ width: data.w }}>
        <Handles />
        <div className="flex items-center justify-between">
          <span className="text-[16px] font-medium">成品</span>
          <StatusMark status={data.status} />
        </div>
        <div className="mt-2 font-serif text-[17px] leading-snug break-all">{data.output ?? "结果.docx"}</div>
        <div className="mt-1 text-[13px] text-muted-foreground">{data.note}</div>
        {data.value && <div className="mt-3 font-mono text-2xl tabular-nums">{data.value}</div>}
        {data.href && (
          <a href={data.href} className="nodrag mt-3 inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90">
            <Download className="size-4" /> 下载 Word
          </a>
        )}
      </div>
    </Summary>
  );
}

const nodeTypes = { header: HeaderNode, step: StepNode, wave: WaveNode, gate: GateNode, product: ProductNode };

// 节点不可拖、不可选时，React Flow 默认给它 pointer-events: none（鼠标会穿透到底板）；
// 卡片要响应悬停和点击，所以显式打开
const fixed = { draggable: false, selectable: false, connectable: false, style: { pointerEvents: "all" } } as const;

export function FlowView({
  model,
  selected,
  onSelect,
  bottomInset = 0,
}: {
  model: BoardModel;
  selected: string | null;
  onSelect: (key: string) => void;
  /** 底部留白（像素）：上面浮着输入框时，图不要被它挡住。 */
  bottomInset?: number;
}) {
  const built = useMemo<Node[]>(() => {
    const header = (id: string, index: number, title: string, x: number, w: number): Node => ({
      id: `h-${id}`, type: "header", position: { x, y: 0 }, data: { index, title, w }, ...fixed,
    });
    const { input, plan, waves, figures, gate, product } = model;
    const writingW = COL.wave2.x + COL.wave2.w - COL.wave1.x;
    return [
      header("input", 1, "用户输入处理", COL.input.x, COL.input.w),
      header("plan", 2, "统稿规划", COL.plan.x, COL.plan.w),
      header("write", 3, "写作", COL.wave1.x, writingW),
      header("gate", 4, "闸", COL.gate.x, COL.gate.w),
      header("product", 5, "成品", COL.product.x, COL.product.w),
      // 第一列按原型：处理用户输入在上，检索在下，两路汇进中间的“合并项目上下文”
      { id: "process", type: "step", position: { x: COL.input.x, y: TOP }, data: { ...input.process, w: COL.input.w }, ...fixed },
      { id: "merge", type: "step", position: { x: COL.input.x, y: TOP + CARD_H + INPUT_GAP }, data: { ...input.merge, w: COL.input.w }, ...fixed },
      { id: "search", type: "step", position: { x: COL.input.x, y: TOP + 2 * (CARD_H + INPUT_GAP) }, data: { ...input.search, w: COL.input.w }, ...fixed },
      { id: "plan", type: "step", position: { x: COL.plan.x, y: TOP }, data: { ...plan, w: COL.plan.w, extra: <Units units={plan.units} /> }, ...fixed },
      { id: "wave1", type: "wave", position: { x: COL.wave1.x, y: TOP }, data: { ...waves[0], w: COL.wave1.w, selected, onSelect }, ...fixed },
      { id: "wave2", type: "wave", position: { x: COL.wave2.x, y: TOP }, data: { ...waves[1], w: COL.wave2.w, selected, onSelect }, ...fixed },
      { id: "figures", type: "step", position: { x: COL.wave1.x, y: TOP + WAVE_H + 48 }, data: { ...figures, w: writingW }, ...fixed },
      { id: "gate", type: "gate", position: { x: COL.gate.x, y: TOP }, data: { ...gate, w: COL.gate.w }, ...fixed },
      { id: "product", type: "product", position: { x: COL.product.x, y: TOP }, data: { ...product, w: COL.product.w }, ...fixed },
    ];
  }, [model, selected, onSelect]);

  const edges = useMemo<BuiltInEdge[]>(() => {
    const statusOf: Record<string, Status> = {
      process: model.input.process.status,
      merge: model.input.merge.status,
      search: model.input.search.status,
      plan: model.plan.status,
      wave1: model.waves[0].status,
      wave2: model.waves[1].status,
      figures: model.figures.status,
      gate: model.gate.status,
      product: model.product.status,
    };
    const edge = (source: string, target: string, sourceHandle = "r", targetHandle = "l", off = false): BuiltInEdge => {
      const s = statusOf[target] ?? "idle";
      const live = !off && LIVE.includes(s);
      const reached = !off && s !== "idle";
      const out: BuiltInEdge = {
        id: `${source}-${target}`,
        source, target, sourceHandle, targetHandle,
        type: "smoothstep",
        pathOptions: { borderRadius: 10 },
        animated: live,
        style: {
          stroke: live ? "var(--primary)" : reached ? "color-mix(in oklab, var(--foreground) 30%, transparent)" : "var(--border)",
          strokeWidth: 1.25,
          strokeDasharray: reached || live ? undefined : "4 4",
        },
      };
      return out;
    };
    return [
      edge("process", "merge", "b", "t"),
      edge("search", "merge", "tb", "bt", true),
      edge("merge", "plan"),
      edge("plan", "wave1"),
      edge("wave1", "wave2"),
      edge("wave2", "figures", "b", "t"),
      edge("wave2", "gate"),
      edge("figures", "gate"),
      edge("gate", "product"),
    ];
  }, [model]);

  // 容器大小变了（窗口缩放、侧栏收起）就重新铺满，底部留白始终生效
  const fitOptions = useMemo(
    () => ({ padding: bottomInset ? { x: 0.03, top: 0.04, bottom: `${bottomInset}px` as const } : 0.04 }),
    [bottomInset],
  );
  const wrapper = useRef<HTMLDivElement>(null);
  const flow = useRef<ReactFlowInstance<Node, BuiltInEdge> | null>(null);
  useEffect(() => {
    const el = wrapper.current;
    if (!el) return;
    const observer = new ResizeObserver(() => void flow.current?.fitView(fitOptions));
    observer.observe(el);
    return () => observer.disconnect();
  }, [fitOptions]);

  // React Flow 先量节点尺寸再显示；数据随事件变，量好的尺寸要带过去，否则节点一直隐藏
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(built);
  useEffect(() => {
    setNodes((prev) => built.map((n) => ({ ...n, measured: prev.find((p) => p.id === n.id)?.measured })));
  }, [built, setNodes]);

  return (
    <div ref={wrapper} className="size-full">
    <ReactFlow
      nodes={nodes}
      onNodesChange={onNodesChange}
      edges={edges}
      nodeTypes={nodeTypes}
      fitView
      fitViewOptions={fitOptions}
      // 默认最多缩到 50%，窄窗口装不下五列；放宽到 20%，整张图总能完整显示
      minZoom={0.2}
      onInit={(instance) => {
        flow.current = instance;
      }}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      panOnDrag={false}
      zoomOnScroll={false}
      zoomOnPinch={false}
      zoomOnDoubleClick={false}
      preventScrolling={false}
      className="!bg-transparent"
    />
    </div>
  );
}
