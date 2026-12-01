"use strict";
/**
 * 行间/行内公式解析器：LaTeX 子集 → docx 的 OMML 公式对象。
 *
 * ── 来历 ─────────────────────────────────────────────────────────────────
 * 源自通用专利 Harness 的 formula.js（333 行）。为什么必须有它：范例交底书里有 62 个
 * 行间公式（另有 160 个行内公式），把 `P = a/b` 当普通文本渲染，出来的是技术说明文
 * 不是交底书。售前方案与投标技术标同样如此——公式是计算模块的主力载体。
 *
 * 2026-09-07 抽成三个 harness 共用的模块（`harness_project/公式模块/`），在专利版之上补：
 *   ① `\begin{cases}` / `aligned` / `matrix` 系环境——专利版不认，实测吐出 `begincases…endcases`，
 *      正是用户在十份稿里手改过的残骸之一（专利钩子把它归因为 Python 转义吃反斜杠，
 *      但渲染器本身也不支持）。用 `m:d`(左花括号、右侧空) + `m:eqArr` 实现，LibreOffice 转 PDF 实测正常。
 *      **行内不用 `&` 做对齐点**：Word 认它是对齐符，LibreOffice 原样印出一个 `&`；
 *      单元格之间用两个 en 空格分隔，两边渲染一致。
 *   ② 补齐会漏成英文单词的命令：`\lvert \rvert \lVert \rVert \varnothing \geqslant \leqslant
 *      \ll \gg \therefore \because \overline \underline \dots \vdots \ddots \circ \iff …`
 *   ③ `\operatorname*{…}` 的星号、`\text{…}` 内的空格、`\left.`/`\right.` 的占位点、`\sqrt[n]{…}`、
 *      `\dfrac/\tfrac`、`~` 不断空格。
 *   ④ `\prod`/`\int`/`\bigcup`/`\bigcap` 上下限俱全时用原生 nary（与 `\sum` 同一条规则）。
 *   ⑤ `--dump` 输出支持的命令清单（语法闸据此报「渲染器不认的命令」）；`--xml <latex>` 输出 OMML 供测试。
 *
 * 支持的语法（够写工程公式，不做完整 LaTeX）：
 *   \frac{分子}{分母}  \dfrac \tfrac           分式
 *   \sum_{下标}^{上标}  \prod \int \bigcup \bigcap   大算子（上下限俱全用 nary，否则算子+上下标）
 *   \sqrt{被开方}  \sqrt[n]{被开方}             根式
 *   x_{下标}  x^{上标}                          上下标（单字符可省花括号：x_i）
 *   \begin{cases} a & 条件 \\ b & 其它 \end{cases}   分段函数；aligned / array / matrix / pmatrix / bmatrix / vmatrix
 *   \alpha \beta …  \cdot \le \ge …  \min \max \log … 希腊字母 / 符号 / 函数名
 *   \hat \bar \tilde \vec \dot \overline \underline   重音
 *   \mathrm \mathbf \text \operatorname{*}           字体命令（只取内容；text 保留空格）
 *   其余字符原样进 MathRun。解析不了的片段降级为纯文本 MathRun——仍是公式对象，比退回普通段落好。
 *
 * **已知差别（如实记录）**：docx@8.5.0 产出的是段落内 `<m:oMath>`，外层没有 Word 手工插入
 * "显示公式"时的 `<m:oMathPara>` 包裹。渲染时用居中独立段落承载，观感与可编辑性与块级公式一致。
 *
 * ── 依赖解析 ──────────────────────────────────────────────────────────────
 * 本文件被 sync 进各 harness 的 lib/scripts/formula_kit/ 后由该 harness 的 node_modules 提供 docx；
 * 在共用目录里直接跑（测试 / --dump / --xml）时没有 node_modules，就到兄弟 harness 里找一份。
 */

function requireDocx() {
  try { return require("docx"); } catch (e) { /* 共用目录里没有 node_modules */ }
  const path = require("path");
  const fs = require("fs");
  const here = path.resolve(__dirname);
  // 🔥 必须走 require.resolve 的 paths 参数（按包的 exports 映射找入口）。直接 require 目录会走
  // package.json 的 main，那是另一个构建，XmlComponent/XmlAttributeComponent 都不在导出里（实测）。
  for (const up of [path.join(here, ".."), path.join(here, "..", ".."), path.join(here, "..", "..", "..")]) {
    let names = [];
    try { names = fs.readdirSync(up); } catch (e) { continue; }
    for (const n of names) {
      const base = path.join(up, n);
      if (!fs.existsSync(path.join(base, "node_modules", "docx"))) continue;
      try { return require(require.resolve("docx", { paths: [base] })); } catch (e) { /* 下一个 */ }
    }
  }
  throw new Error("找不到 docx 包：本目录与兄弟 harness 的 node_modules 里都没有");
}

const D = requireDocx();
const {
  Math: DMath, MathRun, MathFraction, MathSum, MathRadical,
  MathSubScript, MathSuperScript, MathSubSuperScript,
  MathNAryProperties, MathSubScriptElement, MathSuperScriptElement, MathBase,
  XmlComponent, XmlAttributeComponent,
} = D;

// ── 符号表 ───────────────────────────────────────────────────────────────
const GREEK = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", zeta: "ζ",
  eta: "η", theta: "θ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ",
  nu: "ν", xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", tau: "τ",
  upsilon: "υ", phi: "φ", chi: "χ", psi: "ψ", omega: "ω",
  Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ", Pi: "Π",
  Sigma: "Σ", Phi: "Φ", Psi: "Ψ", Omega: "Ω",
  varepsilon: "ε", vartheta: "ϑ", varphi: "φ", varrho: "ϱ", varsigma: "ς", varpi: "ϖ",
};

