import { LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { authStore } from "../auth";
import "./word-preview.css";

/** A4 页面宽度（docx-preview 按 96dpi 排版）加两侧留白，用来算缩放比例。 */
const PAGE_PX = 860;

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
    (async () => {
      try {
        const [{ renderAsync }, response] = await Promise.all([
          import("docx-preview"),
          fetch(`/api/runs/${encodeURIComponent(runId)}/download`, { headers: authStore.header(), cache: "no-store" }),
        ]);
        if (!response.ok) throw new Error(String(response.status));
        const blob = await response.blob();
        if (stale || !body.current) return;
        body.current.replaceChildren();
        await renderAsync(blob, body.current, undefined, {
          className: "wp",
          inWrapper: true,
          breakPages: true,
          renderHeaders: true,
          renderFooters: true,
          ignoreLastRenderedPageBreak: true,
        });
        if (!stale) setState("ready");
      } catch {
        if (!stale) setState("error");
      }
    })();
    return () => {
      stale = true;
    };
  }, [runId]);

  // 窄屏时把整页按比例缩小，不出横向滚动条
  useEffect(() => {
    const el = outer.current;
    if (!el) return;
    const fit = () => setScale(Math.min(1, el.clientWidth / PAGE_PX));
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
