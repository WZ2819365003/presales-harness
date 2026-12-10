import { useEffect, useMemo, useState } from "react";
import { api, type NodeOutput } from "../api";
import { stored } from "../runCache";
import { FigureImage } from "./FigureImage";

/** 看板卡片的节点 ID → Tab 2 编号树里对应的节点（后端按卡片 id 登记在每一行上）。 */
export function outputFor(nodes: NodeOutput[], focus?: string): string | undefined {
  if (!focus) return undefined;
  const direct = nodes.find((n) => n.card === focus)?.node;
  if (direct) return direct;
  // 阶段容器没有单独一行：落到对应分组；出件步骤落到 Word
  const stages: Record<string, string> = { quality: "4", publish: "5.1", release: "5.1" };
  return stages[focus] ?? (focus.startsWith("step:") ? "5.1" : undefined);
}

/** 配图节点（来源是 figure-jobs.json#图位）对应的图位。 */
export function figureSlot(n: NodeOutput): string | undefined {
  return /figure-jobs\.json#([\w-]+)$/.exec(n.source ?? "")?.[1];
}

/**
 * Tab 2：左边固定编号的节点树，右边选中节点的最终原文。数据来自账本 node_outputs 表，
 * 阶段结束时后端写入；refresh 变化（如运行进度推进）时重新读取。
 */
export function OutputTree({
  runId,
  focus,
  refresh,
}: {
  runId: string;
  focus?: string;
  refresh?: unknown;
}) {
  const [nodes, setNodes] = useState<NodeOutput[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<string>();
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let current = true;
    void stored<{ nodes: NodeOutput[] }>(`outputs:${runId}`).then((d) => {
      if (current && d) setNodes((n) => n ?? d.nodes);
    });
    api
      .outputs(runId)
      .then((data) => {
        if (!current) return;
        setNodes(data.nodes);
        setError("");
      })
      .catch(() => current && setError("读取节点结果失败"));
    return () => {
      current = false;
    };
  }, [runId, refresh, retry]);

  useEffect(() => {
    if (nodes) {
      const target = outputFor(nodes, focus);
      if (target) setPicked(target);
    }
  }, [focus, nodes]);

  const children = useMemo(() => {
    const map = new Map<string | null, NodeOutput[]>();
    for (const n of nodes ?? []) map.set(n.parent, [...(map.get(n.parent) ?? []), n]);
    return map;
  }, [nodes]);

  if (error)
    return (
      <p role="status" className="p-6 text-sm text-muted-foreground">
        {error} <button onClick={() => setRetry((v) => v + 1)}>重试</button>
      </p>
    );
  if (!nodes) return <p className="p-6 text-sm text-muted-foreground">正在读取节点结果…</p>;
  if (!nodes.length)
    return <p className="p-6 text-sm text-muted-foreground">本任务还没有登记节点结果。</p>;

  const selected = nodes.find((n) => n.node === picked) ?? nodes.find((n) => n.text) ?? nodes[0]!;
  const kids = children.get(selected.node) ?? [];
  const label = (n: NodeOutput) => (n.parent ? `${n.node} ${n.title}` : n.title);

  /** 一层一层往下画：顶层是“一、消化素材”这类分组，其下按编号缩进。 */
  function entry(n: NodeOutput) {
    const kids = children.get(n.node) ?? [];
    const grouping = kids.length > 0;
    return (
      <li key={n.node}>
        <button
          className={grouping ? "ctx-entry font-medium" : "ctx-entry"}
          aria-current={n.node === selected.node ? "page" : undefined}
          onClick={() => setPicked(n.node)}
        >
          {n.parent && <span>{n.node}</span>}
          {n.title}
          {!grouping && !n.text && <em className="ctx-empty">暂无</em>}
        </button>
        {grouping && <ul>{kids.map(entry)}</ul>}
      </li>
    );
  }

  return (
    <div className="ctx-layout">
      <nav aria-label="节点目录">
        <ul>{(children.get(null) ?? []).map(entry)}</ul>
      </nav>
      <article key={selected.node}>
        <h3 className="mb-1 font-serif text-2xl">{label(selected)}</h3>
        {selected.source && (
          <div className="mb-4 font-mono text-xs text-muted-foreground">{selected.source}</div>
        )}
        {figureSlot(selected) && <FigureImage runId={runId} slot={figureSlot(selected)!} refresh={refresh} />}
        {selected.text ? (
          <div className="whitespace-pre-wrap break-words text-sm leading-7">{selected.text}</div>
        ) : kids.length ? (
          <ul className="space-y-1 text-sm">
            {kids.map((k) => (
              <li key={k.node}>
                <button className="text-left hover:underline" onClick={() => setPicked(k.node)}>
                  {label(k)}
                  {!k.text && " · 暂无"}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">这个节点还没有产出结果。</p>
        )}
      </article>
    </div>
  );
}
