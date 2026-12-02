import {
  Handle,
  Position,
  ReactFlow,
  useNodesState,
  type BuiltInEdge,
  type Node,
  type NodeProps,
  type ReactFlowInstance,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Check, CornerDownLeft, Repeat2, X } from "lucide-react";
import { useEffect, useMemo, useRef } from "react";
import { cn } from "@/lib/utils";
import { Summary } from "../board/Summary";
import type { SummaryRow } from "../board/model";
import type { FlowNode, FlowState, FlowStatus } from "./core";
import { layout, signature } from "./layout";

// 通用容器树视图：只看节点的类型、状态、消息和依赖边，不认识任何具体业务。

const STATUS_TEXT: Record<FlowStatus, string> = {
  declared: "未开始",
  planned: "已规划",
  running: "进行中",
  returned: "退回修改",
  done: "完成",
  failed: "失败",
  skipped: "跳过",
  reused: "复用",
};
const ORIGIN_TEXT: Record<string, string> = { harness: "流程声明", plan: "规划生成", runtime: "运行中生成" };
const LIVE: FlowStatus[] = ["running", "returned"];

function frame(status: FlowStatus, container: boolean) {
  return cn(
    "relative size-full rounded-lg border transition-[opacity,border-color,box-shadow] duration-200",
    container ? "bg-white/[0.015]" : "bg-card text-card-foreground",
    status === "declared" && "border-dashed border-border/90 opacity-60",
    status === "planned" && "border-border opacity-80",
    status === "running" && "border-primary/60 shadow-[0_0_28px_-10px_var(--primary)]",
    status === "returned" && "border-warning/60 shadow-[0_0_28px_-10px_var(--warning)]",
    status === "failed" && "border-destructive/60",
    (status === "done" || status === "skipped" || status === "reused") && "border-border",
  );
}

function Mark({ status }: { status: FlowStatus }) {
  if (status === "done") return <Check className="size-3.5 shrink-0 text-success" aria-label="完成" />;
  if (status === "reused") return <Repeat2 className="size-3.5 shrink-0 text-muted-foreground" aria-label="复用" />;
  if (status === "returned") return <CornerDownLeft className="size-3.5 shrink-0 text-warning" aria-label="退回修改" />;
  if (status === "failed") return <X className="size-3.5 shrink-0 text-destructive" aria-label="失败" />;
  if (status === "running")
    return (
      <span className="relative flex size-2 shrink-0" aria-label="进行中">
        <span className="absolute inline-flex size-full animate-ping rounded-full bg-primary opacity-60 motion-reduce:hidden" />
        <span className="relative inline-flex size-2 rounded-full bg-primary" />
      </span>
    );
  return <span className="size-2 shrink-0 rounded-full border border-muted-foreground/70" aria-label={STATUS_TEXT[status]} />;
}

function rows(node: FlowNode): SummaryRow[] {
  const out: SummaryRow[] = [
    { label: "状态", value: STATUS_TEXT[node.status], tone: node.status === "done" ? "ok" : LIVE.includes(node.status) ? "live" : node.status === "failed" ? "warn" : undefined },
    { label: "来源", value: ORIGIN_TEXT[node.origin] ?? node.origin },
  ];
  if (node.attempt > 1) out.push({ label: "尝试", value: `第 ${node.attempt} 次` });
  if (node.message?.text) out.push({ label: "最新", value: node.message.text });
  return out;
}

const HANDLE = "!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent";
function Handles() {
  return (
    <>
      <Handle type="target" position={Position.Left} className={HANDLE} />
      <Handle type="source" position={Position.Right} className={HANDLE} />
    </>
  );
}

type Data = { node: FlowNode };

