import { Check, KeyRound, LoaderCircle, PlugZap, RotateCcw, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { auth, type EndpointIn, type Keys, type ProbeResult, type Purpose } from "../../api";
import { FIELD, Notice, PRIMARY, SECONDARY, SecretInput } from "./ui";

type Form = { key: string; base_url: string; model: string };
const EMPTY: Form = { key: "", base_url: "", model: "" };
const GROUPS: { purpose: Purpose; title: string; hint: string }[] = [
  { purpose: "writer", title: "写作", hint: "文本模型：整理需求、写章节、质检" },
  { purpose: "image", title: "画图", hint: "生图模型：方案配图；没配的项沿用写作" },
];

/** 网页上存的地址和模型（不是网页配置的就当空，输入框里显示灰色默认值）。 */
function stored(keys: Keys, purpose: Purpose): Form {
  const s = keys[purpose];
  return {
    key: "",
    base_url: s.base_url.origin === "网页配置" ? s.base_url.value : "",
    model: s.model.origin === "网页配置" ? s.model.value : "",
  };
}

/** 只交改了的项：key 填了才换；地址、模型和原值不同就交（清空 = 恢复默认）。 */
function changes(form: Form, base: Form): EndpointIn {
  const out: EndpointIn = {};
  if (form.key.trim()) out.key = form.key.trim();
  if (form.base_url.trim() !== base.base_url) out.base_url = form.base_url.trim();
  if (form.model.trim() !== base.model) out.model = form.model.trim();
  return out;
}

export function KeysPanel() {
  const [keys, setKeys] = useState<Keys | null>(null);
  const [forms, setForms] = useState<Record<Purpose, Form>>({ writer: EMPTY, image: EMPTY });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const adopt = (k: Keys) => {
    setKeys(k);
    setForms({ writer: stored(k, "writer"), image: stored(k, "image") });
  };
  useEffect(() => {
    auth.keys().then(adopt, (e: Error) => setMessage({ ok: false, text: e.message }));
  }, []);

  const diff = keys
    ? Object.fromEntries(
        GROUPS.map(({ purpose }) => [purpose, changes(forms[purpose], stored(keys, purpose))] as const).filter(([, d]) => Object.keys(d).length),
      )
    : {};
  const save = async (body: Partial<Record<Purpose, EndpointIn>>, done: string) => {
    setBusy(true);
    setMessage(null);
    try {
      adopt(await auth.saveKeys(body));
      setMessage({ ok: true, text: done });
    } catch (e) {
      setMessage({ ok: false, text: e instanceof Error ? e.message : "保存失败。" });
    } finally {
      setBusy(false);
    }
  };

  if (!keys) return message ? <Notice ok={false}>{message.text}</Notice> : <p className="text-[13px] text-muted-foreground">读取中……</p>;
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void save(diff, "已保存，下一次调用起生效。");
      }}
    >
      {GROUPS.map((g) => (
        <Group
          key={g.purpose}
          {...g}
          status={keys[g.purpose]}
          form={forms[g.purpose]}
          setForm={(f) => setForms({ ...forms, [g.purpose]: f })}
          reset={() => void save({ [g.purpose]: { key: "", base_url: "", model: "" } }, `已恢复${g.title}的默认配置（服务器 .env）。`)}
          busy={busy}
        />
      ))}
      {message && <Notice ok={message.ok}>{message.text}</Notice>}
      <div className="flex items-center gap-3">
        <button type="submit" disabled={busy || Object.keys(diff).length === 0} className={PRIMARY}>
          <KeyRound className="size-4" /> {busy ? "保存中……" : "保存"}
        </button>
        <span className="text-[12px] text-muted-foreground">{Object.keys(diff).length ? "有改动未保存" : "密钥保存后只显示末 4 位"}</span>
      </div>
    </form>
  );
}

