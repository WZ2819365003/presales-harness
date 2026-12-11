import { useEffect, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { api, type Intake } from "../api";
import { childrenOf, type FlowNode, type FlowState } from "../flowtree/core";
import type { LiveState } from "../run/live";
import { stateText } from "./CanvasBoard";

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-border py-4">
      <h4 className="mb-2 font-medium">{title}</h4>
      <div className="whitespace-pre-wrap break-words text-sm leading-7 text-muted-foreground">
        {children}
      </div>
    </section>
  );
}

export function NodeContext({
  tree,
  runId,
  selected,
  draft,
  draftFile,
  select,
  live,
  sources,
  intake,
  historical = false,
}: {
  tree: FlowState;
  runId: string;
  selected: string;
  draft?: number;
  draftFile?: string;
  select: (id: string) => void;
  live?: LiveState;
  sources: ReactNode;
  intake?: Intake;
  historical?: boolean;
}) {
  const node = tree.nodes[selected] ?? childrenOf(tree, null)[0]!;
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [output, setOutput] = useState<{ title: string; text: string } | null>(
    null,
  );
  const [records, setRecords] = useState<{ title: string; text: string }[]>([]);
  const [info, setInfo] = useState("");
  const [retry, setRetry] = useState(0);
  const parents = new Set<string>();
  for (let p = node.parent; p; p = tree.nodes[p]?.parent ?? null)
    parents.add(p);
  useEffect(() => {
    setOutput(null);
    if (intake) {
      if (node.id === "input" && intake.draft)
        setOutput({
          title: "资料整理稿 · intake.json",
          text: JSON.stringify(intake.draft, null, 2),
        });
      const entries =
        node.id === "input"
          ? intake.blocks.map((b) => ({
              title: b.id + " · " + b.file,
              text: b.text,
            }))
          : node.id === "intake" || node.id === "brief"
            ? Object.entries(intake.draft?.sections ?? {}).map(
                ([title, items]) => ({
                  title,
                  text: items.map((item) => item.text).join("\n"),
                }),
              )
            : [];
      setRecords(entries);
      setInfo("");
      return;
    }
    if (historical && !draftFile && !node.meta?.outputLabel) {
      setRecords([]);
      setInfo("");
      return;
    }
    let current = true;
    setRecords([]);
    setInfo("正在读取归档…");
    api
      .nodeContext(runId, node.id, draft)
      .then((data) => {
        if (current) {
          setRecords(historical ? [] : data.records);
          setOutput(data.output ?? null);
          setInfo("");
        }
      })
      .catch(() => {
        if (current) setInfo("读取归档失败");
      });
    return () => {
      current = false;
    };
  }, [
    runId,
    node.id,
    node.status,
    node.attempt,
    draft,
    draftFile,
    historical,
    node.meta?.outputLabel,
    retry,
    intake,
  ]);
  function entry(n: FlowNode, number: string): ReactNode {
    const kids = childrenOf(tree, n.id);
    const open = expanded.has(n.id) || parents.has(n.id);
    return (
      <li key={n.id}>
        <div className="flex items-center gap-1">
          {kids.length ? (
            <button
              type="button"
              aria-label={(open ? "收起" : "展开") + n.label}
              aria-expanded={open}
              onClick={() => {
                if (parents.has(n.id)) select(n.id);
                setExpanded((old) => {
                  const next = new Set(old);
                  if (open) next.delete(n.id);
                  else next.add(n.id);
                  return next;
                });
              }}
            >
              {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
          ) : (
            <span className="w-3.5 shrink-0" />
          )}
          <button
            className="ctx-entry"
            aria-current={n.id === node.id ? "page" : undefined}
            onClick={() => select(n.id)}
          >
            <span>{number}</span>
            {n.label}
          </button>
        </div>
        {open && kids.length > 0 && (
          <ul>{kids.map((k, i) => entry(k, number + "." + (i + 1)))}</ul>
        )}
      </li>
    );
  }
  const section = node.id.startsWith("sec:")
    ? live?.sections[node.id.slice(4)]
    : undefined;
  const partial =
    section?.partial?.draft === draft
      ? section?.partial?.parts.join("\n\n")
      : "";
  const drafting =
    partial &&
    !section?.drafts.some((d) => d.draft === draft) &&
    live?.run.status === "running";
  const kids = childrenOf(tree, node.id);
  const outlineSearch = node.meta?.outlineSearch;
  return (
    <div className="ctx-layout">
      <nav aria-label="上下文目录">
        <ul>{childrenOf(tree, null).map((n, i) => entry(n, String(i + 1)))}</ul>
      </nav>
      <article key={node.id}>
        <div className="mb-1 text-xs text-muted-foreground">
          {stateText[node.status]} · {node.id}
        </div>
        <h3 className="mb-4 font-serif text-2xl">{node.label}</h3>
        {node.id === "web" &&
          intake &&
          node.meta?.outputLabel === "检索结果" && (
            <Part title="检索结果">
              {node.message?.text}
              {"\n"}
              {(intake.draft?.resources ?? [])
                .filter((r) => r.origin === "联网检索" || r.origin === "估算")
                .map((r) => `${r.cells.join(" · ")}（${r.origin}）`)
                .join("\n")}
            </Part>
          )}
        {!draft && output && <Part title={output.title}>{output.text}</Part>}
        {draft && (
          <Part
            title={`第 ${draft} 稿 · ${drafting && !output ? "生成中的正文" : "产出正文"}`}
          >
            {output ? (
              <>
                <div className="mb-2 font-mono text-xs">{output.title}</div>
                {output.text}
              </>
            ) : partial ? (
              <div data-live-draft={draft}>{partial}</div>
            ) : (
              info || "该稿暂无已归档正文。"
            )}
          </Part>
        )}
        {node.message?.text && (
          <Part title={node.id === "web" ? "整理阶段联网补充" : "运行记录"}>
            {node.message.text}
          </Part>
        )}
        {typeof outlineSearch === "string" && (
          <Part title="大纲后公开参考检索">{outlineSearch}</Part>
        )}
        {section?.points.length ? (
          <Part title="规划要点">{section.points.join("\n")}</Part>
        ) : null}
        {info && (
          <p role="status">
            {info}{" "}
            {info.includes("失败") && (
              <button onClick={() => setRetry((v) => v + 1)}>重试</button>
            )}
          </p>
        )}
        {records.map((r) => (
          <Part title={r.title} key={r.title}>
            {r.text}
          </Part>
        ))}
        {node.id === "web" && sources}
        {section?.drafts.length ? (
          <Part title="稿次与检查">
            {section.drafts.map((d) => (
              <p key={d.draft}>
                第 {d.draft} 稿 ·{" "}
                {
                  {
                    passed: "通过",
                    returned: "退改",
                    expand: "扩写",
                    released: "按初稿放行",
                  }[d.outcome]
                }{" "}
                {d.problems.join("、")}
              </p>
            ))}
          </Part>
        ) : null}
        {kids.length > 0 && (
          <Part title="子节点">
            {kids.map((k) => (
              <button
                className="block text-left hover:underline"
                key={k.id}
                onClick={() => select(k.id)}
              >
                {k.label} · {stateText[k.status]}
              </button>
            ))}
          </Part>
        )}
        {!info &&
          !records.length &&
          !kids.length &&
          !section &&
          node.id !== "web" && (
            <p className="text-sm text-muted-foreground">
              本节点暂无单独归档的上下文。
            </p>
          )}
      </article>
    </div>
  );
}
