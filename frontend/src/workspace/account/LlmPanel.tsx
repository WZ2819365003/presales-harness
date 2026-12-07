import { ChevronLeft, LoaderCircle, RefreshCw, Settings2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { cn } from "@/lib/utils";
import { auth, type Keys, type ProbeResult, type Purpose } from "../../api";
import { KeysPanel } from "./KeysPanel";
import { Notice, SECONDARY } from "./ui";

const GROUPS: { purpose: Purpose; title: string; hint: string }[] = [
  { purpose: "writer", title: "文字 API Key", hint: "整理需求、写章节、质检" },
  { purpose: "image", title: "图片 API Key", hint: "方案配图" },
];

type Check = ProbeResult | "checking";

function host(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** LLM 配置：先看两组能不能用（绿 / 红），点“配置”进入地址、Key、模型的编辑页。 */
export function LlmPanel() {
  const [view, setView] = useState<"overview" | "edit">("overview");
  const [keys, setKeys] = useState<Keys | null>(null);
  const [checks, setChecks] = useState<Record<Purpose, Check>>({ writer: "checking", image: "checking" });
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setError("");
    setChecks({ writer: "checking", image: "checking" });
    try {
      setKeys(await auth.keys());
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取配置失败。");
      return;
    }
    const probe = (p: Purpose) =>
      auth.testKeys(p, {}).catch((e: Error): ProbeResult => ({ ok: false, message: e.message, ms: 0 }));
    const [writer, image] = await Promise.all([probe("writer"), probe("image")]);
    setChecks({ writer, image });
  }, []);

  useEffect(() => {
    if (view === "overview") void refresh();
  }, [view, refresh]);

  if (view === "edit")
    return (
      <div className="space-y-4">
        <button type="button" onClick={() => setView("overview")} className="inline-flex items-center gap-1 text-[13px] text-muted-foreground transition-colors hover:text-foreground">
          <ChevronLeft className="size-4" /> 返回 LLM 配置
        </button>
        <KeysPanel />
      </div>
    );

  const states = GROUPS.map((g) => checks[g.purpose]);
  const checking = states.includes("checking");
  const broken = states.filter((c) => c !== "checking" && !c.ok).length;
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3">
        <Dot state={checking ? "checking" : broken ? "bad" : "good"} big />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium">{checking ? "正在检测……" : broken ? `有 ${broken} 组不可用` : "全部可用"}</p>
          <p className="text-[12px] text-muted-foreground">打开时自动检测一次：文字发 1 个字的对话，图片只校验不出图，几乎不花钱。</p>
        </div>
        <button type="button" onClick={() => void refresh()} disabled={checking} className={SECONDARY}>
          <RefreshCw className={cn("size-4", checking && "animate-spin")} /> 重新检测
        </button>
      </div>
      {error && <Notice ok={false}>{error}</Notice>}
      <ul className="space-y-2.5">
        {GROUPS.map((g) => {
          const check = checks[g.purpose];
          const status = keys?.[g.purpose];
          const state = check === "checking" ? "checking" : check.ok ? "good" : "bad";
          return (
            <li
              key={g.purpose}
              className={cn(
                "flex items-start gap-3 rounded-lg border p-3.5 transition-colors",
                state === "good" && "border-success/30 bg-success/[0.04]",
                state === "bad" && "border-destructive/35 bg-destructive/[0.05]",
                state === "checking" && "border-white/[0.08] bg-white/[0.02]",
              )}
            >
              <Dot state={state} />
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="text-sm font-medium">{g.title}</span>
                  <span className="text-[12px] text-muted-foreground">{g.hint}</span>
                </div>
                {status && (
                  <p className="mt-0.5 truncate font-mono text-[12px] text-muted-foreground">
                    {status.model.value || status.model.default} · {host(status.base_url.value)}
                    {status.key.tail ? ` · ····${status.key.tail}` : " · 未配置 Key"}
                  </p>
                )}
                <p className={cn("mt-1 text-[12px] leading-5", state === "good" ? "text-success" : state === "bad" ? "text-destructive" : "text-muted-foreground")}>
                  {check === "checking" ? "检测中……" : check.ok ? `可用 · ${check.ms} ms` : check.message}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
      <button type="button" onClick={() => setView("edit")} className={SECONDARY}>
        <Settings2 className="size-4" /> 配置
      </button>
    </div>
  );
}

function Dot({ state, big }: { state: "good" | "bad" | "checking"; big?: boolean }) {
  const size = big ? "size-3" : "size-2.5";
  if (state === "checking") return <LoaderCircle className={cn("mt-1 shrink-0 animate-spin text-muted-foreground", big ? "size-4" : "size-3.5")} aria-label="检测中" />;
  return (
    <span
      role="img"
      aria-label={state === "good" ? "可用" : "不可用"}
      className={cn("mt-1.5 shrink-0 rounded-full", size, state === "good" ? "bg-success shadow-[0_0_10px] shadow-success/70" : "bg-destructive shadow-[0_0_10px] shadow-destructive/70")}
    />
  );
}
