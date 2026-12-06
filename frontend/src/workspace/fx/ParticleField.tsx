import { useEffect, useRef } from "react";

type Particle = { x: number; y: number; vx: number; vy: number; r: number };

/**
 * 粒子网络背景：光点缓慢漂移，彼此靠近时连线；鼠标附近的光点会被轻轻推开并连向光标。
 * 页面隐藏时暂停；系统开了“减少动态效果”只画一帧静态图。
 */
export function ParticleField({
  density = 0.00009,
  max = 110,
  link = 132,
  color = "91, 192, 235",
  className,
}: {
  /** 每平方像素多少个光点 */
  density?: number;
  max?: number;
  /** 多近才连线（px） */
  link?: number;
  /** RGB，不带 alpha */
  color?: string;
  className?: string;
}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0;
    let h = 0;
    let parts: Particle[] = [];
    let frame = 0;
    const mouse = { x: -9999, y: -9999 };

    const seed = () => {
      const n = Math.min(max, Math.round(w * h * density));
      parts = Array.from({ length: n }, () => ({
        x: Math.random() * w,
        y: Math.random() * h,
        vx: (Math.random() - 0.5) * 0.28,
        vy: (Math.random() - 0.5) * 0.28,
        r: Math.random() * 1.4 + 0.5,
      }));
    };
    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = rect.width;
      h = rect.height;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seed();
      if (still) draw();
    };
    const draw = () => {
      ctx.clearRect(0, 0, w, h);
      for (const p of parts) {
        if (!still) {
          const dx = p.x - mouse.x;
          const dy = p.y - mouse.y;
          const d2 = dx * dx + dy * dy;
          if (d2 < 120 * 120 && d2 > 1) {
            const f = (1 - Math.sqrt(d2) / 120) * 0.6;
            p.vx += (dx / Math.sqrt(d2)) * f * 0.05;
            p.vy += (dy / Math.sqrt(d2)) * f * 0.05;
          }
          p.vx *= 0.985;
          p.vy *= 0.985;
          // 保持一点自漂，不会停住
          if (Math.abs(p.vx) + Math.abs(p.vy) < 0.12) {
            p.vx += (Math.random() - 0.5) * 0.04;
            p.vy += (Math.random() - 0.5) * 0.04;
          }
          p.x += p.vx;
          p.y += p.vy;
          if (p.x < -10) p.x = w + 10;
          if (p.x > w + 10) p.x = -10;
          if (p.y < -10) p.y = h + 10;
          if (p.y > h + 10) p.y = -10;
        }
      }
      for (let i = 0; i < parts.length; i++) {
        const a = parts[i]!;
        for (let j = i + 1; j < parts.length; j++) {
          const b = parts[j]!;
          const d = Math.hypot(a.x - b.x, a.y - b.y);
          if (d < link) {
            ctx.strokeStyle = `rgba(${color}, ${(1 - d / link) * 0.32})`;
            ctx.lineWidth = 0.6;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.stroke();
          }
        }
        const md = Math.hypot(a.x - mouse.x, a.y - mouse.y);
        if (md < link * 1.3) {
          ctx.strokeStyle = `rgba(232, 247, 255, ${(1 - md / (link * 1.3)) * 0.5})`;
          ctx.lineWidth = 0.7;
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(mouse.x, mouse.y);
          ctx.stroke();
        }
      }
      for (const p of parts) {
        ctx.fillStyle = `rgba(${color}, 0.85)`;
        ctx.shadowColor = `rgba(${color}, 0.9)`;
        ctx.shadowBlur = 6;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.shadowBlur = 0;
    };
    const loop = () => {
      draw();
      frame = requestAnimationFrame(loop);
    };
    const onMove = (e: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      mouse.x = e.clientX - rect.left;
      mouse.y = e.clientY - rect.top;
    };
    const onLeave = () => {
      mouse.x = mouse.y = -9999;
    };
    const onVisible = () => {
      cancelAnimationFrame(frame);
      if (!document.hidden && !still) frame = requestAnimationFrame(loop);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();
    const host = canvas.parentElement ?? window;
    host.addEventListener("pointermove", onMove as EventListener);
    host.addEventListener("pointerleave", onLeave);
    document.addEventListener("visibilitychange", onVisible);
    onVisible();
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      host.removeEventListener("pointermove", onMove as EventListener);
      host.removeEventListener("pointerleave", onLeave);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [density, max, link, color]);
  return <canvas ref={ref} aria-hidden className={className} />;
}