function LeafNode({ data }: NodeProps<Node<Data>>) {
  const { node } = data;
  return (
    <Summary title={node.label} rows={rows(node)}>
      <div tabIndex={0} className={cn(frame(node.status, false), "flex flex-col justify-center gap-1 px-3 outline-none focus-visible:ring-2 focus-visible:ring-ring")}>
        <Handles />
        <div className="flex items-center gap-2">
          <Mark status={node.status} />
          <span className="truncate text-[13px] font-medium leading-5">{node.label}</span>
        </div>
        <div className="truncate pl-4 text-[12px] leading-4 text-muted-foreground">
          {node.message?.text ?? STATUS_TEXT[node.status]}
        </div>
      </div>
    </Summary>
  );
}

function ContainerNode({ data }: NodeProps<Node<Data & { empty: boolean }>>) {
  const { node, empty } = data;
  return (
    <div className={frame(node.status, true)}>
      <Handles />
      <Summary title={node.label} rows={rows(node)}>
        <div tabIndex={0} className="flex h-[38px] items-center gap-2 px-3 outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <Mark status={node.status} />
          <span className={cn("truncate text-[13px] leading-5", node.kind === "stage" ? "font-semibold" : "font-medium")}>{node.label}</span>
          {node.message?.text && !empty && <span className="ml-auto truncate text-[11px] text-muted-foreground">{node.message.text}</span>}
        </div>
      </Summary>
      {empty && (
        <div className="px-3 pt-2 text-[12px] leading-5 text-muted-foreground">{node.message?.text ?? "等待生成"}</div>
      )}
    </div>
  );
}

const nodeTypes = { leaf: LeafNode, container: ContainerNode };

export function FlowTreeView({ state, bottomInset = 0 }: { state: FlowState; bottomInset?: number }) {
  const boxes = useMemo(() => layout(state), [state]);
  const shape = signature(boxes);
  const built = useMemo<Node[]>(
    () =>
      boxes.map((b) => ({
        id: b.id,
        type: b.container ? "container" : "leaf",
        position: { x: b.x, y: b.y },
        ...(b.parent ? { parentId: b.parent } : {}),
        width: b.w,
        height: b.h,
        style: { width: b.w, height: b.h, pointerEvents: "all" as const },
        data: { node: b.node, empty: b.container && !boxes.some((c) => c.parent === b.id) },
        draggable: false,
        selectable: false,
      })),
    [boxes],
  );
  const edges = useMemo<BuiltInEdge[]>(
    () =>
      Object.values(state.edges).map((e) => {
        const live = [state.nodes[e.target]?.status, state.nodes[e.source]?.status].some((s) => s !== undefined && LIVE.includes(s));
        return {
          id: e.id,
          source: e.source,
          target: e.target,
          type: "smoothstep",
          animated: live,
          zIndex: 1,
          style: { stroke: live ? "var(--primary)" : "var(--border)", strokeWidth: 1.25 },
        };
      }),
    [state],
  );

  // 量好的尺寸要带过去，否则数据一变节点又被隐藏（同运行看板）
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(built);
  useEffect(() => {
    setNodes((prev) => built.map((n) => ({ ...n, measured: prev.find((p) => p.id === n.id)?.measured })));
  }, [built, setNodes]);

  const fitOptions = useMemo(
    () => ({ padding: bottomInset ? { x: 0.03, top: 0.05, bottom: `${bottomInset}px` as const } : 0.05 }),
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
  // 长出新容器后重新铺满；只有状态变化时视口不动
  useEffect(() => {
    const timer = window.setTimeout(() => void flow.current?.fitView({ ...fitOptions, duration: 300 }), 60);
    return () => window.clearTimeout(timer);
  }, [shape, fitOptions]);

  return (
    <div ref={wrapper} className="relative size-full">
      {state.sync && (
        <div role="status" className="absolute left-3 top-3 z-10 rounded-md border border-warning/50 bg-background/90 px-3 py-1.5 text-xs text-warning">
          可视化落后于实际执行（第 {state.sync.at} 条事件没能显示），已记录，等待重建
        </div>
      )}
      <ReactFlow
        nodes={nodes}
        onNodesChange={onNodesChange}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={fitOptions}
        minZoom={0.15}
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
