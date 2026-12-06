import { useEffect, useState } from "react";

/** 打字机：逐字打出，结尾一个闪烁的光标块。读屏直接读全文；减少动态效果时直接显示全文。 */
export function Typewriter({ text, speed = 85, delay = 250, onDone }: { text: string; speed?: number; delay?: number; onDone?: () => void }) {
  const still = typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const [count, setCount] = useState(still ? text.length : 0);
  useEffect(() => {
    if (still) {
      onDone?.();
      return;
    }
    setCount(0);
    let i = 0;
    let timer = window.setTimeout(function tick() {
      i += 1;
      setCount(i);
      if (i < text.length) timer = window.setTimeout(tick, speed + Math.random() * 40);
      else onDone?.();
    }, delay);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return (
    <span aria-label={text}>
      <span aria-hidden>{text.slice(0, count)}</span>
      <span aria-hidden className="fx-caret" />
    </span>
  );
}
