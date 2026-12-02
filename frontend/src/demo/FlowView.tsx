import { Handle, Position, ReactFlow, useNodesState, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Check, CornerDownLeft, PenLine } from "lucide-react";
import { useEffect, useMemo } from "react";
import { Edge as AnimatedEdges } from "@/components/ai-elements/edge";
import { BorderBeam } from "@/components/ui/border-beam";
import { cn } from "@/lib/utils";
import type { DemoData, ReplayState, Status } from "./replay";

// 四条“章会话”泳道：每章第一批一节、第二批一节，同一会话里续写。
const LANES: [string, string][] = [["11", "12"], ["21", "22"], ["31", "32"], ["41", "42"]];
const LANE_Y = [0, 128, 256, 384];
const STAGE_Y = 196;
const X = { material: 0, plan: 196, wave1: 396, wave2: 664, figures: 936, publish: 1128, score: 1320 };

const LIVE: Status[] = ["active", "returned", "expanding"];

type StageData = { index: string; title: string; note: string; status: Status; value?: string };
type SectionData = {
  key: string;
  heading: string;
  lane: string;
  status: Status;
  note: string;
  draft: number;
  han: number;
  target: number | null;
  selected: boolean;
};

function frame(status: Status, selected = false) {
  return cn(
    "relative overflow-hidden rounded-lg border bg-card text-card-foreground transition-[opacity,border-color,box-shadow] duration-200",
    status === "idle" && "border-border opacity-45",
    status === "active" && "border-primary/60 shadow-[0_0_28px_-8px_var(--primary)]",
    (status === "returned" || status === "expanding") && "border-warning/60 shadow-[0_0_28px_-10px_var(--warning)]",
    (status === "done" || status === "waiting") && "border-border",
    selected && "ring-1 ring-foreground/40",
  );
}

