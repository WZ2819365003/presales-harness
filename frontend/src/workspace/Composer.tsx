import { SendHorizontal, Upload, X } from "lucide-react";
import { useRef, useState, type DragEvent } from "react";
import { cn } from "@/lib/utils";

const TYPES = [".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls", ".md", ".txt"];

function accepted(file: File): boolean {
  const name = file.name.toLowerCase();
  return TYPES.some((t) => name.endsWith(t));
}

/**
 * 输入区：文本 + 拖进来的附件 + 发送。
 * 附件靠把文件拖到输入区上传；“选择文件”留给不方便拖拽的人（键盘也能用）。
 * 新建任务时放在屏幕中间、放大；已有任务的修改要求第一版之后开放，这时置灰并说明。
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
  const [dragging, setDragging] = useState(false);
  const [rejected, setRejected] = useState<string[]>([]);
  const depth = useRef(0);
  const picker = useRef<HTMLInputElement>(null);
  const disabled = Boolean(disabledNote) || busy;
  const canSend = !disabled && (text.trim().length > 0 || files.length > 0);

  const add = (incoming: File[]) => {
    const ok = incoming.filter(accepted);
    setRejected(incoming.filter((f) => !accepted(f)).map((f) => f.name));
    setFiles((old) => [...old, ...ok.filter((f) => !old.some((o) => o.name === f.name && o.size === f.size))]);
  };

  // 拖进子元素时 dragenter / dragleave 会成对触发，用计数判断是否真的离开了输入区
  const onDragEnter = (e: DragEvent) => {
    if (disabled || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    depth.current += 1;
    setDragging(true);
  };
  const onDragOver = (e: DragEvent) => {
    if (disabled || !e.dataTransfer.types.includes("Files")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };
  const onDragLeave = () => {
    depth.current = Math.max(0, depth.current - 1);
    if (depth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    if (disabled) return;
    e.preventDefault();
    depth.current = 0;
    setDragging(false);
    add(Array.from(e.dataTransfer.files));
  };

  return (
    <div
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
      className={cn(
        "relative rounded-xl border bg-card transition-colors focus-within:border-foreground/30",
        dragging ? "border-primary bg-primary/5" : "border-border",
        disabledNote && "opacity-60",
      )}
    >
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-xl text-sm text-primary">
          <span className="flex items-center gap-2 rounded-md bg-background/90 px-3 py-2">
            <Upload className="size-4" /> 松开即可上传
          </span>
        </div>
      )}
      <label className="sr-only" htmlFor="composer-text">客户交底或修改要求</label>
      <textarea
        id="composer-text"
        value={text}
        onChange={(e) => setText(e.target.value)}
        disabled={disabled}
        placeholder={disabledNote ?? "粘贴客户交底，写清现状、目标、边界和测算口径；资料文件直接拖进这个框。"}
        className={cn(
          "block w-full resize-none border-0 bg-transparent px-4 pt-3.5 text-[15px] leading-7 text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed",
          large ? "min-h-[160px]" : "h-[52px]",
        )}
      />
      {files.length > 0 && (
        <ul className="flex flex-wrap gap-2 px-4 pb-1" aria-label="待上传的附件">
          {files.map((f) => (
            <li key={`${f.name}-${f.size}`} className="inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 font-mono text-xs text-muted-foreground">
              {f.name}
              <button type="button" aria-label={`移除 ${f.name}`} onClick={() => setFiles(files.filter((x) => x !== f))} className="text-muted-foreground hover:text-foreground">
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
      {rejected.length > 0 && (
        <p className="px-4 pb-1 text-xs text-warning">
          没有加入：{rejected.join("、")}。支持 Word、PPT、Excel、Markdown 和纯文本。
        </p>
      )}
      <div className="flex items-center justify-between gap-3 px-4 pb-3">
        <input ref={picker} type="file" multiple accept={TYPES.join(",")} className="hidden" onChange={(e) => add(Array.from(e.target.files ?? []))} />
        <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Upload className="size-3.5" />
          把文件拖到这里，或
          <button type="button" disabled={disabled} onClick={() => picker.current?.click()} className="text-foreground underline-offset-4 hover:underline disabled:cursor-not-allowed">
            选择文件
          </button>
        </span>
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