const SYMBOLS = {
  cdot: "·", times: "×", div: "÷", pm: "±", mp: "∓", ast: "∗", star: "⋆", circ: "∘", bullet: "•",
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠",
  // ② amsmath 的斜线变体与远大于/远小于——漏了会渲染成字面 "geqslant"
  leqslant: "≤", geqslant: "≥", ll: "≪", gg: "≫",
  approx: "≈", equiv: "≡", propto: "∝", infty: "∞", sim: "∼", simeq: "≃", cong: "≅",
  in: "∈", notin: "∉", ni: "∋", subset: "⊂", supset: "⊃", subseteq: "⊆", supseteq: "⊇",
  cup: "∪", cap: "∩", setminus: "\\", emptyset: "∅", varnothing: "∅",
  forall: "∀", exists: "∃", nexists: "∄", partial: "∂", nabla: "∇",
  rightarrow: "→", to: "→", leftarrow: "←", gets: "←", Rightarrow: "⇒", Leftarrow: "⇐",
  leftrightarrow: "↔", Leftrightarrow: "⇔", mapsto: "↦", implies: "⟹", iff: "⟺",
  longrightarrow: "⟶", Longrightarrow: "⟹", uparrow: "↑", downarrow: "↓",
  ldots: "…", cdots: "⋯", dots: "…", vdots: "⋮", ddots: "⋱",
  mid: "∣", parallel: "∥", nparallel: "∦", perp: "⊥", top: "⊤", bot: "⊥", angle: "∠",
  // 序关系：排序、分层、优先级这类方案里常用（实测 `\prec` 曾渲染成 "prec"）
  prec: "≺", succ: "≻", preceq: "⪯", succeq: "⪰",
  // 取整与定界符：档位取整、绝对值目标函数常用（实测 \lceil 曾渲染成 "lceil"）
  lceil: "⌈", rceil: "⌉", lfloor: "⌊", rfloor: "⌋",
  langle: "⟨", rangle: "⟩", vert: "|", Vert: "‖",
  // ② amsmath 的定界符：`\lvert E \rvert` 是绝对值、`\lVert x \rVert` 是范数——专利钩子专门查它们配对，渲染器却不认
  lvert: "|", rvert: "|", lVert: "‖", rVert: "‖",
  // 逻辑与集合运算：判据式里写"任一成立即触发"时常用（实测 `\vee` 曾渲染成 "vee"）
  vee: "∨", wedge: "∧", lor: "∨", land: "∧", neg: "¬", lnot: "¬", oplus: "⊕", otimes: "⊗",
  triangleq: "≜", coloneqq: "≔", therefore: "∴", because: "∵",
  hbar: "ℏ", ell: "ℓ", Re: "ℜ", Im: "ℑ", aleph: "ℵ", prime: "′", degree: "°",
  // 单字符转义：`\%` `\&` `\_` `\{` `\}` `\|` `\#` `\$`
  "%": "%", "&": "&", "_": "_", "{": "{", "}": "}", "|": "‖", "#": "#", "$": "$",
};

const FUNCS = new Set([
  "min", "max", "log", "ln", "lg", "exp", "sin", "cos", "tan", "cot", "sec", "csc",
  "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "arg",
  "lim", "sup", "inf", "det", "dim", "mod", "gcd", "deg", "ker", "Pr",
]);

// 纯间距命令：Word 的数学排版器自己按算子决定间距，把它们变成字面空格
// 会在公式里留下真空格（实测 `\quad` 出来是两个空格、`\ ` 是一个空格）。
const SPACING_CMDS = new Set(["quad", "qquad", ",", ";", ":", "!", " ", "thinspace", "enspace"]);
// \left \right 只是定界符尺寸修饰，本身不产出内容；不登记会漏成字面 "left" "right"
const NOOP_CMDS = new Set(["left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr",
                           "displaystyle", "textstyle", "limits", "nolimits", "middle", "nonumber", "notag"]);
// 字体命令：只改字形不改内容，直接把花括号里的内容取出来。
// text/mathrm/operatorname 里的空格要保留（`\text{if } x` 不能变成 `ifx`）。
const FONT_CMDS = new Set(["mathrm", "mathbf", "mathit", "mathsf", "mathtt", "text", "textrm", "textbf", "textit",
                           "operatorname", "mathcal", "mathbb", "mathfrak", "boldsymbol", "bm", "mathop", "mbox"]);
const TEXT_LIKE = new Set(["text", "textrm", "textbf", "textit", "mbox", "operatorname", "mathrm"]);
// 重音符。值是**重音字符本身**，0.2.0 起作为 `m:acc` 的 `m:chr` 属性交给 OMML，
// 不再拼进 MathRun 的文本（组合字符做重音的三种翻车见 MathAccent 上方的注释）。
// 不登记会漏成字面 "hat"/"bar"（实测 `\hat{G}_t` 渲染成 "hatG_t"）。
const ACCENTS = { hat: "̂", widehat: "̂", bar: "̄", tilde: "̃", widetilde: "̃",
                  vec: "⃗", dot: "̇", ddot: "̈", check: "̌", acute: "́",
                  grave: "̀", breve: "̆" };
// 整体上划线/下划线：0.2.0 起走 `m:bar`（pos=top/bot），整块加一条线，
// 不再逐字符拼组合符（`\overline{\log\dfrac{\hat b}{b}}` 曾渲成一串空心圆圈）。
const LINE_ACCENTS = { overline: "top", underline: "bot" };
// 纯文本近似里用的组合符（`text` 字段只供对账与闸统计，不进版面）
const ACCENT_TEXT = { overline: "̅", underline: "̲" };
// 字形命令 → OMML 的 m:scr（字体族）与 m:sty（p 正体 / i 斜体 / b 粗 / bi 粗斜）。
// 0.1.2 把这一族当 NOOP：只取内容、不改字形，于是 `\mathrm{RMSPE}` 仍是斜体、
// `\mathcal{D}` 就是个普通 D——命令"被识别"但**没有效果**，比漏成字面更难发现。
const FONT_STYLE = {
  mathrm: { sty: "p" }, mathbf: { sty: "b" }, mathit: { sty: "i" },
  boldsymbol: { sty: "bi" }, bm: { sty: "bi" },
  mathsf: { scr: "sans-serif", sty: "p" }, mathtt: { scr: "monospace", sty: "p" },
  mathcal: { scr: "script", sty: "p" }, mathscr: { scr: "script", sty: "p" },
  mathbb: { scr: "double-struck", sty: "p" }, mathfrak: { scr: "fraktur", sty: "p" },
};
// 大算子：上下限俱全才用 nary（见 sum 处注释），否则退化为「符号 + 上下标」
const NARY = { sum: "∑", prod: "∏", int: "∫", iint: "∬", oint: "∮", bigcup: "⋃", bigcap: "⋂", bigvee: "⋁", bigwedge: "⋀" };
// 环境：cases 用左花括号 + 等式阵；aligned 用裸等式阵；矩阵用 m:m 加定界符
const ENVIRONMENTS = {
  cases: { kind: "eqArr", beg: "{", end: "" },
  dcases: { kind: "eqArr", beg: "{", end: "" },
  aligned: { kind: "eqArr", beg: "", end: "" },
  align: { kind: "eqArr", beg: "", end: "" },
  "align*": { kind: "eqArr", beg: "", end: "" },
  gathered: { kind: "eqArr", beg: "", end: "" },
  array: { kind: "matrix", beg: "", end: "", colspec: true },
  matrix: { kind: "matrix", beg: "", end: "" },
  pmatrix: { kind: "matrix", beg: "(", end: ")" },
  bmatrix: { kind: "matrix", beg: "[", end: "]" },
  Bmatrix: { kind: "matrix", beg: "{", end: "}" },
  vmatrix: { kind: "matrix", beg: "|", end: "|" },
  Vmatrix: { kind: "matrix", beg: "‖", end: "‖" },
};
const STRUCTURAL = ["frac", "dfrac", "tfrac", "sqrt", "begin", "end", "overline", "underline"];
// 单元格分隔：不用 `&`（Word 认作对齐符、LibreOffice 原样印出），用两个 en 空格
const CELL_GAP = "  ";

