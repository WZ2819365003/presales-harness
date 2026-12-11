import { PanelLeftClose, PanelLeftOpen, Plus, Search } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { BorderBeam } from "@/components/ui/border-beam";
import { TooltipProvider } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { api, ApiError, type Grade, type Intake, type WriteChoice } from "../api";
import { useAuth } from "../auth";
import { AccountCorner } from "./AccountCorner";
import "./effects.css";
import { Galaxy } from "./fx/Galaxy";
import { ParticleField } from "./fx/ParticleField";
import { Typewriter } from "./fx/Typewriter";
import { useSpotlight } from "./fx/useSpotlight";
import { Composer } from "./Composer";
import { groupTasks, mergeTasks, type Task, type Tone } from "./tasks";
import { TaskView, type IntakeLaunch } from "./TaskView";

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
  const { demo } = useAuth();
  if (collapsed) {
    return (
      <aside className="fx-over fx-glass flex w-14 shrink-0 flex-col items-center gap-2 border-r border-white/[0.06] bg-sidebar py-4">
        <button type="button" onClick={toggle} aria-label="展开任务栏" title="展开任务栏" className="flex size-9 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground">
          <PanelLeftOpen className="size-4" />
        </button>
        <a href="#/" aria-label={demo ? "演示首页" : "新建任务"} title={demo ? "演示首页" : "新建任务"} className="flex size-9 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground">
          <Plus className="size-4" />
        </a>
        <div className="mt-auto w-full"><AccountCorner collapsed /></div>
      </aside>
    );
  }
  return (
    <aside className="fx-over fx-glass flex w-[268px] shrink-0 flex-col border-r border-white/[0.06] bg-sidebar">
      <div className="flex h-14 items-center justify-between px-4">
        <span className="font-serif text-[15px] font-semibold tracking-wide">售前方案工作台</span>
        <button type="button" onClick={toggle} aria-label="收起任务栏" title="收起任务栏" className="flex size-8 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground">
          <PanelLeftClose className="size-4" />
        </button>
      </div>
      <div className="space-y-1.5 px-3">
        <a
          href="#/"
          className={cn(
            "flex h-9 items-center gap-2.5 rounded-lg px-3 text-sm transition-colors hover:bg-white/[0.06]",
            current === null ? "bg-white/[0.07] text-foreground" : "text-foreground/90",
          )}
        >
          <Plus className="size-4 text-muted-foreground" /> {demo ? "演示首页" : "新建任务"}
        </a>
        <label className="flex h-9 items-center gap-2.5 rounded-lg px-3 text-sm text-muted-foreground transition-colors focus-within:bg-white/[0.05] hover:bg-white/[0.04]">
          <Search className="size-4 shrink-0" />
          <span className="sr-only">搜索任务</span>
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索任务" className="w-full border-0 bg-transparent p-0 text-foreground outline-none placeholder:text-muted-foreground" />
        </label>
      </div>
      <nav className="mt-2 min-h-0 flex-1 overflow-y-auto px-3 pb-4" aria-label="任务">
        {groupTasks(tasks, query).map((group) => (
          <div key={group.title} className="mt-4">
            <div className="px-3 pb-1 text-[11px] text-muted-foreground">{group.title}</div>
            <ul className="space-y-0.5">
              {group.tasks.map((t) => (
                <li key={t.id}>
                  <TaskLink t={t} current={current} />
                </li>
              ))}
            </ul>
          </div>
        ))}
        {tasks.length === 0 && <p className="px-3 py-4 text-sm text-muted-foreground">还没有任务。</p>}
      </nav>
      <AccountCorner collapsed={false} />
    </aside>
  );
}

