import { Check, ChevronLeft, ChevronRight, LoaderCircle, Lock, PlugZap, Plus, RefreshCw, Save, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { llm, type ConfGroup, type ConfIn, type ConfProbe, type EndpointIn, type LlmConf, type LlmOverview, type ProbeResult, type Purpose } from "../../api";
import { FIELD, Notice, PRIMARY, SECONDARY, SecretInput } from "./ui";

const GROUPS: { purpose: Purpose; title: string; hint: string }[] = [
  { purpose: "writer", title: "文字", hint: "整理需求、写章节、质检" },
  { purpose: "image", title: "图片", hint: "方案配图" },
];
const BLANK: EndpointIn = { base_url: "", key: "", model: "" };

type Check = ConfProbe | "checking" | undefined;
type View = { kind: "list" } | { kind: "default" } | { kind: "edit"; id: string } | { kind: "new" };

const failed = (message: string): ConfProbe => ({ writer: { ok: false, message, ms: 0 }, image: { ok: false, message, ms: 0 } });
const fine = (c: Check) => (c && c !== "checking" ? c.writer.ok && c.image.ok : undefined);
const host = (url: string) => url.replace(/^https?:\/\//, "").split("/")[0] ?? url;

/** LLM 配置：列表里每套一盏灯（文字、图片都通 = 绿），点进去看具体配置；默认配置锁定，个人配置最多 3 套。 */
export function LlmPanel() {
  const [data, setData] = useState<LlmOverview | null>(null);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const [view, setView] = useState<View>({ kind: "list" });
  const [error, setError] = useState("");

  const probe = useCallback(async (key: string) => {
    setChecks((c) => ({ ...c, [key]: "checking" }));
    const result = await llm.test(key).catch((e: Error) => failed(e.message));
    setChecks((c) => ({ ...c, [key]: result }));
  }, []);

  const load = useCallback(async () => {
    setError("");
    try {
      const next = await llm.overview();
      setData(next);
      for (const key of ["default", ...next.mine.map((m) => m.id!)]) void probe(key);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取配置失败。");
    }
  }, [probe]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!data) return error ? <Notice ok={false}>{error}</Notice> : <p className="text-[13px] text-muted-foreground">读取中……</p>;

  const adopt = (next: LlmOverview, show?: View) => {
    setData(next);
    if (show) setView(show);
  };

  if (view.kind === "default")
    return (
      <Detail back={() => setView({ kind: "list" })}>
        <DefaultDetail conf={data.default} check={checks.default} recheck={() => void probe("default")} />
      </Detail>
    );
  if (view.kind === "new" || view.kind === "edit") {
    const conf = view.kind === "edit" ? data.mine.find((m) => m.id === view.id) : undefined;
    return (
      <Detail back={() => setView({ kind: "list" })}>
        <ConfEditor
          key={conf?.id ?? "new"}
          conf={conf}
          active={conf !== undefined && data.active === conf.id}
          onSaved={(next, id) => {
            adopt(next, { kind: "edit", id });
            void probe(id);
          }}
          onDeleted={(next) => adopt(next, { kind: "list" })}
          onActivated={(next) => adopt(next)}
        />
      </Detail>
    );
  }

  const full = data.mine.length >= data.limit;
  return (
    <div className="space-y-4">
      <p className="text-[13px] text-muted-foreground">
        绿灯：文字、图片两组都能用；红灯：有一组不能用。正在用的那套会用于你接下来发起的任务。
      </p>
      {error && <Notice ok={false}>{error}</Notice>}
      <ul className="space-y-2.5">
        <ConfRow conf={data.default} check={checks.default} active={data.active === null} open={() => setView({ kind: "default" })}
          activate={() => void llm.activate(null).then((next) => adopt(next), (e: Error) => setError(e.message))} />
        {data.mine.map((m) => (
          <ConfRow key={m.id} conf={m} check={checks[m.id!]} active={data.active === m.id} open={() => setView({ kind: "edit", id: m.id! })}
            activate={() => {
              setError("");
              void llm.activate(m.id).then((next) => adopt(next), (e: Error) => setError(e.message));
            }}
            switchable={fine(checks[m.id!]) === true} />
        ))}
      </ul>
      <div className="flex items-center gap-3">
        <button type="button" disabled={full} onClick={() => setView({ kind: "new" })} className={SECONDARY}>
          <Plus className="size-4" /> 新建配置
        </button>
        <span className="text-[12px] text-muted-foreground">
          个人配置 {data.mine.length} / {data.limit}{full ? "，已满，先删掉一套再建" : "，只有你自己看得到、用得上"}
        </span>
        <button type="button" onClick={() => void load()} className="ml-auto inline-flex items-center gap-1.5 text-[12px] text-muted-foreground hover:text-foreground">
          <RefreshCw className="size-3.5" /> 重新检测
        </button>
      </div>
    </div>
  );
}

function ConfRow({ conf, check, active, open, activate, switchable = true }: {
  conf: LlmConf; check: Check; active: boolean; open: () => void; activate: () => void; switchable?: boolean;
}) {
  const ok = fine(check);
  const summary = check === "checking" ? "检测中……" : ok === undefined ? "" : ok ? "两组都可用" : problems(check as ConfProbe);
  return (
    <li
      className={cn(
        "group flex items-center gap-3 rounded-lg border p-3.5 transition-colors",
        ok === true && "border-success/30 bg-success/[0.04]",
        ok === false && "border-destructive/35 bg-destructive/[0.05]",
        ok === undefined && "border-white/[0.08] bg-white/[0.02]",
      )}
    >
      <Dot state={check === "checking" || ok === undefined ? "checking" : ok ? "good" : "bad"} />
      <button type="button" onClick={open} className="min-w-0 flex-1 text-left">
        <span className="flex items-center gap-2 text-sm font-medium">
          {conf.name}
          {conf.locked && <Lock className="size-3.5 text-muted-foreground" aria-label="已锁定" />}
        </span>
        <span className="mt-0.5 block truncate font-mono text-[12px] text-muted-foreground">
          {conf.writer.model} · {host(conf.writer.base_url)}
        </span>
        {summary && <span className={cn("mt-0.5 block text-[12px]", ok ? "text-success" : ok === false ? "text-destructive" : "text-muted-foreground")}>{summary}</span>}
      </button>
      {active ? (
        <span className="shrink-0 rounded-full border border-primary/40 px-2 py-0.5 text-[11px] text-primary">使用中</span>
      ) : (
        <button type="button" onClick={activate} disabled={!switchable} title={switchable ? "" : "两组都跑通后才能切换"} className={cn(SECONDARY, "shrink-0 px-2.5 py-1 text-[12px]")}>
          切换到这个
        </button>
      )}
      <button type="button" onClick={open} aria-label={`查看 ${conf.name}`} className="shrink-0 text-muted-foreground hover:text-foreground">
        <ChevronRight className="size-4" />
      </button>
    </li>
  );
}

function problems(check: ConfProbe) {
  return GROUPS.filter((g) => !check[g.purpose].ok).map((g) => `${g.title}不可用：${check[g.purpose].message.replace(/[。.]$/, "")}`).join("；");
}

function Detail({ back, children }: { back: () => void; children: ReactNode }) {
  return (
    <div className="space-y-4">
      <button type="button" onClick={back} className="inline-flex items-center gap-1 text-[13px] text-muted-foreground transition-colors hover:text-foreground">
        <ChevronLeft className="size-4" /> 返回配置列表
      </button>
      {children}
    </div>
  );
}

function DefaultDetail({ conf, check, recheck }: { conf: LlmConf; check: Check; recheck: () => void }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-medium">{conf.name}</h3>
        <span className="inline-flex items-center gap-1 rounded-full border border-white/[0.12] px-2 py-0.5 text-[11px] text-muted-foreground">
          <Lock className="size-3" /> 已锁定
        </span>
      </div>
      <p className="text-[12px] text-muted-foreground">服务器统一配置，网页上谁都不能修改（防止密钥泄露），密钥只显示末 4 位。需要改时由管理员在服务器上修改。</p>
      {GROUPS.map((g) => (
        <section key={g.purpose} className="rounded-lg border border-white/[0.08] bg-white/[0.02] p-4">
          <GroupHeader title={g.title} hint={g.hint} result={check && check !== "checking" ? check[g.purpose] : check} />
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-[13px]">
            <ReadOnly label="接口地址" value={conf[g.purpose].base_url} />
            <ReadOnly label="API Key" value={conf[g.purpose].tail ? `····${conf[g.purpose].tail}` : "未配置"} />
            <ReadOnly label="模型" value={conf[g.purpose].model} />
          </dl>
        </section>
      ))}
      <button type="button" onClick={recheck} disabled={check === "checking"} className={SECONDARY}>
        <RefreshCw className={cn("size-4", check === "checking" && "animate-spin")} /> 重新检测
      </button>
    </div>
  );
}

function ReadOnly({ label, value }: { label: string; value: string }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="truncate font-mono text-[12.5px]">{value}</dd>
    </>
  );
}

