import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { api } from "../api";
import { useAuth } from "../auth";

type Block =
  | { kind: "heading"; level: number; text: string }
  | { kind: "table"; rows: string[][] }
  | { kind: "list"; items: string[] }
  | { kind: "text"; text: string };

const cells = (line: string) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isRule = (line: string) => /^\|?\s*:?-{2,}/.test(line.trim());

/** 诊断报告是后端写的简单 Markdown：标题、段落、列表、表格，逐行拆成块（不拼 HTML）。 */
export function parseReport(markdown: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of markdown.split("\n")) {
    const line = raw.trimEnd();
    const last = blocks[blocks.length - 1];
    if (!line.trim()) continue;
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) blocks.push({ kind: "heading", level: heading[1]?.length ?? 1, text: heading[2] ?? "" });
    else if (line.trimStart().startsWith("|")) {
      if (isRule(line)) continue;
      if (last?.kind === "table") last.rows.push(cells(line));
      else blocks.push({ kind: "table", rows: [cells(line)] });
    } else if (/^\s*[-*]\s+/.test(line)) {
      const item = line.replace(/^\s*[-*]\s+/, "");
      if (last?.kind === "list") last.items.push(item);
      else blocks.push({ kind: "list", items: [item] });
    } else blocks.push({ kind: "text", text: line });
  }
  return blocks;
}

function Report({ blocks }: { blocks: Block[] }) {
  return (
    <div className="space-y-3 text-sm leading-6">
      {blocks.map((b, i) => {
        if (b.kind === "heading")
          return b.level === 1 ? null : <h4 key={i} className="pt-3 font-medium text-foreground">{b.text}</h4>;
        if (b.kind === "list")
          return <ul key={i} className="list-disc space-y-1 pl-5 text-muted-foreground">{b.items.map((t, j) => <li key={j}>{t}</li>)}</ul>;
        if (b.kind === "text") return <p key={i} className="text-muted-foreground">{b.text}</p>;
        const [head = [], ...rows] = b.rows;
        return (
          <div key={i} className="overflow-x-auto rounded-md border border-border">
            <table className="w-full text-xs">
              <thead className="bg-white/[0.03] text-muted-foreground">
                <tr>{head.map((c, j) => <th key={j} className="px-3 py-2 text-left font-medium whitespace-nowrap">{c}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((r, j) => (
                  <tr key={j} className="border-t border-border">
                    {r.map((c, k) => <td key={k} className="px-3 py-2 align-top tabular-nums">{c}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        );
      })}
    </div>
  );
}

/**
 * 运行诊断（只给管理员）：这轮写了几稿、为什么退改、篇幅和目标差多少。
 * 默认收起，点开才去取报告。
 */
export function RunDiagnosis({ runId }: { runId: string }) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [state, setState] = useState<{ blocks?: Block[]; error?: string } | null>(null);
  if (user?.role !== "admin") return null;
  const toggle = () => {
    setOpen((o) => !o);
    if (state) return;
    setState({});
    api.diagnosis(runId)
      .then((r) => setState({ blocks: parseReport(r.markdown) }))
      .catch((e) => setState({ error: e instanceof Error ? e.message : String(e) }));
  };
  return (
    <section className="mt-8 border-t border-border pt-6">
      <button type="button" onClick={toggle} aria-expanded={open}
        className="flex items-center gap-2 text-sm font-medium transition-colors hover:text-primary">
        <ChevronRight className={`size-4 transition-transform motion-reduce:transition-none ${open ? "rotate-90" : ""}`} />
        运行诊断
        <span className="font-normal text-muted-foreground">稿次、退改原因、篇幅对照（仅管理员可见）</span>
      </button>
      {open && (
        <div className="mt-4 max-w-4xl">
          {state?.error ? <p className="text-sm text-muted-foreground">{state.error}</p>
            : state?.blocks ? <Report blocks={state.blocks} />
            : <p className="text-sm text-muted-foreground">正在读取…</p>}
        </div>
      )}
    </section>
  );
}
