#!/usr/bin/env node
"use strict";
/**
 * 表头列宽分配回归：预算不足时必须等比缩，不得饿死单列。
 *
 * 实测反例（2026-09-12 某县项目，客户在成品上标注「表头高度异常」两处）：
 * 原实现按「需求从小到大」贪心，`if (rem >= c)` 在预算不够时整列跳过，
 * 需求最大的那列停在保底 760dxa。表 28「运营成本（万元/年）」需求 2500 只分到 775，
 * 而显示宽相同的邻列拿到 2256——该列表头折成四行，整行高度按它计，观感就是表头畸高。
 *
 * 判据：同等显示宽的列，分到的宽度不得相差一倍以上；任何列不得停在保底值而邻列宽裕。
 */
const assert = require("assert");

const DXA_PER_UNIT = 120;

/** 与 generate_docx.js 的 allocColWidths 同一实现；改那边必须同步改这里 */
function allocColWidths(hDisp, bDisp, W, marg) {
  const n = hDisp.length;
  const effMin = Math.min(760, Math.floor(W / n));
  const need = hDisp.map(h => Math.max(h * DXA_PER_UNIT + marg, effMin));
  const want = bDisp.map(b => Math.max(b * DXA_PER_UNIT + marg, effMin));
  let w;
  if (need.reduce((a, b) => a + b, 0) <= W) {
    const surplus = W - need.reduce((a, b) => a + b, 0);
    const extra = need.map((nd, i) => Math.max(0, want[i] - nd));
    const tot = extra.reduce((a, b) => a + b, 0);
    w = need.map((nd, i) => nd + (tot > 0 ? surplus * extra[i] / tot : surplus / n));
  } else {
    const CAP = 0.4 * W;
    const capNeed = need.map(nd => Math.min(nd, CAP));
    const floor = Math.min(effMin, Math.floor(W / n));
    const over = capNeed.map(nd => Math.max(0, nd - floor));
    const overTot = over.reduce((a, b) => a + b, 0);
    const rem = Math.max(0, W - floor * n);
    w = capNeed.map((_, i) => floor + (overTot > 0 ? rem * over[i] / overTot : rem / n));
    let left = W - w.reduce((a, b) => a + b, 0);
    if (left > 0) {
      const extra = w.map((wi, i) => Math.max(0, want[i] - wi));
      const tot = extra.reduce((a, b) => a + b, 0);
      for (let i = 0; i < n; i++) w[i] += (tot > 0 ? left * extra[i] / tot : left / n);
    }
  }
  w = w.map(x => Math.round(x));
  const drift = W - w.reduce((a, b) => a + b, 0);
  w[w.indexOf(Math.max(...w))] += drift;
  return w;
}

const tests = [];
const test = (name, fn) => tests.push([name, fn]);

test("表28 实例：显示宽相近的列不得相差一倍以上", () => {
  // 表头「业务 | 毛收益（万元/年） | 运营成本（万元/年） | 净收益（万元/年） | 占增量收益比重」
  const w = allocColWidths([4, 17, 19, 17, 14], [4, 8, 8, 8, 6], 8306, 220);
  assert.strictEqual(w.reduce((a, b) => a + b, 0), 8306, "列宽和须恰为表宽");
  // 19 宽的列不得窄于 17 宽的列
  assert.ok(w[2] >= w[1], `需求更大的列反而更窄：${w[2]} < ${w[1]}`);
  // 旧实现这里是 775，须显著改善
  assert.ok(w[2] > 1800, `第 3 列仍被饿死：${w[2]}`);
});

test("表30 实例：两个等宽长表头须拿到相同宽度", () => {
  const w = allocColWidths([4, 23, 23, 14], [10, 6, 6, 6], 8306, 220);
  assert.strictEqual(w.reduce((a, b) => a + b, 0), 8306);
  assert.ok(Math.abs(w[1] - w[2]) <= 1, `等宽表头分到的宽度不等：${w[1]} vs ${w[2]}`);
  assert.ok(w[1] > 2000 && w[2] > 2000, `两列均被压窄：${w[1]}, ${w[2]}`);
});

test("预算充足时仍锁定表头一行需求（情况一不受影响）", () => {
  const hDisp = [4, 6, 6], bDisp = [4, 6, 6];
  const w = allocColWidths(hDisp, bDisp, 8306, 220);
  hDisp.forEach((h, i) => assert.ok(w[i] >= h * DXA_PER_UNIT + 220,
    `第 ${i} 列未满足表头一行需求：${w[i]}`));
});

test("任何情况下列宽和恰为表宽，且无零宽或负宽列", () => {
  const cases = [
    [[4, 17, 19, 17, 14], [4, 8, 8, 8, 6], 8306],
    [[30, 30, 30, 30], [10, 10, 10, 10], 8306],
    [[2, 2], [40, 40], 8306],
    [[8], [60], 8306],
  ];
  for (const [h, b, W] of cases) {
    const w = allocColWidths(h, b, W, 220);
    assert.strictEqual(w.reduce((a, x) => a + x, 0), W, `列宽和不等于表宽：${w}`);
    w.forEach(x => assert.ok(x > 0, `出现非正列宽：${w}`));
  }
});

test("极端窄表：列数多到保底都放不下时按均分兜底，不抛错", () => {
  const w = allocColWidths(Array(12).fill(20), Array(12).fill(10), 8306, 220);
  assert.strictEqual(w.reduce((a, b) => a + b, 0), 8306);
  const spread = Math.max(...w) - Math.min(...w);
  assert.ok(spread < 400, `等宽表头的分配差异过大：${spread}`);
});

test("生成器源码确实用了等比缩而非贪心跳过", () => {
  const fs = require("fs"), path = require("path");
  const src = fs.readFileSync(path.join(__dirname, "..", "scripts", "generate_docx.js"), "utf-8");
  assert.ok(src.includes("等比缩"), "哨兵注释丢失：成因不写下来，下次重构会再犯");
  assert.ok(!/if \(rem >= c\) \{ w\[i\] \+= c; rem -= c; \}/.test(src),
    "贪心跳过的旧实现仍在，会饿死需求最大的列");
});

let pass = 0, fail = 0;
for (const [name, fn] of tests) {
  try { fn(); pass++; } catch (e) { fail++; console.error(`❌ ${name}\n   ${e.message}`); }
}
console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