function Group({
  purpose,
  title,
  hint,
  status,
  form,
  setForm,
  reset,
  busy,
}: {
  purpose: Purpose;
  title: string;
  hint: string;
  status: Keys[Purpose];
  form: Form;
  setForm: (f: Form) => void;
  reset: () => void;
  busy: boolean;
}) {
  const [probing, setProbing] = useState(false);
  const [result, setResult] = useState<ProbeResult | null>(null);
  const web = [status.key.origin, status.base_url.origin, status.model.origin].includes("网页配置");
  const test = async () => {
    setProbing(true);
    setResult(null);
    try {
      setResult(await auth.testKeys(purpose, { key: form.key.trim() || undefined, base_url: form.base_url.trim() || undefined, model: form.model.trim() || undefined }));
    } catch (e) {
      setResult({ ok: false, message: e instanceof Error ? e.message : "测试失败。", ms: 0 });
    } finally {
      setProbing(false);
    }
  };
  const id = (f: string) => `${purpose}-${f}`;
  const configured = status.key.tail !== "";
  return (
    <section className="rounded-lg border border-white/[0.08] bg-white/[0.02] p-4">
      <header className="mb-3 flex items-start justify-between gap-3">
        <div>
          <h3 className="text-sm font-medium">{title}</h3>
          <p className="text-[12px] text-muted-foreground">{hint}</p>
        </div>
        <span
          className={cn(
            "mt-0.5 shrink-0 rounded-full border px-2 py-0.5 text-[11px]",
            configured ? "border-success/30 text-success" : "border-destructive/30 text-destructive",
          )}
        >
          {configured ? `已配置 · ${status.key.origin}` : "未配置"}
        </span>
      </header>
      <div className="space-y-3">
        <Field id={id("base_url")} label="接口地址（Base URL）" origin={status.base_url.origin}>
          <input id={id("base_url")} className={cn(FIELD, "font-mono text-[13px]")} inputMode="url" spellCheck={false} placeholder={status.base_url.value} value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
        </Field>
        <Field id={id("key")} label="API Key" origin={status.key.tail ? `${status.key.origin} ····${status.key.tail}` : "未配置"}>
          <SecretInput id={id("key")} placeholder={configured ? "已配置，留空不改；粘贴新 key 即替换" : "粘贴 API Key"} value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
        </Field>
        <Field id={id("model")} label="模型" origin={status.model.origin}>
          <input id={id("model")} className={cn(FIELD, "font-mono text-[13px]")} spellCheck={false} placeholder={`留空用默认：${status.model.default}`} value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} />
        </Field>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-2">
        <button type="button" onClick={() => void test()} disabled={probing || (!configured && !form.key.trim())} className={SECONDARY}>
          {probing ? <LoaderCircle className="size-4 animate-spin" /> : <PlugZap className="size-4" />} 测试连接
        </button>
        {web && (
          <button type="button" onClick={reset} disabled={busy} className="inline-flex items-center gap-1.5 text-[12px] text-muted-foreground underline-offset-4 hover:text-foreground hover:underline">
            <RotateCcw className="size-3.5" /> 恢复默认
          </button>
        )}
        {result && (
          <span role={result.ok ? "status" : "alert"} className={cn("min-w-0 basis-full text-[12px] leading-5", result.ok ? "text-success" : "text-destructive")}>
            {result.ok ? <Check className="mr-1 inline size-3.5 align-[-2px]" /> : <X className="mr-1 inline size-3.5 align-[-2px]" />}
            {result.message}
            {result.ok && (
              <span className="text-muted-foreground">
                {" "}
                {result.model} · {result.ms} ms
              </span>
            )}
          </span>
        )}
      </div>
    </section>
  );
}

function Field({ id, label, origin, children }: { id: string; label: string; origin: string; children: ReactNode }) {
  return (
    <div>
      <div className="mb-1.5 flex items-baseline justify-between gap-3 text-[12px]">
        <label htmlFor={id} className="text-foreground/90">
          {label}
        </label>
        <span className="truncate text-muted-foreground">{origin}</span>
      </div>
      {children}
    </div>
  );
}