function GroupHeader({ title, hint, result }: { title: string; hint: string; result?: ProbeResult | "checking" }) {
  return (
    <header className="mb-3 flex items-start gap-3">
      <Dot state={result === undefined ? "idle" : result === "checking" ? "checking" : result.ok ? "good" : "bad"} />
      <div className="min-w-0 flex-1">
        <h4 className="text-sm font-medium">
          {title} <span className="text-[12px] font-normal text-muted-foreground">{hint}</span>
        </h4>
        {result && result !== "checking" && (
          <p role={result.ok ? "status" : "alert"} className={cn("mt-0.5 text-[12px] leading-5", result.ok ? "text-success" : "text-destructive")}>
            {result.ok ? <Check className="mr-1 inline size-3.5 align-[-2px]" /> : <X className="mr-1 inline size-3.5 align-[-2px]" />}
            {result.message}
            {result.ok && <span className="text-muted-foreground"> {result.model ? `${result.model} · ` : ""}{result.ms} ms</span>}
          </p>
        )}
      </div>
    </header>
  );
}

function initial(conf?: LlmConf): ConfIn {
  if (!conf) return { name: "", writer: BLANK, image: BLANK };
  return {
    name: conf.name,
    writer: { base_url: conf.writer.base_url, key: "", model: conf.writer.model },
    image: { base_url: conf.image.base_url, key: "", model: conf.image.model },
  };
}

