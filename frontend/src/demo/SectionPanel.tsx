import { cn } from "@/lib/utils";
import type { DemoData, ReplayState } from "./replay";

// 上下文槽位的颜色：交底（客户原文 + 已核验事实）用谷蓝，本节事实用绿色，其余用中性灰阶。
const SLOT_COLORS: Record<string, string> = {
  交底: "bg-primary",
  小节事实: "bg-success",
  分工: "bg-foreground/55",
  契约: "bg-foreground/35",
  成稿要求: "bg-foreground/25",
  样板: "bg-foreground/18",
};

const SLOT_NOTES: Record<string, string> = {
  交底: "客户原文 + 本章已核验事实",
  小节事实: "规划分给本节主述的事实",
  分工: "全文分工：本节主述什么、其余只指回",
  契约: "块级契约：表格、图位格式",
};

function Label({ children }: { children: React.ReactNode }) {
  return <div className="mb-2 font-mono text-[11px] tracking-[0.14em] text-muted-foreground uppercase">{children}</div>;
}

export function SectionPanel({ data, state, sectionKey }: { data: DemoData; state: ReplayState; sectionKey: string | null }) {
  const info = sectionKey ? data.sections[sectionKey] : undefined;
  const st = sectionKey ? state.sections[sectionKey] : undefined;
  if (!info || !st) {
    return <div className="p-6 text-sm text-muted-foreground">点击左侧任意小节，查看它拿到的上下文、稿次和正文。</div>;
  }
  const calls = data.calls.filter((c) => c.section === info.key);
  const first = calls[0];
  const slots = first ? Object.entries(first.slots).filter(([name]) => name !== "标题") : [];
  const total = slots.reduce((s, [, v]) => s + v, 0);
  const ended = calls.filter((c) => c.end <= state.t);
  const cache = ended.reduce((s, c) => s + c.tokens.cache_read, 0);
  const input = ended.reduce((s, c) => s + c.tokens.input + c.tokens.cache_read, 0);
  const attempts = info.attempts.filter((a) => calls.some((c) => c.attempt === a.attempt && c.start <= state.t));
  const live = calls.find((c) => c.start <= state.t && state.t < c.end);
  // 只展示定稿正文：写作中的各稿文字没有留存，不拿定稿冒充中间稿
  const shown = st.status === "done" ? info.excerpt : "";

  return (
    <div className="flex flex-col gap-6 p-6">
      <div>
        <div className="font-mono text-[11px] tracking-wider text-muted-foreground">
          小节 {info.key} · 第 {info.key[0]} 章会话
        </div>
        <h2 className="mt-1 font-serif text-2xl leading-tight font-semibold">{info.heading}</h2>
        <div className={cn("mt-1 text-sm", st.status === "done" ? "text-success" : st.status === "idle" ? "text-muted-foreground" : st.status === "active" ? "text-primary" : "text-warning")}>
          {st.note}
        </div>
      </div>

      <section>
        <Label>规划给它的</Label>
        <ul className="space-y-1.5 text-sm leading-6">
          {info.points.map((p) => (
            <li key={p} className="flex gap-2"><span className="mt-2.5 size-1 shrink-0 rounded-full bg-primary" />{p}</li>
          ))}
          {info.points.length === 0 && <li className="text-muted-foreground">没有单独主述的要点，按下列须展开项写</li>}
          {info.expand.map((p) => (
            <li key={p} className="flex gap-2 text-muted-foreground"><span className="mt-2.5 size-1 shrink-0 rounded-full bg-muted-foreground/50" />{p}</li>
          ))}
        </ul>
      </section>

      {first && (
        <section>
          <Label>它拿到的上下文 · {total.toLocaleString()} 字</Label>
          <div className="flex h-2.5 overflow-hidden rounded-full bg-muted">
            {slots.map(([name, chars]) => (
              <div key={name} className={cn("h-full", SLOT_COLORS[name] ?? "bg-foreground/12")} style={{ width: `${(chars / total) * 100}%` }} title={`${name} ${chars} 字`} />
            ))}
          </div>
          <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs">
            {slots
              .sort((a, b) => b[1] - a[1])
              .slice(0, 6)
              .map(([name, chars]) => (
                <div key={name} className="flex items-center gap-2" title={SLOT_NOTES[name]}>
                  <span className={cn("size-2 rounded-sm", SLOT_COLORS[name] ?? "bg-foreground/12")} />
                  <span>{name}</span>
                  <span className="ml-auto font-mono tabular-nums text-muted-foreground">{chars.toLocaleString()}</span>
                </div>
              ))}
          </div>
          <p className="mt-3 text-xs leading-5 text-muted-foreground">
            交底是客户原文加本章已核验事实，每个会话只发一次；同一章的后续稿次直接读缓存。
            {input > 0 && (
              <>
                {" "}本节已用 <span className="font-mono text-foreground">{(input / 1000).toFixed(1)}k</span> token，其中缓存命中{" "}
                <span className="font-mono text-primary">{Math.round((cache / input) * 100)}%</span>。
              </>
            )}
          </p>
        </section>
      )}

      {attempts.length > 0 && (
        <section>
          <Label>稿次</Label>
          <ol className="space-y-3">
            {attempts.map((a) => (
              <li key={a.attempt} className="rounded-md border border-border bg-secondary/40 px-3 py-2.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium">第 {a.attempt} 稿</span>
                  <span className="font-mono tabular-nums text-muted-foreground">
                    {a.han?.toLocaleString() ?? "—"} / {a.target?.toLocaleString() ?? "—"} 字
                  </span>
                </div>
                {a.problems.length > 0 ? (
                  <ul className="mt-1.5 space-y-1 text-xs leading-5 text-warning">
                    {a.problems.slice(0, 3).map((p) => (
                      <li key={p}>{p.length > 70 ? `${p.slice(0, 70)}…` : p}</li>
                    ))}
                  </ul>
                ) : (
                  <div className="mt-1 text-xs text-success">逐节检查通过</div>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}

      {live && (
        <div className="flex items-center gap-2 text-sm text-primary">
          <span className="inline-block h-4 w-px animate-pulse bg-primary motion-reduce:animate-none" />
          模型正在生成第 {live.attempt} 稿{live.continued ? "（续写）" : ""} · 已 {Math.floor(state.t - live.start)} 秒
        </div>
      )}

      {shown && (
        <section>
          <Label>定稿正文（节选）</Label>
          <p className="font-serif text-[15px] leading-7 whitespace-pre-line text-foreground/90">{shown}</p>
        </section>
      )}
    </div>
  );
}
