import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import type { FlowNode } from "../flowtree/core";
import type { LiveSection } from "../run/live";
import { SummaryHover } from "./CardSummary";

export function SectionCard({
  node,
  section,
  files,
  status,
  hover,
  detail,
}: {
  node: FlowNode;
  section?: LiveSection;
  files?: Record<number, string>;
  status: string;
  hover?: string[];
  detail: (node: FlowNode, draft?: number) => void;
}) {
  const [pinned, setPinned] = useState<number | null>(null);
  const history = new Map(section?.drafts.map((d) => [d.draft, d]));
  const numbers = new Set([
    ...Object.keys(files ?? {}).map(Number),
    ...history.keys(),
  ]);
  if (section?.draft) numbers.add(section.draft);
  const ordered = [...numbers].sort((a, b) => a - b);
  const latest = ordered.at(-1);
  const draft = pinned !== null && numbers.has(pinned) ? pinned : latest;
  const index = draft === undefined ? -1 : ordered.indexOf(draft);
  const record = draft === undefined ? undefined : history.get(draft);
  const file = draft === undefined ? undefined : files?.[draft];
  const outcome = record
    ? {
        passed: "通过",
        expand: "退回扩写",
        returned: "退改",
        released: "按初稿放行",
      }[record.outcome]
    : undefined;
  const liveText =
    !record && section?.partial && section.partial.draft === draft
      ? section.partial.parts.join("\n\n").trim()
      : "";
  const summary =
    liveText.slice(-48) ||
    record?.problems[0] ||
    (record?.outcome === "expand"
      ? `当前 ${record.han ?? "—"} 字，目标 ${record.target ?? "—"} 字`
      : "") ||
    (draft === latest ? section?.excerpt || node.message?.text : undefined);
  function previous() {
    const next = ordered[(index - 1 + ordered.length) % ordered.length];
    setPinned(next === latest ? null : (next ?? null));
  }
  return (
    <SummaryHover
      node={node}
      fields={hover}
      onDetail={() => detail(node, draft)}
    >
      <article
        className="canvas-card compact canvas-section"
        data-node={node.id}
        data-status={node.status}
      >
        <div className="canvas-label">
          <span>{node.label}</span>
        </div>
        <span className="canvas-status">{status}</span>
        {draft !== undefined && (
          <div className="draft-switch">
            {ordered.length > 1 && (
              <button
                type="button"
                onClick={previous}
                aria-label="循环查看上一稿"
              >
                <ChevronLeft size={14} />
              </button>
            )}
            <span>
              第 {draft} 次{outcome && " · " + outcome}
            </span>
            {pinned !== null && pinned !== latest && (
              <button type="button" onClick={() => setPinned(null)}>
                最新
              </button>
            )}
          </div>
        )}
        {summary && (
          <small data-preview={liveText ? "live" : undefined} title={summary}>
            {summary}
          </small>
        )}
        <button
          className="draft-detail"
          type="button"
          onClick={() => detail(node, draft)}
        >
          {file && <span title={file}>{file}</span>}详情
          <ChevronRight size={12} />
        </button>
      </article>
    </SummaryHover>
  );
}
