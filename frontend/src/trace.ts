// 数字溯源（与后端 presales/domain/numbers.py 同一套规则）：
// “48 万 kWh”折成 480000，“8%”同时记 8 和 0.08，“1,200”记 1200。

const NUMBER = /(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(万|亿|千|%|％)?/g;
const SCALE: Record<string, number> = { 万: 1e4, 亿: 1e8, 千: 1e3 };

export function valuesOf(whole: string, fraction?: string, unit?: string): number[] {
  const value = Number(whole.replaceAll(",", "") + (fraction ? "." + fraction : ""));
  const values = [value];
  if (unit && SCALE[unit]) values.push(value * SCALE[unit]);
  else if (unit === "%" || unit === "％") values.push(value / 100);
  return values;
}

export function numbersIn(text: string): number[] {
  return [...text.matchAll(NUMBER)].flatMap((m) => valuesOf(m[1] ?? "", m[2], m[3]));
}

export function same(a: number, b: number): boolean {
  return Math.abs(a - b) <= Math.max(1e-12, 1e-9 * Math.max(Math.abs(a), Math.abs(b)));
}

export type Segment = { text: string; values?: number[]; hit?: boolean };

/** 把文字切成普通片段和数字片段；targets 里有的数字标 hit（用来高亮原文里对上的数）。 */
export function segments(text: string, targets: number[] = []): Segment[] {
  const out: Segment[] = [];
  let last = 0;
  for (const m of text.matchAll(NUMBER)) {
    const start = m.index ?? 0;
    if (start > last) out.push({ text: text.slice(last, start) });
    const values = valuesOf(m[1] ?? "", m[2], m[3]);
    const hit = targets.some((t) => values.some((v) => same(t, v)));
    out.push({ text: m[0], values, hit });
    last = start + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}