// ── 底层 OMML 构件（docx 没导出的三种：定界符属性、等式阵、矩阵）────────────
class _Val extends XmlAttributeComponent {
  constructor(v) { super({ val: v }); this.xmlKeys = { val: "m:val" }; }
}
class _Chr extends XmlComponent {
  constructor(tag, v) { super(tag); this.root.push(new _Val(v)); }
}
class _DelimProps extends XmlComponent {
  constructor(beg, end) { super("m:dPr"); this.root.push(new _Chr("m:begChr", beg)); this.root.push(new _Chr("m:endChr", end)); }
}
/** 定界符：`m:d`。beg/end 可为空串（cases 只要左花括号） */
class MathDelimiter extends XmlComponent {
  constructor(beg, end, children) {
    super("m:d");
    this.root.push(new _DelimProps(beg, end));
    this.root.push(new MathBase(children.length ? children : [new MathRun("")]));
  }
}
/** 等式阵：`m:eqArr`，每行一个 `m:e` */
class MathEqArray extends XmlComponent {
  constructor(rows) {
    super("m:eqArr");
    for (const r of rows) this.root.push(new MathBase(r.length ? r : [new MathRun("")]));
  }
}
class _MatrixRow extends XmlComponent {
  constructor(cells) { super("m:mr"); for (const c of cells) this.root.push(new MathBase(c.length ? c : [new MathRun("")])); }
}
/** 矩阵：`m:m`，每行 `m:mr`，每格 `m:e` */
class MathMatrix extends XmlComponent {
  constructor(rows) { super("m:m"); for (const r of rows) this.root.push(new _MatrixRow(r)); }
}
/** 通用大算子（∏ ∫ ⋃ …）：docx 只给了 ∑ 的类，属性类却都导出了，照 MathSum 的骨架拼 */
class MathNary extends XmlComponent {
  constructor(chr, opts) {
    super("m:nary");
    this.root.push(new MathNAryProperties(chr, !!opts.superScript, !!opts.subScript));
    if (opts.subScript) this.root.push(new MathSubScriptElement(opts.subScript));
    if (opts.superScript) this.root.push(new MathSuperScriptElement(opts.superScript));
    this.root.push(new MathBase(opts.children));
  }
}

// ── 重音与顶线：原生 OMML（0.2.0 重写）────────────────────────────────────
// 🔥 **不要用组合字符做重音。** 0.1.2 的做法是把 U+0302 之类的组合符拼进 MathRun 的文本里：
//   · `\hat{b}` → "b" + U+0302，单个拉丁字母碰巧能合成，看着是对的；
//   · `\hat{\sigma}` → "σ" + U+0302，多数字体没有这个合成字形，LibreOffice 渲成 **σ 后跟一个游离的 ^**；
//   · `\overline{\log b}` → 逐字符加 U+0305，成了 `l̅o̅g̅b̅`；括号与斜杠也照加，
//     于是 `\overline{\log\dfrac{\hat b}{b}}` 渲成一串**空心圆圈 ◌**（组合符落在无法合成的字符上，
//     字体用虚位圆圈兜底）——用户 2026-09-20 在真稿里踩到，只能改写公式绕开。
//   · 更糟的是 `\hat b`（不带花括号）连组合符都没加上，帽子**静默消失**。
// 正确做法是 OMML 原生的 `m:acc`（重音）与 `m:bar`（顶线/底线）：它们把整个被修饰式
// 当成一个基，字体不参与合成，嵌套也不会串味。
class _AccProps extends XmlComponent {
  constructor(chr) { super("m:accPr"); this.root.push(new _Chr("m:chr", chr)); }
}
/** 重音：`m:acc`。chr 是重音符本身（U+0302 等），作为属性而非文本内容。 */
class MathAccent extends XmlComponent {
  constructor(chr, children) {
    super("m:acc");
    this.root.push(new _AccProps(chr));
    this.root.push(new MathBase(children.length ? children : [new MathRun("")]));
  }
}
class _BarProps extends XmlComponent {
  constructor(pos) { super("m:barPr"); this.root.push(new _Chr("m:pos", pos)); }
}
/** 顶线/底线：`m:bar`，`pos` 取 "top"（\overline）或 "bot"（\underline）。 */
class MathBar extends XmlComponent {
  constructor(pos, children) {
    super("m:bar");
    this.root.push(new _BarProps(pos));
    this.root.push(new MathBase(children.length ? children : [new MathRun("")]));
  }
}

// ── 字形（\mathrm / \mathcal / \mathbf …）：原生 m:rPr（0.2.0 新增）────────
// 0.1.2 把这一族当 NOOP：只取内容、**不改字形**，于是 `\mathrm{RMSPE}` 仍是斜体、
// `\mathcal{D}` 就是个普通 D。OMML 的字形由 `m:rPr` 里的 `m:scr`（字体族）与
// `m:sty`（p 正体 / i 斜体 / b 粗 / bi 粗斜）控制，两者都在 run 上。
class _Nor extends XmlComponent {
  constructor() { super("m:nor"); }
}
class _MathRunProps extends XmlComponent {
  constructor(scr, sty) {
    super("m:rPr");
    if (scr) this.root.push(new _Chr("m:scr", scr));
    if (sty) this.root.push(new _Chr("m:sty", sty));
    // 🔥 `m:nor`（"按普通文本排"）：**LibreOffice 只认这一个**。
    // 实测 2026-09-20：只给 `m:sty m:val="p"` 时 `\mathrm{RMSPE}` 在 LibreOffice 转出的
    // PDF 里**仍是斜体**（Word 未验证）。加上 m:nor 才真的变正体。
    // 只对"要正体"的字形加；粗体/斜体/花体不能加，m:nor 会把它们一并按普通文本排。
    if (sty === "p" && !scr) this.root.push(new _Nor());
  }
}
/** 带字形的数学 run：`m:r` + `m:rPr` + `m:t`。docx 的 MathRun 不暴露 rPr，故自己拼。 */
class MathStyledRun extends XmlComponent {
  constructor(text, scr, sty) {
    super("m:r");
    this.root.push(new _MathRunProps(scr, sty));
    const t = new XmlComponent("m:t");
    t.root.push(String(text));
    this.root.push(t);
  }
}