function ConfEditor({ conf, active, onSaved, onDeleted, onActivated }: {
  conf?: LlmConf;
  active: boolean;
  onSaved: (next: LlmOverview, id: string) => void;
  onDeleted: (next: LlmOverview) => void;
  onActivated: (next: LlmOverview) => void;
}) {
  const [form, setForm] = useState<ConfIn>(() => initial(conf));
  const [check, setCheck] = useState<Check>(undefined);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const saved = conf?.id ?? null;
  const changed = JSON.stringify(form) !== JSON.stringify(initial(conf));
  const complete = form.writer.base_url.trim() && form.writer.model.trim() && (saved || form.writer.key.trim());

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setMessage(null);
    try {
      await work();
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : "操作失败。" });
    } finally {
      setBusy(false);
    }
  };
  const test = () => {
    setCheck("checking");
    void llm.test(saved, form).then(setCheck, (e: Error) => setCheck(failed(e.message)));
  };
  const save = () =>
    run(async () => {
      const next = saved ? await llm.update(saved, form) : await llm.create(form);
      const id = saved ?? next.created!;
      setForm(initial(next.mine.find((m) => m.id === id)));
      setMessage({ ok: true, text: "已保存。密钥只显示末 4 位。" });
      onSaved(next, id);
    });
  const remove = () => {
    if (!saved || !window.confirm(`删除“${conf!.name}”？删除后不能恢复${active ? "，并切回默认配置" : ""}。`)) return;
    void run(async () => onDeleted(await llm.remove(saved)));
  };
  const activate = () =>
    run(async () => {
      onActivated(await llm.activate(saved));
      setMessage({ ok: true, text: "已切换。之后发起的任务用这套配置。" });
    });

  const ok = fine(check);
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <div className="flex items-center gap-3">
        <h3 className="text-sm font-medium">{saved ? conf!.name : "新建配置"}</h3>
        {active && <span className="rounded-full border border-primary/40 px-2 py-0.5 text-[11px] text-primary">使用中</span>}
      </div>
      {conf?.error && <Notice ok={false}>{conf.error}</Notice>}
      <div>
        <label htmlFor="conf-name" className="mb-1.5 block text-[12px] text-foreground/90">名称</label>
        <input id="conf-name" className={FIELD} maxLength={60} placeholder="比如：我的火山方舟" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      </div>
      {GROUPS.map((g) => (
        <GroupForm
          key={g.purpose}
          purpose={g.purpose}
          title={g.title}
          hint={g.purpose === "image" ? "方案配图；整组留空 = 沿用上面的文字组" : g.hint}
          saved={conf?.[g.purpose]}
          value={form[g.purpose]}
          set={(v) => setForm({ ...form, [g.purpose]: v })}
          result={check && check !== "checking" ? check[g.purpose] : check}
          required={g.purpose === "writer"}
        />
      ))}
      {message && <Notice ok={message.ok}>{message.text}</Notice>}
      <div className="flex flex-wrap items-center gap-3">
        <button type="button" onClick={test} disabled={busy || check === "checking" || !complete} className={SECONDARY}>
          {check === "checking" ? <LoaderCircle className="size-4 animate-spin" /> : <PlugZap className="size-4" />} 测试连接
        </button>
        <button type="submit" disabled={busy || !complete || (saved !== null && !changed)} className={PRIMARY}>
          <Save className="size-4" /> {busy ? "处理中……" : "保存"}
        </button>
        {saved && !active && (
          <button type="button" onClick={() => void activate()} disabled={busy || changed || ok !== true} title={ok === true ? "" : "先测试连接，两组都通过才能切换"} className={SECONDARY}>
            切换到这套
          </button>
        )}
        {saved && (
          <button type="button" onClick={remove} disabled={busy} className="ml-auto inline-flex items-center gap-1.5 text-[12px] text-muted-foreground hover:text-destructive">
            <Trash2 className="size-3.5" /> 删除
          </button>
        )}
      </div>
      {saved && !active && ok !== true && <p className="text-[12px] text-muted-foreground">测试连接两组都通过后，才能切换到这套。</p>}
    </form>
  );
}