const GRADES: { value: Grade; label: string; hint: string }[] = [
  { value: "auto", label: "Auto", hint: "按资料、受众、阶段和用途自动选，判断不了用中版" },
  { value: "简版", label: "简版", hint: "给领导决策：值不值、做什么、花多少、赚多少" },
  { value: "中版", label: "中版", hint: "推进沟通：怎么做、分几步、客户配合什么" },
  { value: "详版", label: "详版", hint: "技术交流：为什么这么做、依据是什么、能否落地" },
];

/** 档位和“写之前先确认大纲”开关。 */
function WriteOptions({ value, onChange }: { value: WriteChoice; onChange: (v: WriteChoice) => void }) {
  const current = GRADES.find((g) => g.value === value.tier);
  return (
    <div className="fx-reveal mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px]">
      <div role="radiogroup" aria-label="档位" className="flex rounded-full border border-white/[0.08] bg-white/[0.03] p-0.5">
        {GRADES.map((g) => (
          <button
            key={g.value}
            type="button"
            role="radio"
            aria-checked={value.tier === g.value}
            title={g.hint}
            onClick={() => onChange({ ...value, tier: g.value })}
            className={cn(
              "rounded-full px-3 py-1 transition-colors",
              value.tier === g.value ? "bg-white/[0.12] text-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {g.label}
          </button>
        ))}
      </div>
      <label className="flex cursor-pointer items-center gap-2 text-muted-foreground hover:text-foreground">
        <input
          type="checkbox"
          checked={value.outline_gate}
          onChange={(e) => onChange({ ...value, outline_gate: e.target.checked })}
          className="size-3.5 accent-[var(--primary)]"
        />
        写之前先让我确认大纲
      </label>
      {current && <span className="basis-full text-xs text-muted-foreground">{current.hint}</span>}
    </div>
  );
}

function Contact() {
  return <p className="mt-6 text-sm text-muted-foreground">
    演示反馈与合作：<a className="underline hover:text-foreground" href="mailto:zhuowang541@gmail.com">zhuowang541@gmail.com</a>
  </p>;
}

/** 新建任务：输入框放大放在中间。发送 → 建整理单 → 开始整理 → 打开这个任务。 */
function NewTask({ onCreated }: { onCreated: (intake: Intake, choice: WriteChoice) => void }) {
  const { user, demo, ready } = useAuth();
  const [choice, setChoice] = useState<WriteChoice>({ tier: "中版", outline_gate: false });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const send = async (text: string, files: File[]) => {
    setBusy(true);
    setError(null);
    setHint(null);
    try {
      const intake = await api.createIntake(text, files);
      onCreated(intake, choice);
    } catch (e) {
      // 422 = 输入把关没通过（闲聊、太短）：只提示，内容留在输入框里改
      if (e instanceof ApiError && e.status === 422) setHint(e.message);
      else setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  };
  if (!ready) return null;
  if (demo) return (
    <div className="fx-stage flex h-full items-center justify-center px-8">
      <div className="relative max-w-xl">
        <h1 className="font-serif text-3xl font-semibold">售前方案工作台 · 公开演示</h1>
        <p className="mt-3 text-sm leading-6 text-muted-foreground">
          从左侧打开示例，查看写作过程、回放和 Word 成稿。此页面只读，不接收登录凭据或真实客户资料。
        </p>
        <Contact />
      </div>
    </div>
  );
  return (
    <div className="fx-stage flex h-full items-center justify-center px-8">
      <ParticleField className="fx-particles" color="200, 225, 255" max={60} />
      <div className="relative w-full max-w-2xl">
        <h1 className="fx-title-glow font-serif text-3xl font-semibold">
          <Typewriter text="要写一份什么方案？" />
        </h1>
        <p className="fx-reveal mt-2 text-sm leading-6 text-muted-foreground">
          粘贴客户交底，或者把 Word、PPT、Excel、Markdown 资料作为附件发过来。整理完资料直接写出初稿，先把逻辑理清楚；数字和细节在后续修改中再校准。
        </p>
        <div className="mt-6">
          <div className={cn("fx-composer fx-reveal relative rounded-[20px]", user && "fx-composer-on")}>
            <Composer large busy={busy} onSend={send} locked={!user} />
            {user && !busy && (
              <>
                <BorderBeam size={120} duration={7} borderWidth={1.5} colorFrom="#5bc0eb" colorTo="#e8f7ff" className="motion-reduce:hidden" />
                <BorderBeam size={120} duration={7} delay={3.5} borderWidth={1.5} colorFrom="#4fb286" colorTo="#5bc0eb" className="motion-reduce:hidden" />
              </>
            )}
          </div>
        </div>
        {user && <WriteOptions value={choice} onChange={setChoice} />}
        {hint && (
          <p role="status" className="mt-3 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm leading-6 text-warning">
            {hint}
          </p>
        )}
        {error && <p className="mt-3 text-sm text-destructive">没有发出去：{error}</p>}
        <Contact />
      </div>
    </div>
  );
}

/** 任务工作台（按用户手绘原型）：左栏任务列表，右侧任务名、三个标签、底部输入区和产出行。 */
export function Workspace({ taskId, replay }: { taskId: string | null; replay?: boolean }) {
  useSpotlight();
  const [launch, setLaunch] = useState<IntakeLaunch | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [collapsed, setCollapsed] = useState(() => window.matchMedia("(max-width: 639px)").matches);
  const load = useCallback(() => {
    Promise.all([api.runs(), api.intakes()]).then(([runs, intakes]) => setTasks(mergeTasks(runs, intakes))).catch(() => {});
  }, []);
  // 登录、退出后能看到的任务不同：立刻刷新一次
  const viewer = useAuth().user?.username;
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 5000);
    return () => window.clearInterval(timer);
  }, [load, viewer]);

  function openIntake(intake: Intake, choice: WriteChoice) {
    setLaunch({ intake, pending: true });
    window.location.hash = `#/tasks/${intake.id}`;
    load();
    const settle = (error?: string) =>
      setLaunch((current) => current?.intake.id === intake.id ? { intake, pending: false, error } : current);
    api.startDraft(intake.id, "doubao", undefined, true, choice)
      .then(() => settle(), (e: Error) => settle(e.message));
  }

  return (
    <TooltipProvider>
      <div className="dark relative flex h-screen bg-background font-sans text-foreground antialiased">
        <Galaxy />
        <Sidebar tasks={tasks} current={taskId} collapsed={collapsed} toggle={() => setCollapsed(!collapsed)} />
        <main className="fx-over min-w-0 flex-1">{taskId ? <TaskView id={taskId} replay={replay} launch={launch?.intake.id === taskId ? launch : null} /> : <NewTask onCreated={openIntake} />}</main>
      </div>
    </TooltipProvider>
  );
}

/** 侧栏一条任务；改过稿的方案只占一条，点开是最新一版。 */
function TaskLink({ t, current }: { t: Task; current: string | null }) {
  const here = current === t.id || (current !== null && !!t.members?.includes(current));
  return (
    <a
      href={`#/tasks/${t.id}`}
      title={t.name}
      aria-current={here ? "page" : undefined}
      className={cn("fx-spot fx-task block rounded-lg px-3 py-2 transition-colors hover:bg-white/[0.04]", here && "bg-white/[0.07]")}
      data-tone={t.tone}
    >
      <span className="flex items-center gap-2">
        <span className={cn("size-1.5 shrink-0 rounded-full", DOT[t.tone])} aria-hidden />
        <span className="truncate text-[13px] leading-5">{t.name}</span>
      </span>
      <span className="mt-0.5 flex items-center gap-1.5 pl-3.5 text-[11px] text-muted-foreground">
        <span>{t.label}</span>
        <span aria-hidden>·</span>
        <span className="tabular-nums">{time(t.created)}</span>
        <span className="ml-auto truncate font-mono text-muted-foreground/70">{t.tag}</span>
      </span>
    </a>
  );
}