// ── 词法 ───────────────────────────────────────────────────────────────
/** 把 LaTeX 子集切成 token 流。`\\` 是 cmd "\\"（环境里当换行），`&` 是分格符（环境里用），`~` 当空白 */
function tokenize(src) {
  const toks = [];
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (c === "\\") {
      const m = /^\\([A-Za-z]+\*?|.)/.exec(src.slice(i));
      if (m) { toks.push({ t: "cmd", v: m[1] }); i += m[0].length; continue; }
      i++; continue;
    }
    if (c === "{") { toks.push({ t: "{" }); i++; continue; }
    if (c === "}") { toks.push({ t: "}" }); i++; continue; }
    if (c === "_") { toks.push({ t: "_" }); i++; continue; }
    if (c === "^") { toks.push({ t: "^" }); i++; continue; }
    if (c === "&") { toks.push({ t: "&" }); i++; continue; }
    if (/\s/.test(c) || c === "~") {
      if (toks.length && toks[toks.length - 1].t !== "sp") toks.push({ t: "sp" });
      i++; continue;
    }
    toks.push({ t: "ch", v: c });
    i++;
  }
  return toks;
}

// ── 语法 ───────────────────────────────────────────────────────────────
/** 解析一个「组」：花括号包裹的整体，或单个 token */
/** 取一个"被修饰对象"：先跳空白，再取组或单个原子。
 *
 * 🔥 重音/顶线必须用它而不是 `parseGroup`。`\hat b` 的 token 流是
 * `cmd:hat` `sp` `ch:b`，`parseGroup` 会把那个 **`sp` 当成整个组消费掉**并返回空，
 * 于是帽子加在空内容上——**静默消失**，而 `b` 被留给序列层照常输出。
 * `\hat{b}` 碰巧没有 sp 所以是对的，两种写法结果不一致却没人发现（2026-09-20 实测）。
 */
function parseGroupOrAtom(toks, pos) {
  while (pos.i < toks.length && toks[pos.i].t === "sp") pos.i++;
  return parseGroup(toks, pos);
}

function parseGroup(toks, pos) {
  if (pos.i >= toks.length) return { children: [], text: "" };
  const tk = toks[pos.i];
  if (tk.t === "{") {
    pos.i++;
    const out = parseSeq(toks, pos, true);
    if (pos.i < toks.length && toks[pos.i].t === "}") pos.i++;
    return out;
  }
  pos.i++;
  if (tk.t === "cmd") return atomFromCmd(tk.v, toks, pos);
  if (tk.t === "ch") return { children: [new MathRun(tk.v)], text: tk.v };
  return { children: [], text: "" };
}

/** 花括号组的**原文**（保留空格）——给 \text 之类用。不是花括号就退回单 token */
function rawGroupText(toks, pos) {
  if (pos.i >= toks.length) return "";
  if (toks[pos.i].t !== "{") {
    const tk = toks[pos.i++];
    return tk.t === "ch" ? tk.v : tk.t === "cmd" ? (GREEK[tk.v] || SYMBOLS[tk.v] || tk.v) : "";
  }
  pos.i++;
  let depth = 1, out = "";
  while (pos.i < toks.length) {
    const tk = toks[pos.i++];
    if (tk.t === "{") { depth++; out += "{"; continue; }
    if (tk.t === "}") { depth--; if (depth === 0) break; out += "}"; continue; }
    if (tk.t === "sp") { out += " "; continue; }
    if (tk.t === "ch") { out += tk.v; continue; }
    if (tk.t === "cmd") {
      if (SPACING_CMDS.has(tk.v)) { out += " "; continue; }
      out += GREEK[tk.v] || SYMBOLS[tk.v] || tk.v; continue;
    }
    if (tk.t === "_") out += "_"; else if (tk.t === "^") out += "^"; else if (tk.t === "&") out += "&";
  }
  return out;
}

/** 可选参数 `[…]`（\sqrt[n]）：有就解析，没有返回 null */
function optionalArg(toks, pos) {
  if (pos.i < toks.length && toks[pos.i].t === "ch" && toks[pos.i].v === "[") {
    let j = pos.i + 1, depth = 0;
    const buf = [];
    while (j < toks.length) {
      const tk = toks[j];
      if (tk.t === "ch" && tk.v === "]" && depth === 0) break;
      if (tk.t === "{") depth++;
      if (tk.t === "}") depth--;
      buf.push(tk); j++;
    }
    if (j < toks.length) { pos.i = j + 1; return parseSeq(buf, { i: 0 }, false); }
  }
  return null;
}

/** 从 pos 起收集到匹配的 \end{env} 为止的 token 切片（支持同名嵌套），把 pos 移到 \end 之后 */
function collectEnvironment(env, toks, pos) {
  const body = [];
  let depth = 0;
  while (pos.i < toks.length) {
    const tk = toks[pos.i];
    if (tk.t === "cmd" && (tk.v === "begin" || tk.v === "end")) {
      const save = pos.i;
      pos.i++;
      const name = rawGroupText(toks, pos).trim();
      if (name === env) {
        if (tk.v === "begin") depth++;
        else if (depth === 0) return body;      // 匹配到自己的 \end
        else depth--;
      }
      for (let k = save; k < pos.i; k++) body.push(toks[k]);
      continue;
    }
    body.push(tk); pos.i++;
  }
  return body;                                   // 没有 \end：能解析多少算多少，不崩
}

/** 把环境体按 `\\` 切行、按 `&` 切格，每格各自解析 */
function splitCells(body) {
  const rows = [[[]]];
  let depth = 0;
  for (const tk of body) {
    if (tk.t === "{") depth++; else if (tk.t === "}") depth--;
    if (depth === 0 && tk.t === "cmd" && tk.v === "\\") { rows.push([[]]); continue; }
    if (depth === 0 && tk.t === "&") { rows[rows.length - 1].push([]); continue; }
    const row = rows[rows.length - 1];
    row[row.length - 1].push(tk);
  }
  return rows
    .map(r => r.map(cell => parseSeq(cell, { i: 0 }, false)))
    .filter(r => r.some(c => c.children.length));
}

