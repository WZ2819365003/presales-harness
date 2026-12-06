import { Check, Copy, Download, Eye, EyeOff } from "lucide-react";
import { useState, type InputHTMLAttributes } from "react";
import { cn } from "@/lib/utils";

export const FIELD =
  "h-10 w-full rounded-md border border-white/[0.09] bg-background/60 px-3 text-sm text-foreground outline-none transition-colors placeholder:text-muted-foreground/60 focus:border-primary/60";
export const PRIMARY =
  "inline-flex h-10 items-center justify-center gap-2 rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:opacity-50";
export const SECONDARY =
  "inline-flex h-9 items-center justify-center gap-2 rounded-md border border-white/[0.1] px-3 text-[13px] text-foreground transition-colors hover:bg-white/[0.06] disabled:opacity-50";
const ICON =
  "flex size-8 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-white/[0.07] hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** 密钥输入框：默认打码，右侧小眼睛切换显示。 */
export function SecretInput({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  const [shown, setShown] = useState(false);
  return (
    <div className="relative">
      <input {...props} type={shown ? "text" : "password"} autoComplete="off" spellCheck={false} className={cn(FIELD, "pr-11 font-mono text-[13px]", className)} />
      <button type="button" onClick={() => setShown(!shown)} aria-label={shown ? "隐藏" : "显示"} className={cn(ICON, "absolute top-1 right-1")}>
        {shown ? <EyeOff className="size-4" /> : <Eye className="size-4" />}
      </button>
    </div>
  );
}

export function CopyButton({ text, label = "复制" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  const copy = () =>
    navigator.clipboard.writeText(text).then(() => {
      setDone(true);
      window.setTimeout(() => setDone(false), 1600);
    });
  return (
    <button type="button" onClick={() => void copy()} aria-label={label} title={label} className={ICON}>
      {done ? <Check className="size-4 text-success" /> : <Copy className="size-4" />}
    </button>
  );
}

export function download(filename: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);
}

/** 一段可复制的命令或配置；file 给了就多一个“下载”按钮。 */
export function Code({ text, shown, file }: { text: string; shown?: string; file?: string }) {
  return (
    <div className="group relative mt-2 rounded-md border border-white/[0.07] bg-background/70">
      <pre className="overflow-x-auto px-3 py-2.5 pr-20 font-mono text-[12px] leading-5 text-foreground/90 whitespace-pre">{shown ?? text}</pre>
      <div className="absolute top-1 right-1 flex">
        {file && (
          <button type="button" onClick={() => download(file, text)} aria-label={`下载 ${file}`} title={`下载 ${file}`} className={ICON}>
            <Download className="size-4" />
          </button>
        )}
        <CopyButton text={text} />
      </div>
    </div>
  );
}

export function Notice({ ok, children }: { ok: boolean; children: string }) {
  return (
    <p role={ok ? "status" : "alert"} className={cn("text-[13px] leading-5", ok ? "text-success" : "text-destructive")}>
      {children}
    </p>
  );
}
