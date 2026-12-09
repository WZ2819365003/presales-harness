import { LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { authStore } from "../auth";
import "./word-preview.css";

/** A4 页面宽度（docx-preview 按 96dpi 排版）加两侧留白，用来算缩放比例。 */
const PAGE_PX = 860;

/** 排好的页面按任务记住最近几份（带文件版本指纹），切回来直接挂上，不重新排版。 */
const KEEP = 3;
const laidOut = new Map<string, { tag: string; pages: HTMLDivElement }>();

function remember(runId: string, tag: string, pages: HTMLDivElement) {
  laidOut.delete(runId);
  laidOut.set(runId, { tag, pages });
  while (laidOut.size > KEEP) laidOut.delete(laidOut.keys().next().value as string);
}

/** 等看板先画完、浏览器空闲时再排版，不跟首屏抢主线程。 */
function whenIdle(run: () => void): () => void {
  if (typeof window.requestIdleCallback === "function") {
    const handle = window.requestIdleCallback(run, { timeout: 2000 });
    return () => window.cancelIdleCallback(handle);
  }
  const timer = setTimeout(run, 300);
  return () => clearTimeout(timer);
}

/**
 * 在网页里直接看交付的 Word：浏览器里把 .docx 排成一页页的纸，文件不出服务器。
 * 正文、标题、表格、图片接近 Word；公式、自动目录可能和 Word 里略有不同。
 */
export function WordPreview({ runId }: { runId: string }) {
  const outer = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<"loading" | "ready" | "error">("loading");
  const [scale, setScale] = useState(1);

  useEffect(() => {
    let stale = false;
    setState("loading");
    const cancel = whenIdle(async () => {
      try {
        // no-cache：每次都向服务器核对版本，文件没变回 304 走浏览器缓存，变了就取新文件
        const response = await fetch(`/api/runs/${encodeURIComponent(runId)}/download`, {
          headers: authStore.header(),
          cache: "no-cache",
        });
        if (!response.ok) throw new Error(String(response.status));
        const tag = response.headers.get("ETag") ?? "";
        const kept = laidOut.get(runId);
        if (stale || !body.current) return;
        if (kept && tag && kept.tag === tag) {
          body.current.replaceChildren(kept.pages);
          remember(runId, tag, kept.pages);
          setState("ready");
          return;
        }
        const [{ renderAsync }, blob] = await Promise.all([import("docx-preview"), response.blob()]);
        if (stale || !body.current) return;
        const pages = document.createElement("div");
        await renderAsync(blob, pages, undefined, {
          className: "wp",
          inWrapper: true,
          breakPages: true,
          renderHeaders: true,
          renderFooters: true,
          ignoreLastRenderedPageBreak: true,
        });
        if (stale || !body.current) return;
        body.current.replaceChildren(pages);
        if (tag) remember(runId, tag, pages);
        setState("ready");
      } catch {
        if (!stale) setState("error");
      }
    });
    return () => {
      stale = true;
      cancel();
    };
  }, [runId]);

  // 窄屏时把整页按比例缩小，不出横向滚动条
  useEffect(() => {
    const el = outer.current;
    if (!el) return;
    // 标签页藏起来时宽度是 0，不按 0 缩放
    const fit = () => { if (el.clientWidth > 0) setScale(Math.min(1, el.clientWidth / PAGE_PX)); };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={outer} className="word-preview" aria-busy={state === "loading"}>
      {state === "loading" && (
        <p className="flex items-center gap-2 px-1 py-6 text-sm text-muted-foreground">
          <LoaderCircle className="size-4 animate-spin" /> 正在排版 Word…
        </p>
      )}
      {state === "error" && (
        <p className="px-1 py-6 text-sm text-muted-foreground">这份 Word 在网页里显示不出来，请点上面的“下载 Word”用 Word 打开。</p>
      )}
      <div ref={body} className="word-preview-pages" style={{ zoom: scale }} hidden={state !== "ready"} />
    </div>
  );
}
