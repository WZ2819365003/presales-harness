import { useState } from "react";
import {
  Check,
  ChevronRight,
  CornerDownLeft,
  Download,
  Image as ImageIcon,
} from "lucide-react";
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card";
import { childrenOf, type FlowNode, type FlowState } from "../flowtree/core";
import { visibleStageBoxes } from "../flowtree/canvasPlan";
import { SectionCard } from "./SectionCard";
import type { LiveSection } from "../run/live";
import "./canvas.css";

export const stateText = {
  declared: "未开始",
  planned: "未开始",
  running: "执行中",
  returned: "退改中",
  done: "已完成",
  failed: "失败",
  skipped: "已跳过",
  reused: "已复用",
};

function Mark({ node }: { node: FlowNode }) {
  return (
    <span
      aria-label={stateText[node.status]}
      className="canvas-mark"
      data-status={node.status}
    >
      {node.status === "done" || node.status === "reused" ? (
        <Check size={13} />
      ) : node.status === "returned" ? (
        <CornerDownLeft size={13} />
      ) : (
        "●"
      )}
    </span>
  );
}

type Pick = (node: FlowNode, draft?: number) => void;
function NodeCard({
  node,
  detail,
  compact,
  caption,
  figure,
}: {
  node: FlowNode;
  detail: Pick;
  compact?: boolean;
  caption?: string;
  figure?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const msg = node.message?.text;
  const artifact = typeof node.meta?.outputLabel === "string" ? node.meta.outputLabel : undefined;
  const status =
    typeof node.meta?.statusLabel === "string"
      ? node.meta.statusLabel
      : stateText[node.status];
  return (
    <HoverCard
      open={open}
      onOpenChange={setOpen}
      openDelay={160}
      closeDelay={200}
    >
      <HoverCardTrigger asChild>
        <button
          type="button"
          data-node={node.id}
          data-status={node.status}
          className={"canvas-card" + (compact ? " compact" : "")}
          onClick={() => detail(node)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              detail(node);
            }
          }}
        >
          <span className="canvas-label">
            {figure && <ImageIcon size={14} />}
            <span>{caption || node.label}</span>
            <Mark node={node} />
          </span>
          <span className="canvas-status">{status}{node.attempt > 0 && ` · 第 ${node.attempt} 次`}</span>
          {msg && <small title={msg}>{msg}</small>}
          {artifact && <span className="canvas-output"><span>产出 · {artifact}</span>详情 ›</span>}
        </button>
      </HoverCardTrigger>
      <HoverCardContent
        side="top"
        collisionPadding={12}
        className="dark space-y-2 border border-border p-4 text-sm"
      >
        <strong>{node.label}</strong>
        <div className="text-xs text-muted-foreground">
          {stateText[node.status]}
          {node.attempt > 1 && " · 第 " + node.attempt + " 次尝试"}
        </div>
        {msg && <p>{msg}</p>}
        <button
          className="inline-flex items-center gap-1 text-primary"
          onClick={() => detail(node)}
        >
          查看详情 <ChevronRight size={14} />
        </button>
      </HoverCardContent>
    </HoverCard>
  );
}

export function CanvasBoard({
  state,
  runId,
  sections,
  files,
  detail,
}: {
  state: FlowState;
  runId: string;
  sections?: Record<string, LiveSection>;
  files?: Record<string, Record<number, string>>;
  detail: Pick;
}) {
  const stages = visibleStageBoxes(state);
  const edges = Object.values(state.edges);
  const tracks = stages
    .map(
      (s) =>
        `minmax(${s.columns * 138 + (s.columns - 1) * 8 + 20}px, ${s.columns}fr)`,
    )
    .join(" ");
  return (
    <div className="canvas-viewport">
      {state.sync && <p role="status">正在同步运行记录</p>}
      <div className="canvas-stages" style={{ gridTemplateColumns: tracks }}>
        {stages.map(({ root, items, mode, footer, rows }, i) => {
          const linked = edges.some(
            (e) => e.source === root.id && e.target === stages[i + 1]?.root.id,
          );
          return (
            <section
              key={root.id}
              className="canvas-stage"
              data-stage={root.id}
              data-linked={linked}
              data-status={root.status}
            >
              <header>
                <span>{String(i + 1).padStart(2, "0")}</span>
                <h2>
                  <button className="stage-detail" onClick={() => detail(root)}>
                    {root.label}
                  </button>
                </h2>
                <i
                  className="canvas-stage-light"
                  aria-label={stateText[root.status]}
                  title={stateText[root.status]}
                />
              </header>
              <div className="canvas-body" data-mode={mode}>
                {mode === "lanes" ? (
                  <>
                    {items.length > 0 && (
                      <div
                        className="canvas-lanes"
                        style={{
                          gridTemplateColumns: `repeat(${items.length}, minmax(0,1fr))`,
                        }}
                      >
                        {items.map((lane) => (
                          <div className="canvas-lane" key={lane.id}>
                            <button onClick={() => detail(lane)}>
                              {lane.label}
                            </button>
                            {childrenOf(state, lane.id).map((n) =>
                              n.id.startsWith("sec:") ? (
                                <SectionCard
                                  key={n.id}
                                  node={n}
                                  section={sections?.[n.id.slice(4)]}
                                  files={files?.[n.id.slice(4)]}
                                  status={stateText[n.status]}
                                  detail={detail}
                                />
                              ) : (
                                <NodeCard
                                  compact
                                  key={n.id}
                                  node={n}
                                  detail={detail}
                                />
                              ),
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    {footer && (
                      <NodeCard node={footer} figure detail={detail} />
                    )}
                  </>
                ) : (
                  items.map((n, j) => {
                    const nextId = items[j + 1]?.id;
                    const arrow = edges.find(
                      (e) =>
                        (e.source === n.id && e.target === nextId) ||
                        (e.target === n.id && e.source === nextId),
                    );
                    return (
                      <div
                        key={n.id}
                        className="canvas-slot"
                        style={rows ? { gridRow: rows.indexOf(n.id) + 1 } : undefined}
                        data-next={edges.some(
                          (e) =>
                            e.source === n.id && e.target === items[j + 1]?.id,
                        )}
                      >
                        <NodeCard node={n} detail={detail} />
                        {mode === "merge" && arrow && (
                          <span className="canvas-arrow" aria-hidden>
                            {arrow.source === n.id ? "↓" : "↑"}
                          </span>
                        )}
                      </div>
                    );
                  })
                )}
                {root.id === "word" && root.status === "done" && (
                  <a
                    className="canvas-download"
                    href={`/api/runs/${encodeURIComponent(runId)}/download`}
                  >
                    <Download size={14} />
                    下载 Word
                  </a>
                )}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
}