function StatusMark({ status }: { status: Status }) {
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

function Handles() {
  return (
    <>
      <Handle type="target" position={Position.Left} className="!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent" />
      <Handle type="source" position={Position.Right} className="!size-1 !min-h-0 !min-w-0 !border-0 !bg-transparent" />
    </>
  );
}

function StageNode({ data }: NodeProps<Node<StageData>>) {
  return (
    <div className={cn(frame(data.status), "w-[172px] px-3.5 py-3")}>
      <Handles />
      {data.status === "active" && <BorderBeam size={60} duration={4} colorFrom="var(--primary)" colorTo="transparent" />}
      <div className="flex items-center justify-between">
        <span className="font-mono text-[11px] tracking-wider text-muted-foreground">{data.index}</span>
        <StatusMark status={data.status} />
      </div>
      <div className="mt-1.5 text-[17px] font-medium">{data.title}</div>
      {data.value && <div className="mt-1 font-mono text-2xl tabular-nums">{data.value}</div>}
      <div className={cn("mt-1 text-[13px] leading-5 text-muted-foreground", data.status === "returned" && "text-warning")}>
        {data.note}
      </div>
    </div>
  );
}

function SectionNode({ data }: NodeProps<Node<SectionData>>) {
  const ratio = data.target ? Math.min(1, data.han / data.target) : data.status === "done" ? 1 : 0;
  return (
    <div className={cn(frame(data.status, data.selected), "w-[244px] cursor-pointer px-3.5 py-3")}>
      <Handles />
      {data.status === "active" && <BorderBeam size={70} duration={3.5} colorFrom="var(--primary)" colorTo="transparent" />}
      <div className="flex items-center justify-between">
        <span className="font-mono text-[11px] tracking-wider text-muted-foreground">
          {data.key} · {data.lane}
        </span>
        <span className="flex items-center gap-2">
          <span className="flex gap-1" aria-label={`第 ${data.draft} 稿`}>
            {[1, 2, 3].map((n) => (
              <span
                key={n}
                className={cn(
                  "size-1.5 rounded-full",
                  n <= data.draft ? (n > 1 ? "bg-warning" : "bg-foreground/70") : "bg-muted-foreground/25",
                )}
              />
            ))}
          </span>
          <StatusMark status={data.status} />
        </span>
      </div>
      <div className="mt-1.5 truncate text-[17px] font-medium">{data.heading}</div>
      <div className={cn("mt-1 truncate text-[13px] text-muted-foreground", LIVE.includes(data.status) && data.status !== "active" && "text-warning")}>
        {data.note}
      </div>
      <div className="mt-2.5 h-[3px] overflow-hidden rounded-full bg-muted">
        {data.status === "active" ? (
          <div className="h-full w-1/3 animate-[demo-scan_1.4s_ease-in-out_infinite] rounded-full bg-primary motion-reduce:animate-none" />
        ) : (
          <div className={cn("h-full rounded-full", data.status === "done" ? "bg-success/80" : "bg-warning/80")} style={{ width: `${ratio * 100}%` }} />
        )}
      </div>
      <div className="mt-1 flex justify-between font-mono text-[11px] tabular-nums text-muted-foreground">
        <span>{data.status === "done" ? `${data.han.toLocaleString()} 字` : "—"}</span>
        <span>{data.target ? `目标 ${data.target.toLocaleString()}` : "测算表由引擎插入"}</span>
      </div>
    </div>
  );
}

const nodeTypes = { stage: StageNode, section: SectionNode };
const edgeTypes = { live: AnimatedEdges.Animated };

export function FlowView({
  data,
  state,
  selected,
  onSelect,
}: {
  data: DemoData;
  state: ReplayState;
  selected: string | null;
  onSelect: (key: string) => void;
}) {
  const { stages, sections } = state;
  const built = useMemo<Node[]>(() => {
    const stage = (id: keyof typeof stages, x: number, index: string, title: string, value?: string): Node<StageData> => ({
      id,
      type: "stage",
      position: { x, y: STAGE_Y },
      data: { index, title, value, ...stages[id] },
      draggable: false,
      selectable: false,
    });
    const list: Node[] = [
      stage("material", X.material, "01", "取材与上下文"),
      stage("plan", X.plan, "02", "统稿规划"),
      stage("figures", X.figures, "04", "配图"),
      stage("publish", X.publish, "05", "闸门与发布"),
      stage("score", X.score, "06", "评分", stages.score.status === "done" ? "88.0" : undefined),
    ];
    LANES.forEach((pair, lane) => {
      pair.forEach((key, wave) => {
        const info = data.sections[key];
        const st = sections[key];
        if (!info || !st) return;
        list.push({
          id: key,
          type: "section",
          position: { x: wave === 0 ? X.wave1 : X.wave2, y: LANE_Y[lane] ?? 0 },
          data: {
            key,
            heading: info.heading,
            lane: `第${lane + 1}章 · 第${wave + 1}批`,
            status: st.status,
            note: st.note,
            draft: st.draft,
            han: info.han,
            target: info.attempts[0]?.target ?? null,
            selected: selected === key,
          } satisfies SectionData,
          draggable: false,
          selectable: false,
        });
      });
    });
    return list;
  }, [data, stages, sections, selected]);

  const edges = useMemo<Edge[]>(() => {
    const live = (id: string) => {
      const s = sections[id]?.status ?? stages[id as keyof typeof stages]?.status;
      return s !== undefined && LIVE.includes(s);
    };
    const reached = (id: string) => (sections[id]?.status ?? stages[id as keyof typeof stages]?.status) !== "idle";
    const edge = (source: string, target: string): Edge => ({
      id: `${source}-${target}`,
      source,
      target,
      type: live(target) ? "live" : "default",
      style: {
        stroke: live(target) ? "var(--primary)" : reached(target) ? "color-mix(in oklab, var(--foreground) 28%, transparent)" : "var(--border)",
        strokeWidth: 1.25,
        strokeDasharray: reached(target) ? undefined : "4 4",
      },
    });
    const list = [edge("material", "plan")];
    for (const [first, second] of LANES) {
      list.push(edge("plan", first), edge(first, second), edge(second, "figures"));
    }
    list.push(edge("figures", "publish"), edge("publish", "score"));
    return list;
  }, [sections, stages]);

  // React Flow 先量节点尺寸再显示；数据每帧变，量好的尺寸要带过去，否则节点一直隐藏
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(built);
  useEffect(() => {
    setNodes((prev) => built.map((n) => ({ ...n, measured: prev.find((p) => p.id === n.id)?.measured })));
  }, [built, setNodes]);

  return (
    <ReactFlow
      nodes={nodes}
      onNodesChange={onNodesChange}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      fitView
      fitViewOptions={{ padding: 0.03 }}
      nodesDraggable={false}
      nodesConnectable={false}
      elementsSelectable={false}
      panOnDrag={false}
      zoomOnScroll={false}
      zoomOnPinch={false}
      zoomOnDoubleClick={false}
      preventScrolling={false}
      onNodeClick={(_, node) => node.type === "section" && onSelect(node.id)}
      className="!bg-transparent"
    />
  );
}