function environmentAtom(env, toks, pos) {
  const spec = ENVIRONMENTS[env];
  if (spec && spec.colspec) rawGroupText(toks, pos);          // array 的列格式 {cc} 丢掉
  const body = collectEnvironment(env, toks, pos);
  const rows = splitCells(body);
  if (!spec) {
    // 不认识的环境：把内容平铺，别把 begin/end 漏成字面单词
    const flat = [], txt = [];
    rows.forEach(r => r.forEach(c => { flat.push(...c.children); txt.push(c.text); }));
    return { children: flat, text: txt.join(" ") };
  }
  if (spec.kind === "matrix") {
    const m = new MathMatrix(rows.map(r => r.map(c => c.children)));
    const text = "[" + rows.map(r => r.map(c => c.text).join(", ")).join("; ") + "]";
    return { children: [spec.beg ? new MathDelimiter(spec.beg, spec.end, [m]) : m], text };
  }
  // eqArr：一行里多格用两个 en 空格接起来（不用 & 对齐符，见文件头 ①）
  const lines = rows.map(r => {
    const out = [];
    r.forEach((c, k) => { if (k) out.push(new MathRun(CELL_GAP)); out.push(...c.children); });
    return out;
  });
  const arr = new MathEqArray(lines);
  const text = rows.map(r => r.map(c => c.text).join(" ")).join(" ; ");
  return { children: [spec.beg ? new MathDelimiter(spec.beg, spec.end, [arr]) : arr],
           text: spec.beg ? `{${text}}` : text };
}

function atomFromCmd(name, toks, pos) {
  if (SPACING_CMDS.has(name)) return { children: [], text: "" };
  if (name === "\\") return { children: [], text: "" };            // 环境外的换行：忽略
  if (NOOP_CMDS.has(name)) {
    // `\left.` `\right.` 的点是占位定界符，不能印出来
    if ((name === "left" || name === "right") && pos.i < toks.length && toks[pos.i].t === "ch" && toks[pos.i].v === ".") pos.i++;
    return { children: [], text: "" };
  }
  if (name === "begin") {
    const env = rawGroupText(toks, pos).trim();
    return environmentAtom(env, toks, pos);
  }
  if (name === "end") { rawGroupText(toks, pos); return { children: [], text: "" }; }  // 落单的 \end：吞掉不漏字
  if (ACCENTS[name]) {
    // 0.2.0：整个被修饰式进 `m:acc` 的基，重音符作属性。
    // 旧实现把组合符拼进文本的第一个字符后面，三种翻车见 MathAccent 上方的注释；
    // 其中 `\hat b`（不带花括号）连组合符都没加上——**帽子静默消失**（2026-09-20 实测）。
    const g = parseGroupOrAtom(toks, pos);
    const txt = g.text || "";
    return { children: [new MathAccent(ACCENTS[name], g.children)],
             text: txt ? txt[0] + ACCENTS[name] + txt.slice(1) : "", simple: false };
  }
  if (LINE_ACCENTS[name]) {
    // 0.2.0：整块进 `m:bar`。旧实现逐字符拼 U+0305，括号与斜杠也照加，
    // `\overline{\log\dfrac{\hat b}{b}}` 于是渲成一串空心圆圈 ◌。
    const g = parseGroupOrAtom(toks, pos);
    const mark = ACCENT_TEXT[name] || "";
    return { children: [new MathBar(LINE_ACCENTS[name], g.children)],
             text: Array.from(g.text || "").map(ch => ch + mark).join("") };
  }
  if (FONT_CMDS.has(name) || name === "operatorname*") {
    const base = name.replace("*", "");
    // `\operatorname*{arg\,min}`：星号只表示上下限位置，不是内容
    if (pos.i < toks.length && toks[pos.i].t === "ch" && toks[pos.i].v === "*") pos.i++;
    if (TEXT_LIKE.has(base)) {
      // 文字内容：保留空格（实测 `\text{if } x` 曾变成 `ifx`）。
      // `\mathrm` 既在 TEXT_LIKE（要保留空格）又在 FONT_STYLE（要正体）——
      // 先前只走了保留空格那一半，于是 `\mathrm{RMSPE}` 仍渲成斜体（本次目视抓到）。
      const txt = rawGroupText(toks, pos);
      const st0 = FONT_STYLE[base];
      if (txt && st0) {
        return { children: [new MathStyledRun(txt, st0.scr, st0.sty)], text: txt,
                 isFunc: base === "operatorname" };
      }
      return { children: txt ? [new MathRun(txt)] : [], text: txt, isFunc: base === "operatorname" };
    }
    // 不处理会漏成字面单词（实测 `\mathrm{round}` 渲染成 "mathrmround"）。
    // 0.2.0：认得的字形命令真的改字形（m:scr / m:sty），不再只取内容。
    const g = parseGroup(toks, pos);
    const st = FONT_STYLE[base];
    if (st && g.text) {
      return { children: [new MathStyledRun(g.text, st.scr, st.sty)], text: g.text };
    }
    return { children: g.children, text: g.text };
  }
  // simple 标记：只产出一个普通字符的命令。序列层会把它并进字符缓冲，
  // 免得 `\Delta P` 变成 Δ、P 两个相邻 run，中间被 Word 撑出字距。
  if (GREEK[name]) return { children: [new MathRun(GREEK[name])], text: GREEK[name], simple: true };
  if (SYMBOLS[name]) return { children: [new MathRun(SYMBOLS[name])], text: SYMBOLS[name], simple: true };
  if (name === "frac" || name === "dfrac" || name === "tfrac") {
    const num = parseGroup(toks, pos);
    const den = parseGroup(toks, pos);
    return {
      children: [new MathFraction({
        numerator: num.children.length ? num.children : [new MathRun("")],
        denominator: den.children.length ? den.children : [new MathRun("")],
      })],
      text: `(${num.text})/(${den.text})`,
    };
  }
  if (name === "sqrt") {
    const deg = optionalArg(toks, pos);
    const g = parseGroup(toks, pos);
    const opts = { children: g.children.length ? g.children : [new MathRun("")] };
    if (deg && deg.children.length) opts.degree = deg.children;
    return { children: [new MathRadical(opts)], text: deg ? `${deg.text}√(${g.text})` : `√(${g.text})` };
  }
  if (NARY[name]) {
    // \sum_{...}^{...} 后面跟被求和式，交给序列层继续拼，这里只产出带上下限的算子
    let sub = null, sup = null;
    for (let guard = 0; guard < 2; guard++) {
      if (pos.i < toks.length && toks[pos.i].t === "_") { pos.i++; sub = parseGroup(toks, pos); }
      else if (pos.i < toks.length && toks[pos.i].t === "^") { pos.i++; sup = parseGroup(toks, pos); }
      else break;
    }
    // 🔥 只有下标时不能用 nary。docx 在缺上标时会输出 `<m:supHide m:val="1"/>`，
    // LibreOffice 处理该属性时把 `<m:e>`（被求和式）整个渲染成一个方框——
    // 生成的 XML 完全合规、Word 里也正常，但**转出来的 PDF 是坏的**，
    // 而 PDF 才是最终交付件。实测三式对照：`\sum_i y_i(t)` 出方框，
    // `\sum_{t=1}^{T} e_t`（上下标俱全）正常，`\prod_i`（走回退路径）也正常。
    // 故：上下标俱全才用 nary，只有下标时退回「∑ 带下标 + 被求和式跟随」的写法。
    if (sub && sup) {
      // 必须把被求和式喂给 nary：children 为空时 Word 会画一个虚线空占位框
      // （实测 `\sum_{m \prec i} x_m` 渲染成 `Σ ⬚ x_m`，被用户抓到）。
      // 取"下一个原子连同紧跟的上下标"作为被求和式——正好吃掉 x_m 而不会越界吞掉后面的 `+ y`。
      const body = parseAtomWithScripts(toks, pos);
      const opts = { children: body.children.length ? body.children : [new MathRun("")],
                     subScript: sub.children, superScript: sup.children };
      const node = name === "sum" ? new MathSum(opts) : new MathNary(NARY[name], opts);
      return { children: [node], text: `${NARY[name]}${body.text}` };
    }
    // 退化为「算子符号 + 上下标」的写法
    const sym = NARY[name];
    return wrapScripts([new MathRun(sym)], sym, sub, sup);
  }
  if (FUNCS.has(name)) {
    // 函数名直接当文本 run。原先用 MathFunction 包一个空 children，
    // Word 会在函数名后画一个虚线空占位框（`min ⬚ (…)`）——函数的实参本就
    // 跟在后面由序列层拼出来，这里不需要也不该再占一个空位。
    return { children: [new MathRun(name)], text: name, isFunc: true, funcName: name };
  }
  // 未知命令：原样当文本，不让整条公式崩掉（语法闸会按 supported_commands.json 报「渲染器不认」）
  return { children: [new MathRun(name)], text: name };
}

