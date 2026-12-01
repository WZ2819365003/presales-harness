#!/usr/bin/env node
"use strict";
/**
 * 章节装配顺序回归：≥10 章的项目，交付件里的章序必须与「章号」一致。
 *
 * 实测反例（2026-09-12，某县县项目 12 章）：`generate_docx.js` 原先直接用
 * `Object.entries(CFG.章节)` 的键顺序装配。JS 规范把 "10"、"11" 这类
 * 规范整数字符串键当作数组索引，一律提到最前并按数值升序；"00"…"09" 因前导零
 * 不是规范整数，按插入顺序排在其后。于是交付件的章序变成
 *   十、需要政府协助事项 → 十一、合作方简介 → 前言 → 一、… → 九、…
 * 章标题上的中文序号还是对的，顺序却全错——**装配件能过同步闸与编号闸**
 * （节数一致、编号各自连续），只有打开文档才看得出来，是典型的静默事故。
 *
 * 本测试直接对排序逻辑取证，不必真跑一次 docx 渲染。
 */
const assert = require("assert");

/** 与 generate_docx.js 中的排序保持同一实现；改那边必须同步改这里 */
function orderChapters(章节) {
  return Object.entries(章节).sort(([ka, a], [kb, b]) => {
    const na = a && a.章号 != null ? Number(a.章号) : NaN;
    const nb = b && b.章号 != null ? Number(b.章号) : NaN;
    if (!Number.isNaN(na) && !Number.isNaN(nb) && na !== nb) return na - nb;
    return String(ka).localeCompare(String(kb));
  });
}

const tests = [];
function test(name, fn) { tests.push([name, fn]); }

test("十二章项目（含前言 00）按章号装配，不被 JS 整数键顺序打乱", () => {
  const 章节 = {};
  ["00", "01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "11"]
    .forEach((k, i) => { 章节[k] = { 章号: i, 标题: `第${i}章` }; });
  // 先证明 bug 确实存在于原始键顺序里，否则这条测试就是在测空气
  assert.strictEqual(Object.keys(章节).join(","), "10,11,00,01,02,03,04,05,06,07,08,09",
    "JS 键顺序的前提变了，本测试的反例需要重写");
  assert.strictEqual(orderChapters(章节).map(([k]) => k).join(","),
    "00,01,02,03,04,05,06,07,08,09,10,11");
});

test("十一章项目（01 起）同样不被打乱", () => {
  const 章节 = {};
  ["01","02","03","04","05","06","07","08","09","10","11"]
    .forEach((k, i) => { 章节[k] = { 章号: i + 1 }; });
  assert.strictEqual(orderChapters(章节).map(([, c]) => c.章号).join(","),
    "1,2,3,4,5,6,7,8,9,10,11");
});

test("九章以内不受影响（回归保护，别为了修 bug 改坏原本正确的场景）", () => {
  const 章节 = {};
  ["01","02","03","04","05"].forEach((k, i) => { 章节[k] = { 章号: i + 1 }; });
  assert.strictEqual(orderChapters(章节).map(([k]) => k).join(","), "01,02,03,04,05");
});

test("缺章号时退回键的字符串序，不抛错", () => {
  const 章节 = { "02": { 标题: "乙" }, "01": { 标题: "甲" }, "10": { 标题: "十" } };
  assert.strictEqual(orderChapters(章节).map(([k]) => k).join(","), "01,02,10");
});

test("章号为字符串数字时按数值排，不按字典序", () => {
  const 章节 = { a: { 章号: "10" }, b: { 章号: "9" }, c: { 章号: "1" } };
  assert.strictEqual(orderChapters(章节).map(([k]) => k).join(","), "c,b,a");
});

test("生成器源码里确实用了按章号排序，而不是裸 Object.entries", () => {
  const fs = require("fs"), path = require("path");
  const src = fs.readFileSync(
    path.join(__dirname, "..", "scripts", "generate_docx.js"), "utf-8");
  assert.ok(/const chapters = Object\.entries\(CFG\.章节 \|\| \{\}\)\.sort\(/.test(src),
    "generate_docx.js 的章节装配没有排序——≥10 章的项目会静默错序");
  assert.ok(src.includes("规范整数字符串"),
    "哨兵注释丢失：这条 bug 的成因不写下来，下次重构会再犯");
});

let pass = 0, fail = 0;
for (const [name, fn] of tests) {
  try { fn(); pass++; }
  catch (e) { fail++; console.error(`❌ ${name}\n   ${e.message}`); }
}
console.log(`${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
