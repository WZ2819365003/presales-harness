import { ArrowUp, FileText, LockKeyhole, Plus, Upload, X } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from "react";
import { cn } from "@/lib/utils";
import { authStore } from "../auth";

const TYPES = [".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls", ".md", ".txt"];
const MAX_LINES_PX = 240;

function accepted(file: File): boolean {
  const name = file.name.toLowerCase();
  return TYPES.some((t) => name.endsWith(t));
}

function ext(name: string): string {
  return name.slice(name.lastIndexOf(".") + 1).toUpperCase();
}

/**
 * 输入框（参照 Claude Code 的输入区）：一个圆角框，附件以小卡片放在文字上方，
 * 左下“+”加附件，右下发送；Enter 发送、Shift+Enter 换行；文件也可以直接拖到框上。
 * 中文输入法选字时按 Enter 只上屏，不发送。
 */
export function Composer({
  large,
  disabledNote,
  busy,
  locked,
  onSend,
  placeholder,
  approve,
  textOnly,
  maxLength,
}: {
  large?: boolean;
  disabledNote?: string;
  busy?: boolean;
  /** 没登录：输入框锁住，点一下弹登录框。 */
  locked?: boolean;
  onSend?: (text: string, files: File[]) => void;
  placeholder?: string;
  /** 有这个就多一个“不填直接同意”的按钮（大纲确认闸），不收附件。 */
  approve?: { label: string; onClick: () => void };
  /** 只收文字（改稿意见）：没有附件按钮，拖文件进来也不收。 */
  textOnly?: boolean;
  /** 字数上限：超了不让发，并提示。 */
  maxLength?: number;
}) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [dragging, setDragging] = useState(false);
  const [rejected, setRejected] = useState<string[]>([]);
  const depth = useRef(0);
  const picker = useRef<HTMLInputElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  disabledNote = locked ? "登录后才能提交方案，点这里登录" : disabledNote;
  const disabled = Boolean(disabledNote) || busy;
  const tooLong = maxLength !== undefined && text.trim().length > maxLength;
  const canSend = !disabled && !tooLong && (text.trim().length > 0 || (!textOnly && files.length > 0));

  // 随内容长高，超过上限再滚动；宽度变了（首屏布局、侧栏收起）也重新量
  useEffect(() => {
    const el = area.current;
    if (!el) return;
    const fit = () => {
      el.style.height = "auto";
      el.style.height = `${Math.min(el.scrollHeight, MAX_LINES_PX)}px`;
    };
    fit();
    let width = el.clientWidth;
    const observer = new ResizeObserver(() => {
      if (el.clientWidth !== width) {
        width = el.clientWidth;
        fit();
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [text]);

  const add = (incoming: File[]) => {
    setRejected(incoming.filter((f) => !accepted(f)).map((f) => f.name));
    const ok = incoming.filter(accepted);
    setFiles((old) => [...old, ...ok.filter((f) => !old.some((o) => o.name === f.name && o.size === f.size))]);
  };
  const send = () => {
    if (canSend) onSend?.(text.trim(), files);
  };
  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    if (e.nativeEvent.isComposing || e.keyCode === 229) return; // 输入法正在选字
    e.preventDefault();
    send();
  };

  // 拖进子元素时 dragenter / dragleave 会成对触发，用计数判断是否真的离开了输入框
  const hasFiles = (e: DragEvent) => !disabled && e.dataTransfer.types.includes("Files");
  const onDragEnter = (e: DragEvent) => {
    if (textOnly || !hasFiles(e)) return;
    e.preventDefault();
    depth.current += 1;
    setDragging(true);
  };
  const onDragOver = (e: DragEvent) => {
    if (textOnly || !hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };
  const onDragLeave = () => {
    depth.current = Math.max(0, depth.current - 1);
    if (depth.current === 0) setDragging(false);
  };
  const onDrop = (e: DragEvent) => {
    if (disabled || textOnly) return;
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
        "relative rounded-[20px] border shadow-[0_12px_40px_-12px_rgb(0_0_0/0.75)] transition-colors",
        large ? "bg-raised" : "bg-raised/80 backdrop-blur-md",
        dragging ? "border-primary/70" : "border-white/[0.08] focus-within:border-white/[0.16]",
      )}
    >
      {locked && (
        <button
          type="button"
          onClick={authStore.askLogin}
          aria-label="登录后才能输入，点这里登录"
          className="absolute inset-0 z-20 flex cursor-pointer items-start justify-end rounded-[20px] p-3 text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          <LockKeyhole className="size-4" />
        </button>
      )}
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[20px] bg-background/70 text-sm text-primary">
          <span className="flex items-center gap-2"><Upload className="size-4" /> 松开即可加入附件</span>
        </div>
      )}

      {files.length > 0 && (
        <ul className="flex flex-wrap gap-2.5 px-4 pt-4" aria-label="附件">
          {files.map((f) => (
            <li key={`${f.name}-${f.size}`} className="group relative flex h-[68px] w-[150px] flex-col justify-between rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2.5">
              <span className="truncate text-[13px] leading-5" title={f.name}>{f.name}</span>
              <span className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                <FileText className="size-3.5" /> {ext(f.name)} · {Math.max(1, Math.round(f.size / 1024))} KB
              </span>
              <button
                type="button"
                aria-label={`移除 ${f.name}`}
                onClick={() => setFiles(files.filter((x) => x !== f))}
                className="absolute -top-1.5 -right-1.5 flex size-5 items-center justify-center rounded-full border border-white/10 bg-accent text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100 hover:text-foreground"
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex items-end gap-2 px-3 pt-2.5 pb-2.5">
        <input ref={picker} type="file" multiple accept={TYPES.join(",")} className="hidden" onChange={(e) => { add(Array.from(e.target.files ?? [])); e.target.value = ""; }} />
        {!textOnly && <button
          type="button"
          aria-label="添加附件"
          title="添加附件（也可以把文件拖到框里）"
          disabled={disabled || Boolean(approve)}
          onClick={() => picker.current?.click()}
          className="mb-0.5 flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-white/[0.06] hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40"
        >
          <Plus className="size-[18px]" />
        </button>}
        <label className="sr-only" htmlFor="composer-text">客户交底或修改要求</label>
        <textarea
          id="composer-text"
          ref={area}
          rows={large ? 3 : 1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          disabled={disabled}
          placeholder={disabledNote ?? placeholder ?? "粘贴客户交底，或把资料文件拖进来"}
          className="min-h-9 flex-1 resize-none border-0 bg-transparent py-1.5 text-[15px] leading-6 text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed"
        />
        {approve && (
          <button
            type="button"
            disabled={disabled}
            onClick={approve.onClick}
            className="mb-0.5 shrink-0 rounded-full bg-primary px-3.5 py-1.5 text-[13px] font-medium text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {approve.label}
          </button>
        )}
        <button
          type="button"
          aria-label="发送"
          title="发送（Enter），换行用 Shift+Enter"
          disabled={!canSend}
          onClick={send}
          className={cn(
            "mb-0.5 flex size-8 shrink-0 items-center justify-center rounded-full transition-colors",
            canSend ? "bg-foreground text-background hover:bg-foreground/90" : "bg-white/[0.06] text-muted-foreground",
          )}
        >
          <ArrowUp className="size-4" />
        </button>
      </div>

      {tooLong && (
        <div className="px-5 pb-3 text-xs text-warning">最多 {maxLength} 字，现在 {text.trim().length} 字。</div>
      )}
      {(rejected.length > 0 || (large && !disabled)) && (
        <div className="px-5 pb-3 text-xs text-muted-foreground">
          {rejected.length > 0 ? (
            <span className="text-warning">没有加入：{rejected.join("、")}。支持 Word、PPT、Excel、Markdown 和纯文本。</span>
          ) : (
            "Enter 发送，Shift+Enter 换行。发送后先整理资料（约 0.2 元），等你确认再开写。"
          )}
        </div>
      )}
    </div>
  );
}
