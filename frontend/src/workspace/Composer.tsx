import { Paperclip, SendHorizontal, X } from "lucide-react";
import { useRef, useState } from "react";
import { cn } from "@/lib/utils";

const ACCEPT = ".docx,.pptx,.xlsx,.doc,.ppt,.xls,.md,.txt";

/**
 * 输入区：文本 + 附件 + 发送。
 * 新建任务时放在屏幕中间、放大；任务开始后停在底部。已有任务的修改要求第一版之后开放，这时置灰并说明。
 */
export function Composer({
  large,
  disabledNote,
  busy,
  onSend,
}: {
  large?: boolean;
  disabledNote?: string;
  busy?: boolean;
  onSend?: (text: string, files: File[]) => void;
}) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const picker = useRef<HTMLInputElement>(null);
  const disabled = Boolean(disabledNote) || busy;
  const canSend = !disabled && (text.trim().length > 0 || files.length > 0);

  return (
    <div className={cn("rounded-xl border border-border bg-card transition-colors focus-within:border-foreground/30", disabledNote && "opacity-60")}>
      <label className="sr-only" htmlFor="composer-text">客户交底或修改要求</label>
      <textarea
        id="composer-text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={disabled}
        placeholder={disabledNote ?? "粘贴客户交底，写清现状、目标、边界和测算口径；资料可以作为附件一起发。"}
        className={cn(
          "block w-full resize-none border-0 bg-transparent px-4 pt-3.5 text-[15px] leading-7 text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed",
          large ? "min-h-[160px]" : "h-[52px]",
        )}
      />
      {files.length > 0 && (
        <ul className="flex flex-wrap gap-2 px-4 pb-1">
          {files.map((f) => (
            <li key={f.name} className="inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 font-mono text-xs text-muted-foreground">
              {f.name}
              <button type="button" aria-label={`移除 ${f.name}`} onClick={() => setFiles(files.filter((x) => x !== f))} className="text-muted-foreground hover:text-foreground">
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex items-center justify-between gap-3 px-3 pb-3">
        <input ref={picker} type="file" multiple accept={ACCEPT} className="hidden" onChange={(e) => setFiles([...files, ...Array.from(e.target.files ?? [])])} />
        <button
          type="button"
          disabled={disabled}
          onClick={() => picker.current?.click()}
          className="inline-flex items-center gap-1.5 rounded-full border border-border px-3 py-1.5 text-sm text-muted-foreground transition-colors hover:border-foreground/40 hover:text-foreground disabled:cursor-not-allowed"
        >
          <Paperclip className="size-4" /> 附件
        </button>
        <div className="flex items-center gap-3">
          {large && <span className="text-xs text-muted-foreground">发送后开始整理资料，约 0.2 元</span>}
          <button
            type="button"
            disabled={!canSend}
            onClick={() => onSend?.(text.trim(), files)}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            <SendHorizontal className="size-4" /> {busy ? "发送中" : "发送"}
          </button>
        </div>
      </div>
    </div>
  );
}
