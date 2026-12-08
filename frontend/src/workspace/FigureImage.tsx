import { useEffect, useState } from "react";
import { authStore } from "../auth";

/** 一张配图：带登录令牌取图（<img src> 带不上令牌）；还没生成就显示一句话。点图看原图。 */
export function FigureImage({ runId, slot, refresh }: { runId: string; slot: string; refresh?: unknown }) {
  const [url, setUrl] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let active = true;
    let made: string | null = null;
    fetch(`/api/runs/${encodeURIComponent(runId)}/figures/${encodeURIComponent(slot)}`, { headers: authStore.header(), cache: "no-store" })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
      .then((blob) => {
        if (!active) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
        setMissing(false);
      })
      .catch(() => active && setMissing(true));
    return () => {
      active = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [runId, slot, refresh]);
  if (!url) return <p className="mb-4 text-sm text-muted-foreground">{missing ? "这张图还没生成。" : "正在取图…"}</p>;
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className="mb-5 block overflow-hidden rounded-lg border border-border bg-white/[0.02]" aria-label="看原图">
        <img src={url} alt="" className="max-h-72 w-auto" />
      </button>
      {open && (
        <div role="dialog" aria-label="原图" onClick={() => setOpen(false)} onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
          className="fixed inset-0 z-50 flex cursor-zoom-out items-center justify-center bg-black/80 p-8">
          <img src={url} alt="" className="max-h-full max-w-full rounded-md" />
        </div>
      )}
    </>
  );
}
