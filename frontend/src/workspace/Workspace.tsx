import { PanelLeftClose, PanelLeftOpen, Plus, Search } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { api } from "../api";
import { Composer } from "./Composer";
import { groupTasks, mergeTasks, type Task, type Tone } from "./tasks";
import { TaskView } from "./TaskView";

const DOT: Record<Tone, string> = {
  live: "bg-primary animate-pulse motion-reduce:animate-none",
  ok: "bg-success",
  warn: "bg-warning",
  error: "bg-destructive",
  idle: "bg-muted-foreground/50",
};

function time(iso: string): string {
  const d = new Date(iso);
  const today = d.toDateString() === new Date().toDateString();
  return today
    ? d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
    : d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}

function Sidebar({ tasks, current, collapsed, toggle }: { tasks: Task[]; current: string | null; collapsed: boolean; toggle: () => void }) {
  const [query, setQuery] = useState("");
  if (collapsed) {
    return (
      <aside className="flex w-14 shrink-0 flex-col items-center gap-3 border-r border-border py-4">
        <button type="button" onClick={toggle} aria-label="展开任务栏" className="rounded-md p-2 text-muted-foreground hover:text-foreground">
          <PanelLeftOpen className="size-4" />
        </button>
        <a href="#/" aria-label="新建任务" className="rounded-md border border-border p-2 text-muted-foreground transition-colors hover:border-foreground/40 hover:text-foreground">
          <Plus className="size-4" />
        </a>
      </aside>
    );
  }
  return (
    <aside className="flex w-[272px] shrink-0 flex-col border-r border-border">
      <div className="flex items-center justify-between px-4 pt-4 pb-3">
        <span className="font-serif text-[15px] font-semibold">售前方案工作台</span>
        <button type="button" onClick={toggle} aria-label="收起任务栏" className="rounded-md p-1.5 text-muted-foreground hover:text-foreground">
          <PanelLeftClose className="size-4" />
        </button>
      </div>
      <div className="space-y-2.5 px-3">
        <a href="#/" className={cn("flex items-center justify-center gap-2 rounded-md border border-border py-2 text-sm transition-colors hover:border-foreground/40", current === null && "border-foreground/40 bg-accent")}>
          <Plus className="size-4" /> 新建任务
        </a>
        <label className="flex items-center gap-2 rounded-md border border-border px-2.5 py-1.5 text-sm text-muted-foreground focus-within:border-foreground/30">
          <Search className="size-3.5 shrink-0" />
          <span className="sr-only">搜索任务</span>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索任务" className="w-full border-0 bg-transparent p-0 text-foreground outline-none placeholder:text-muted-foreground" />
        </label>
      </div>
      <nav className="mt-3 min-h-0 flex-1 overflow-y-auto px-2 pb-4" aria-label="任务">
        {groupTasks(tasks, query).map((group) => (
          <div key={group.title} className="mt-3 first:mt-0">
            <div className="px-2 pb-1.5 text-xs text-muted-foreground">{group.title}</div>
            <ul>
              {group.tasks.map((t) => (
                <li key={t.id}>
                  <a
                    href={`#/tasks/${t.id}`}
                    aria-current={current === t.id ? "page" : undefined}
                    className={cn("flex items-center gap-2.5 rounded-md px-2 py-2 transition-colors hover:bg-accent/60", current === t.id && "bg-accent")}
                  >
                    <span className={cn("size-1.5 shrink-0 rounded-full", DOT[t.tone])} aria-hidden />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">{t.name}</span>
                      <span className="block text-xs text-muted-foreground">{t.label}</span>
                    </span>
                    <span className="shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums">{time(t.created)}</span>
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ))}
        {tasks.length === 0 && <p className="px-2 py-4 text-sm text-muted-foreground">还没有任务。</p>}
      </nav>
    </aside>
  );
}

/** 新建任务：输入框放大放在中间。发送 → 建整理单 → 开始整理 → 打开这个任务。 */
function NewTask({ onCreated }: { onCreated: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = async (text: string, files: File[]) => {
    setBusy(true);
    setError(null);
    try {
      const intake = await api.createIntake(text, files);
      await api.startDraft(intake.id, "doubao");
      onCreated();
      window.location.hash = `#/tasks/${intake.id}`;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  return (
    <div className="flex h-full items-center justify-center px-8">
      <div className="w-full max-w-2xl">
        <h1 className="font-serif text-3xl font-semibold">要写一份什么方案？</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          粘贴客户交底，或者把 Word、PPT、Excel、Markdown 资料作为附件发过来。先整理资料、等你确认，再开写。
        </p>
        <div className="mt-6">
          <Composer large busy={busy} onSend={send} />
        </div>
        {error && <p className="mt-3 text-sm text-destructive">没有发出去：{error}</p>}
      </div>
    </div>
  );
}

/** 任务工作台（按用户手绘原型）：左栏任务列表，右侧任务名、三个标签、底部输入区和产出行。 */
export function Workspace({ taskId }: { taskId: string | null }) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [collapsed, setCollapsed] = useState(false);
  const load = useCallback(() => {
    Promise.all([api.runs(), api.intakes()]).then(([runs, intakes]) => setTasks(mergeTasks(runs, intakes))).catch(() => {});
  }, []);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 5000);
    return () => window.clearInterval(timer);
  }, [load]);

  return (
    <TooltipProvider>
      <div className="dark flex h-screen bg-background font-sans text-foreground antialiased">
        <Sidebar tasks={tasks} current={taskId} collapsed={collapsed} toggle={() => setCollapsed(!collapsed)} />
        <main className="min-w-0 flex-1">{taskId ? <TaskView id={taskId} /> : <NewTask onCreated={load} />}</main>
      </div>
    </TooltipProvider>
  );
}