function wrapScripts(children, text, sub, sup) {
  if (sub && sup) {
    return {
      children: [new MathSubSuperScript({ children, subScript: sub.children, superScript: sup.children })],
      text: `${text}_${sub.text}^${sup.text}`,
    };
  }
  if (sub) return { children: [new MathSubScript({ children, subScript: sub.children })], text: `${text}_${sub.text}` };
  if (sup) return { children: [new MathSuperScript({ children, superScript: sup.children })], text: `${text}^${sup.text}` };
  return { children, text };
}

// 标识符尾巴：`SOC_{min}` 的下标应挂在整个 SOC 上而不是最后一个 C。
// 严格 LaTeX 只把 C 作基，但交底书里的 SOC / COP / SOH 都是整体符号，
// 按整体挂下标才是作者本意（本框架的公式源都是自己写的，口径可控）。
// 拉丁标识符优先；缓冲以希腊字母结尾时只取那一个字符——`R \eta_{cop}` 的下标属于 η 而不是 "Rη"。
// 上下标要挂在"缓冲里最后那个完整记号"上。
// 🔥 必须同时认**数字**：只认字母开头的标识符时，`0.0642^{2}` 的基会退化成
// `buf.slice(-1)` = "2"，于是 `0.064` 与 `2` 被切成两个 run——成稿里显示为
// `0.064 2²`（中间被 Word 撑出字距）。写作模块只能在文档侧规避成 `(0.0642)^{2}`。
// 顺序有意：先试数字（含小数点），再试字母标识符。
const TRAIL_NUM_RE = /\d+(?:\.\d+)?$/;
const TRAIL_IDENT_RE = /[A-Za-z][A-Za-z0-9]*$/;

/** 缓冲末尾的完整记号（数字或标识符）；都不匹配时退回最后一个字符。 */
function trailingToken(buf) {
  const m = TRAIL_IDENT_RE.exec(buf) || TRAIL_NUM_RE.exec(buf);
  return m ? m[0] : buf.slice(-1);
}

/** 解析序列：逐个原子，遇到 _ / ^ 就把前一个原子包成上下标 */
function parseSeq(toks, pos, stopAtBrace) {
  const children = [];
  let text = "";
  let prev = null;   // 上一个原子，供 _ ^ 附着
  let buf = "";      // 连续普通字符缓冲

  // 🔥 连续字符必须并进同一个 MathRun。
  // 逐字符各占一个 run 时，Word 会在 run 之间加字距，`SOC` 排成 `S O C`、
  // `\min(...)` 排成 `m i n (`——XML 里没有任何空格字符，靠查 <m:t> 空白
  // 根本发现不了，只有看渲染结果才暴露（实测被用户在成稿里指出）。
  const flushBuf = () => { if (buf) { children.push(new MathRun(buf)); text += buf; buf = ""; } };
  const flush = () => { if (prev) { children.push(...prev.children); text += prev.text; prev = null; } };

  while (pos.i < toks.length) {
    const tk = toks[pos.i];
    if (stopAtBrace && tk.t === "}") break;

    if (tk.t === "_" || tk.t === "^") {
      pos.i++;
      const script = parseGroup(toks, pos);
      let base;
      if (buf) {                       // 上下标挂在缓冲里的标识符尾巴上
        const ident = trailingToken(buf);         // 数字 / 标识符 / 希腊字母（退回尾字符）
        const head = buf.slice(0, buf.length - ident.length);
        if (head) { children.push(new MathRun(head)); text += head; }
        buf = "";
        base = { children: [new MathRun(ident)], text: ident };
      } else {
        base = prev || { children: [new MathRun("")], text: "" };
      }
      prev = null;
      let sub = null, sup = null;
      if (tk.t === "_") sub = script; else sup = script;
      // 紧接着的另一半（x_i^2）
      if (pos.i < toks.length && (toks[pos.i].t === "_" || toks[pos.i].t === "^")) {
        const t2 = toks[pos.i].t;
        pos.i++;
        const s2 = parseGroup(toks, pos);
        if (t2 === "_") sub = s2; else sup = s2;
      }
      prev = wrapScripts(base.children, base.text, sub, sup);
      continue;
    }

    // LaTeX 的空白只是分隔符，没有排版含义——数学排版器自己按算子决定间距。
    // 原先把它当字面空格 push 进去，Word 里就是一串真空格（显示为间隔点）。
    if (tk.t === "sp") { pos.i++; continue; }
    if (tk.t === "&") { pos.i++; continue; }      // 环境外的 & 忽略（环境内在 splitCells 已切走）

    if (tk.t === "ch") { flush(); buf += tk.v; pos.i++; continue; }

    flush();
    const atom = parseGroup(toks, pos);
    if (atom.simple) { buf += atom.text; continue; }   // 单字符符号并入缓冲
    flushBuf();
    prev = atom;
  }
  flush(); flushBuf();
  return { children, text };
}

