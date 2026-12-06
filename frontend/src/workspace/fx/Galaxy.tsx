import { useEffect, useRef } from "react";

/**
 * 动态银河背景（铺满整个工作台，放在所有内容后面）：
 * - 底：深空蓝紫渐变 + 几团星云，CSS 缓慢漂移；
 * - 银河：一条斜穿屏幕的星带（几千颗小星 + 光晕 + 暗尘带），画一次，用 CSS 极慢地整体旋转；
 * - 前景：几层远近不同的星星缓慢漂移、闪烁，隔几秒划过一颗流星。
 * 页面隐藏时停；系统开了“减少动态效果”只画静态的一帧。
 */
export function Galaxy() {
  const band = useRef<HTMLCanvasElement>(null);
  const live = useRef<HTMLCanvasElement>(null);

  // 银河星带：画一次，窗口大小变了再画
  useEffect(() => {
    const canvas = band.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    let timer = 0;
    const paint = () => {
      const side = Math.ceil(Math.hypot(window.innerWidth, window.innerHeight) * 1.08);
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas.width = Math.round(side * dpr);
      canvas.height = Math.round(side * dpr);
      canvas.style.width = canvas.style.height = `${side}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawBand(ctx, side);
    };
    const onResize = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(paint, 200);
    };
    paint();
    window.addEventListener("resize", onResize);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("resize", onResize);
    };
  }, []);

  // 前景星星：闪烁、漂移、流星
  useEffect(() => {
    const canvas = live.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let w = 0;
    let h = 0;
    let stars: Star[] = [];
    let meteors: Meteor[] = [];
    let nextMeteor = 0;
    let frame = 0;
    let last = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = window.innerWidth;
      h = window.innerHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const n = Math.min(320, Math.round((w * h) / 5200));
      stars = Array.from({ length: n }, () => makeStar(w, h));
      if (still) draw(0, 0);
    };
    const draw = (t: number, dt: number) => {
      ctx.clearRect(0, 0, w, h);
      for (const s of stars) {
        s.x += s.depth * 0.012 * dt;
        s.y += s.depth * 0.004 * dt;
        if (s.x > w + 2) s.x = -2;
        if (s.y > h + 2) s.y = -2;
        const twinkle = still ? 0.8 : 0.55 + 0.45 * Math.sin(t * s.speed + s.phase);
        ctx.globalAlpha = s.alpha * twinkle;
        ctx.fillStyle = s.color;
        if (s.r > 1.25) {
          ctx.shadowColor = s.color;
          ctx.shadowBlur = 8;
        }
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
        // 亮星加一个十字星芒
        if (s.r > 1.5) {
          ctx.globalAlpha = s.alpha * twinkle * 0.5;
          ctx.fillRect(s.x - s.r * 4, s.y - 0.4, s.r * 8, 0.8);
          ctx.fillRect(s.x - 0.4, s.y - s.r * 4, 0.8, s.r * 8);
        }
      }
      ctx.globalAlpha = 1;
      if (still) return;
      if (t > nextMeteor) {
        meteors.push(makeMeteor(w, h));
        nextMeteor = t + 3500 + Math.random() * 6000;
      }
      meteors = meteors.filter((m) => m.life < m.span);
      for (const m of meteors) {
        m.life += dt;
        const k = m.life / m.span;
        const x = m.x + m.vx * m.life;
        const y = m.y + m.vy * m.life;
        const tail = 140;
        const len = Math.hypot(m.vx, m.vy);
        const g = ctx.createLinearGradient(x, y, x - (m.vx / len) * tail, y - (m.vy / len) * tail);
        const a = Math.sin(Math.PI * k);
        g.addColorStop(0, `rgba(255,255,255,${0.9 * a})`);
        g.addColorStop(0.3, `rgba(150,215,255,${0.45 * a})`);
        g.addColorStop(1, "rgba(150,215,255,0)");
        ctx.strokeStyle = g;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x - (m.vx / len) * tail, y - (m.vy / len) * tail);
        ctx.stroke();
      }
    };
    const loop = (t: number) => {
      const dt = last ? Math.min(t - last, 64) : 16;
      // 约 30 帧就够，省电
      if (t - last >= 30) {
        draw(t, dt);
        last = t;
      }
      frame = requestAnimationFrame(loop);
    };
    const onVisible = () => {
      cancelAnimationFrame(frame);
      last = 0;
      if (!document.hidden && !still) frame = requestAnimationFrame(loop);
    };
    resize();
    window.addEventListener("resize", resize);
    document.addEventListener("visibilitychange", onVisible);
    onVisible();
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  return (
    <div aria-hidden className="fx-galaxy">
      <div className="fx-nebula fx-nebula-a" />
      <div className="fx-nebula fx-nebula-b" />
      <div className="fx-nebula fx-nebula-c" />
      <canvas ref={band} className="fx-band" />
      <canvas ref={live} className="fx-starfield" />
      <div className="fx-vignette" />
    </div>
  );
}

type Star = { x: number; y: number; r: number; alpha: number; depth: number; speed: number; phase: number; color: string };
type Meteor = { x: number; y: number; vx: number; vy: number; life: number; span: number };

const STAR_COLORS = ["#ffffff", "#ffffff", "#dceeff", "#bfe3ff", "#fff1d6", "#ffd9c2"];

function pick<T>(list: T[]): T {
  return list[Math.floor(Math.random() * list.length)]!;
}

function makeStar(w: number, h: number): Star {
  const depth = Math.random();
  return {
    x: Math.random() * w,
    y: Math.random() * h,
    r: depth > 0.97 ? 1.6 + Math.random() * 0.6 : 0.3 + depth * 1.1,
    alpha: 0.35 + depth * 0.6,
    depth,
    speed: 0.0008 + Math.random() * 0.0025,
    phase: Math.random() * Math.PI * 2,
    color: pick(STAR_COLORS),
  };
}

function makeMeteor(w: number, h: number): Meteor {
  const angle = (Math.PI / 180) * (20 + Math.random() * 25);
  const speed = 0.9 + Math.random() * 0.6;
  return {
    x: Math.random() * w * 0.8 + w * 0.1,
    y: Math.random() * h * 0.4,
    vx: Math.cos(angle) * speed,
    vy: Math.sin(angle) * speed,
    life: 0,
    span: 700 + Math.random() * 500,
  };
}

/** 一条斜向的银河：光晕 + 暗尘带 + 沿带密集分布的小星。 */
function drawBand(ctx: CanvasRenderingContext2D, side: number) {
  ctx.clearRect(0, 0, side, side);
  const c = side / 2;
  ctx.save();
  ctx.translate(c, c);
  ctx.rotate((-28 * Math.PI) / 180);
  const half = side / 2;
  const width = side * 0.13;

  // 光晕：沿带放几十团柔光，中间（银心）更亮更宽
  ctx.globalCompositeOperation = "lighter";
  for (let i = 0; i < 46; i++) {
    const x = (Math.random() * 2 - 1) * half;
    const core = Math.exp(-((x / (half * 0.45)) ** 2));
    const y = gauss() * width * 0.35;
    const r = width * (0.5 + core * 0.8) * (0.6 + Math.random() * 0.5);
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    const tint = Math.random() < 0.5 ? "120, 150, 255" : Math.random() < 0.5 ? "170, 130, 255" : "255, 205, 170";
    g.addColorStop(0, `rgba(${tint}, ${0.014 + core * 0.03})`);
    g.addColorStop(1, `rgba(${tint}, 0)`);
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fill();
  }

  // 小星：沿带高斯分布，越靠近中线越密
  for (let i = 0; i < 5200; i++) {
    const x = (Math.random() * 2 - 1) * half;
    const core = Math.exp(-((x / (half * 0.5)) ** 2));
    const y = gauss() * width * (0.45 + core * 0.25);
    const a = Math.random() * (0.25 + core * 0.4);
    ctx.fillStyle = `rgba(${Math.random() < 0.15 ? "255, 225, 200" : "225, 235, 255"}, ${a})`;
    const r = Math.random() < 0.02 ? 1.1 : 0.45;
    ctx.fillRect(x, y, r, r);
  }

  // 暗尘带：沿中线压几条暗影，让银河有层次
  ctx.globalCompositeOperation = "source-over";
  for (let i = 0; i < 26; i++) {
    const x = (Math.random() * 2 - 1) * half * 0.8;
    const y = gauss() * width * 0.12;
    const r = width * (0.15 + Math.random() * 0.25);
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, "rgba(4, 5, 14, 0.22)");
    g.addColorStop(1, "rgba(4, 5, 14, 0)");
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.ellipse(x, y, r * 2.6, r * 0.35, 0, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function gauss(): number {
  // Box–Muller，标准正态
  const u = 1 - Math.random();
  const v = Math.random();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}