function GroupForm({ purpose, title, hint, saved, value, set, result, required }: {
  purpose: Purpose;
  title: string;
  hint: string;
  saved?: ConfGroup;
  value: EndpointIn;
  set: (v: EndpointIn) => void;
  result?: ProbeResult | "checking";
  required: boolean;
}) {
  const id = (f: string) => `${purpose}-${f}`;
  const keyHint = saved?.tail ? `已保存 ····${saved.tail}，留空不改` : purpose === "image" ? "留空沿用文字组的 Key" : "粘贴 API Key";
  return (
    <section className="rounded-lg border border-white/[0.08] bg-white/[0.02] p-4">
      <GroupHeader title={title} hint={hint} result={result} />
      <div className="space-y-3">
        <Field id={id("base_url")} label="接口地址（Base URL）">
          <input id={id("base_url")} className={cn(FIELD, "font-mono text-[13px]")} inputMode="url" spellCheck={false} required={required}
            placeholder={required ? "https://…/v3" : "留空沿用文字组的地址"} value={value.base_url} onChange={(e) => set({ ...value, base_url: e.target.value })} />
        </Field>
        <Field id={id("key")} label="API Key">
          <SecretInput id={id("key")} placeholder={keyHint} value={value.key} onChange={(e) => set({ ...value, key: e.target.value })} />
        </Field>
        <Field id={id("model")} label="模型">
          <input id={id("model")} className={cn(FIELD, "font-mono text-[13px]")} spellCheck={false} required={required}
            placeholder={required ? "比如 doubao-seed-2.1-pro" : "留空用默认画图模型"} value={value.model} onChange={(e) => set({ ...value, model: e.target.value })} />
        </Field>
      </div>
    </section>
  );
}

function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-[12px] text-foreground/90">{label}</label>
      {children}
    </div>
  );
}

function Dot({ state }: { state: "good" | "bad" | "checking" | "idle" }) {
  if (state === "checking") return <LoaderCircle className="mt-0.5 size-3.5 shrink-0 animate-spin text-muted-foreground" aria-label="检测中" />;
  return (
    <span
      role="img"
      aria-label={state === "good" ? "可用" : state === "bad" ? "不可用" : "未检测"}
      className={cn(
        "mt-1 size-2.5 shrink-0 rounded-full",
        state === "good" && "bg-success shadow-[0_0_10px] shadow-success/70",
        state === "bad" && "bg-destructive shadow-[0_0_10px] shadow-destructive/70",
        state === "idle" && "bg-white/20",
      )}
    />
  );
}