/** 一个原子 + 紧跟其后的上下标（供 \sum 之类取被作用式用） */
function parseAtomWithScripts(toks, pos) {
  while (pos.i < toks.length && toks[pos.i].t === "sp") pos.i++;
  if (pos.i >= toks.length) return { children: [], text: "" };
  let atom = parseGroup(toks, pos);
  while (pos.i < toks.length && (toks[pos.i].t === "_" || toks[pos.i].t === "^")) {
    const t = toks[pos.i].t; pos.i++;
    const s = parseGroup(toks, pos);
    atom = t === "_" ? wrapScripts(atom.children, atom.text, s, null)
                     : wrapScripts(atom.children, atom.text, null, s);
  }
  return atom;
}

/**
 * 把一条公式源码变成 docx Math 对象。
 * 返回 { math, text, ok }——text 是纯文本近似，供对账与闸门统计用。
 */
/* ── 补丁 ①（0.2.0 从写作模块回灌）：n 元算符后紧跟 `\left` ─────────────
 * **缺陷**：`\sum`/`\int`/`\prod`/`\bigcup`/`\bigcap` 上下限俱全时，NARY 分支用
 * `parseAtomWithScripts` 取被作用式；而 `\left` 在 `NOOP_CMDS` 里返回空原子，于是
 * `\sum_{i=1}^{n}\left(1-x\right)^2` 的被求和式**是空的**（`<m:e><m:r><m:t></m:t></m:r></m:e>`）
 * → LibreOffice 渲成一个占位方块 □，而真正的括号项被甩到 Σ 外面。RMSPE 正是这个形态。
 *
 * **修法**：分析之前把 `\left<定界符> … \right<定界符>` 改写成一个普通 `{ … }` 组。
 * `\left`/`\right` 本来就只是定界符尺寸修饰、不产出内容，而 `{}` 是纯分组，
 * 所以在 nary 之外逐值等价；到了 nary 里，`parseGroup` 会把整个组当成一个原子吃进去——
 * 正好是被作用式。只在两者**数目相等**时改写；不等说明源码本身不配对，保持原行为。
 */
function normalizeLeftRight(toks) {
  let nl = 0, nr = 0;
  for (const t of toks) {
    if (t.t === "cmd" && t.v === "left") nl++;
    if (t.t === "cmd" && t.v === "right") nr++;
  }
  if (!nl || nl !== nr) return toks;
  const out = [];
  for (let i = 0; i < toks.length; i++) {
    const t = toks[i];
    if (t.t === "cmd" && (t.v === "left" || t.v === "right")) {
      const isLeft = t.v === "left";
      const d = toks[i + 1];
      // `\left.` `\right.` 的点是占位定界符，不能印出来
      const keep = d && !(d.t === "ch" && d.v === ".");
      if (isLeft) { out.push({ t: "{" }); if (keep) out.push(d); }
      else { if (keep) out.push(d); out.push({ t: "}" }); }
      if (d) i++;
      continue;
    }
    out.push(t);
  }
  return out;
}

/** 源码里渲染器不认的命令（不含反斜杠的名字数组）。清单由 supportedCommands() 出。 */
function unknownCommands(src) {
  const known = new Set(supportedCommands().commands);
  const out = [];
  const re = /\\([A-Za-z]+\*?)/g;
  let m;
  while ((m = re.exec(String(src))) !== null) if (!known.has(m[1])) out.push("\\" + m[1]);
  return [...new Set(out)];
}

/**
 * 把一条公式源码变成 docx Math 对象。
 * 返回 `{ math, text, ok, problems }`：
 *   ok        —— 解析没抛异常
 *   problems  —— **fail-loud 的依据**（0.2.0 新增）：[{kind, detail}]，
 *                kind ∈ parse_error | unknown_command | empty_slot
 *
 * 🔥 **调用方必须消费 `problems`。** 0.1.2 只有 `ok`，而且失败时静默降级成整条纯文本——
 * 于是成稿里印出几十处 `\mu`、Σ 后面挂一个 □，而渲染退出码是 0、测试全绿。
 * 这正是本模块在 `formula_kit/protocol.py` 里批评过的那种假绿。
 */
function parseFormula(src) {
  const source = String(src).trim();
  const problems = [];
  for (const u of unknownCommands(source)) {
    problems.push({ kind: "unknown_command", detail: u });
  }
  let result;
  try {
    const toks = normalizeLeftRight(tokenize(source));
    const seq = parseSeq(toks, { i: 0 }, false);
    const children = seq.children.length ? seq.children : [new MathRun(source)];
    result = { math: new DMath({ children }), text: seq.text || source, ok: true };
  } catch (e) {
    // 解析异常仍降级为纯文本公式对象（不让一条公式毁掉整篇渲染），
    // 但**记进 problems**，由调用方决定报不报。
    result = { math: new DMath({ children: [new MathRun(source)] }), text: source, ok: false,
               error: e && e.message ? e.message : String(e) };
    problems.push({ kind: "parse_error", detail: result.error });
  }
  result.problems = problems;
  return result;
}

/** 渲染一条公式并检出**渲染后**才暴露的毛病（空槽位、占位符），供 fail-loud 用。 */
async function diagnose(src) {
  const r = parseFormula(src);
  const problems = r.problems.slice();
  let xml = "";
  try {
    xml = await toOmmlXml(src);
  } catch (e) {
    problems.push({ kind: "parse_error", detail: "渲染 OMML 失败：" + (e && e.message ? e.message : e) });
  }
  // 空的 `<m:t></m:t>` 或 `<m:t/>` 在 LibreOffice 里就是那个占位方块
  const empties = (xml.match(/<m:t><\/m:t>|<m:t\/>/g) || []).length;
  if (empties) problems.push({ kind: "empty_slot", detail: empties + " 个空数学 run（会渲成占位方块 □）" });
  for (const ch of ["□", "◌"]) {
    if (xml.includes(ch)) problems.push({ kind: "empty_slot", detail: "OMML 里出现占位字符 " + ch });
  }
  return { ...r, xml, problems };
}

