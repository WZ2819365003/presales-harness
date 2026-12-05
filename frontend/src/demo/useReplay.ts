import { useCallback, useEffect, useRef, useState } from "react";

const TICK_MS = 50;

/** 回放时钟：按倍速推进到 duration 为止，可暂停、拖动。atEnd：停在终点、不自动播放（看已结束的运行）。 */
export function useReplay(duration: number, initialSpeed = 8, atEnd = false) {
  const [t, setT] = useState(atEnd ? duration : 0);
  const [playing, setPlaying] = useState(!atEnd);
  const [speed, setSpeed] = useState(initialSpeed);
  const last = useRef<number | null>(null);

  useEffect(() => {
    if (!playing) {
      last.current = null;
      return;
    }
    const id = window.setInterval(() => {
      const now = performance.now();
      const dt = last.current === null ? 0 : (now - last.current) / 1000;
      last.current = now;
      setT((value) => {
        const next = Math.min(duration, value + dt * speed);
        if (next >= duration) setPlaying(false);
        return next;
      });
    }, TICK_MS);
    return () => window.clearInterval(id);
  }, [playing, speed, duration]);

  const seek = useCallback((value: number) => setT(Math.max(0, Math.min(duration, value))), [duration]);
  const toggle = useCallback(() => {
    setPlaying((p) => {
      if (!p) setT((value) => (value >= duration ? 0 : value));
      return !p;
    });
  }, [duration]);
  const restart = useCallback(() => {
    setT(0);
    setPlaying(true);
  }, []);

  const pause = useCallback(() => setPlaying(false), []);
  return { t, playing, speed, setSpeed, seek, toggle, restart, pause };
}
