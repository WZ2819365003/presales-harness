import { Pause, Play } from "lucide-react";
import { cn } from "@/lib/utils";

export const SPEEDS = [1, 4, 8, 16];

/** 回放控件：播放 / 暂停、倍速、拖动进度。 */
export function Playback({
  playing,
  toggle,
  speed,
  setSpeed,
  t,
  duration,
  seek,
}: {
  playing: boolean;
  toggle: () => void;
  speed: number;
  setSpeed: (s: number) => void;
  t: number;
  duration: number;
  seek: (t: number) => void;
}) {
  return (
    <>
      <button type="button" onClick={toggle} aria-label={playing ? "暂停" : "播放"} className="inline-flex size-9 items-center justify-center rounded-md border border-border transition-colors hover:border-foreground/40">
        {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
      </button>
      <div className="flex rounded-md border border-border p-0.5" role="group" aria-label="回放倍速">
        {SPEEDS.map((s) => (
          <button key={s} type="button" onClick={() => setSpeed(s)} aria-pressed={speed === s} className={cn("rounded px-2.5 py-1 font-mono text-xs tabular-nums transition-colors", speed === s ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}>
            {s}×
          </button>
        ))}
      </div>
      <input type="range" min={0} max={duration} step="any" value={t} onChange={(e) => seek(Number(e.target.value))} aria-label="回放进度" className="w-44 accent-[var(--primary)]" />
    </>
  );
}
