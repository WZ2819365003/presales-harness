import { useEffect, useMemo, useState } from "react";
import { api, type NodeOutput } from "../api";

/** 看板卡片的节点 ID → Tab 2 编号树里对应的节点（按原文来源文件对上）。 */
export function outputFor(nodes: NodeOutput[], focus?: string): string | undefined {
  if (!focus) return undefined;
  const bySource = (part: string) => nodes.find((n) => n.source?.includes(part))?.node;
  const fixed: Record<string, string> = {
    input: "1.1",
    web: "1.2",
    intake: "1.3",
    brief: "1.3",
    plan: "2.1",
    allocation: "2.2",
    word: "5.1",
    publish: "5.1",
  };
  if (fixed[focus]) return fixed[focus];
  if (focus.startsWith("sec:")) return bySource(`section-${focus.slice(4)}.json`);
  if (focus.startsWith("gate:")) return bySource(`chapter-${focus.slice(5)}-hooks.json`);
  if (focus.startsWith("img:")) return nodes.find((n) => n.parent === "3" && n.title === "配图")?.node;
  if (focus.startsWith("step:")) return "5.1";
  return undefined;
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

  return (
    <div className="ctx-layout">
      <nav aria-label="节点目录">
        <ul>
          {(children.get(null) ?? []).map((group) => (
            <li key={group.node}>
              <button
                className="ctx-entry font-medium"
                aria-current={group.node === selected.node ? "page" : undefined}
                onClick={() => setPicked(group.node)}
              >
                {group.title}
              </button>
              <ul>
                {(children.get(group.node) ?? []).map((n) => (
                  <li key={n.node}>
                    <button
                      className="ctx-entry"
                      aria-current={n.node === selected.node ? "page" : undefined}
                      onClick={() => setPicked(n.node)}
                    >
                      <span>{n.node}</span>
                      {n.title}
                      {!n.text && <em className="ctx-empty">暂无</em>}
                    </button>
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      </nav>
      <article key={selected.node}>
        <h3 className="mb-1 font-serif text-2xl">{label(selected)}</h3>
        {selected.source && (
          <div className="mb-4 font-mono text-xs text-muted-foreground">{selected.source}</div>
        )}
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