/** 渲染器认识的全部命令（不含反斜杠）。语法闸据此报「渲染器不认的命令」（提示级） */
function supportedCommands() {
  const names = new Set([
    ...Object.keys(GREEK), ...Object.keys(SYMBOLS), ...FUNCS, ...SPACING_CMDS, ...NOOP_CMDS,
    ...FONT_CMDS, "operatorname*", ...Object.keys(ACCENTS), ...Object.keys(LINE_ACCENTS),
    ...Object.keys(NARY), ...STRUCTURAL, "\\",
  ]);
  return { commands: [...names].sort(), environments: Object.keys(ENVIRONMENTS).sort() };
}

/** 极简 zip 读取（只为取 document.xml；docx 由 Packer 产出，结构可控，从中央目录取大小） */
function readZipEntries(buf) {
  const zlib = require("zlib");
  const out = {};
  const eocd = buf.lastIndexOf(Buffer.from([0x50, 0x4b, 0x05, 0x06]));
  if (eocd < 0) return out;
  const cdOffset = buf.readUInt32LE(eocd + 16);
  let q = cdOffset;
  while (q + 46 <= buf.length && buf.readUInt32LE(q) === 0x02014b50) {
    const method = buf.readUInt16LE(q + 10);
    const csize = buf.readUInt32LE(q + 20);
    const n = buf.readUInt16LE(q + 28), x = buf.readUInt16LE(q + 30), c = buf.readUInt16LE(q + 32);
    const local = buf.readUInt32LE(q + 42);
    const name = buf.slice(q + 46, q + 46 + n).toString("utf8");
    const ln = buf.readUInt16LE(local + 26), lx = buf.readUInt16LE(local + 28);
    const start = local + 30 + ln + lx;
    const data = buf.slice(start, start + csize);
    out[name] = method === 8 ? zlib.inflateRawSync(data).toString("utf8") : data.toString("utf8");
    q += 46 + n + x + c;
  }
  return out;
}

/** 把一条公式渲染成一段 docx，返回 document.xml 里的 `<m:oMath>…</m:oMath>` 片段（测试与目视核对用） */
async function toOmmlXml(src) {
  const { Document, Packer, Paragraph } = D;
  const { math } = parseFormula(src);
  const doc = new Document({ sections: [{ children: [new Paragraph({ children: [math] })] }] });
  const buf = await Packer.toBuffer(doc);
  const xml = readZipEntries(buf)["word/document.xml"] || "";
  const m = /<m:oMath>[\s\S]*?<\/m:oMath>/.exec(xml);
  return m ? m[0] : xml;
}

module.exports = { parseFormula, diagnose, unknownCommands, tokenize, supportedCommands, toOmmlXml,
                   MathDelimiter, MathEqArray, MathMatrix, MathNary };

if (require.main === module) {
  const argv = process.argv.slice(2);
  if (argv[0] === "--dump") {
    process.stdout.write(JSON.stringify(supportedCommands(), null, 1) + "\n");
  } else if (argv[0] === "--xml") {
    toOmmlXml(argv.slice(1).join(" ")).then(x => process.stdout.write(x + "\n"))
      .catch(e => { process.stderr.write(String(e.stack || e) + "\n"); process.exit(2); });
  } else if (argv[0] === "--text") {
    process.stdout.write(parseFormula(argv.slice(1).join(" ")).text + "\n");
  } else if (argv[0] === "--check") {
    // fail-loud：解析失败 / 清单外命令 / 空槽位 → 非零退出并指出「文件:行 + 原始片段」。
    // `--allow-degrade` 是**显式**旁路（照旧降级为纯文本并返 0），缺省没有旁路——
    // 静默降级产出的是成稿里的乱码，而那正是 0.1.2 让所有缺陷漏网的原因。
    const allow = argv.includes("--allow-degrade");
    const files = argv.slice(1).filter(a => !a.startsWith("--"));
    if (!files.length) {
      process.stderr.write("用法：node formula.js --check <md 或 txt 文件…> [--allow-degrade]\n");
      process.exit(2);
    }
    const fs2 = require("fs");
    (async () => {
      const bad = [];
      for (const f of files) {
        let lines;
        try { lines = fs2.readFileSync(f, "utf-8").split("\n"); }
        catch (e) { bad.push({ where: f, expr: "", why: "读不出：" + e.message }); continue; }
        // 两种源码形态：```formula 围栏的首行算式、以及行内 $…$
        let inFence = false, fenceAt = 0;
        for (let i = 0; i < lines.length; i++) {
          const ln = lines[i];
          const fence = /^```\s*(.*)$/.exec(ln);
          if (fence) {
            if (!inFence && /^formula\b/i.test(fence[1].trim())) { inFence = true; fenceAt = i + 1; continue; }
            if (inFence) { inFence = false; continue; }
            continue;
          }
          const exprs = [];
          if (inFence && i === fenceAt) exprs.push(ln.trim());
          else if (!inFence) for (const m of ln.matchAll(/\$([^$\n]+)\$/g)) exprs.push(m[1]);
          for (const e of exprs) {
            if (!e) continue;
            const d = await diagnose(e);
            for (const pr of d.problems) {
              bad.push({ where: f + ":" + (i + 1), expr: e, why: pr.kind + " — " + pr.detail });
            }
          }
        }
      }
      if (!bad.length) { process.stdout.write("✅ 公式检查通过：" + files.length + " 个文件\n"); process.exit(0); }
      for (const b of bad) {
        process.stderr.write("❌ " + b.where + "  " + b.why + "\n");
        if (b.expr) process.stderr.write("   源码：" + b.expr + "\n");
      }
      process.stderr.write("合计 " + bad.length + " 处。"
        + (allow ? "（--allow-degrade 已开，按 0 退出）\n" : "加 --allow-degrade 可显式放行（会逐字打印源码到成稿）。\n"));
      process.exit(allow ? 0 : 2);
    })().catch(e => { process.stderr.write(String(e.stack || e) + "\n"); process.exit(2); });
  } else {
    process.stderr.write("用法：node formula.js --dump | --xml <latex> | --text <latex> | --check <文件…>\n");
    process.exit(2);
  }
}
