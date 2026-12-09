/**
 * 通用标书 docx 生成器（配置驱动）
 * 用法: node scripts/generate_docx.js <文件编号>
 *   例: node scripts/generate_docx.js 28
 *
 * 通用引擎：读取 config/运行时配置.json（或 项目配置.json + presets/{电网}.json 合并）。
 * 格式参数来自 presets/南网.json | presets/国网.json，可由 parse_template 从标书模板覆盖。
 *
 * 全书自动编号（无需在 md 里手写编号，作者只管层级 ##/###/####）：
 *   章标题格式由配置决定：南网例（三）服务方案；国网例第 二 章 技术部分
 *   ## / #  → 章号.n                                   例：3.1 项目理解
 *   ###     → 章号.n.m                                 例：3.1.1 项目背景
 *   ####    → 章号.n.m.k                             例：3.1.1.1 子模块
 *   #####   → 章号.n.m.k.j                           例：3.1.1.1.1 子功能
 *   [IMAGE: 描述 | 图名]  → 图注自动编号 图章号-序       例：图3-1 图名（图编号在图下方）
 *   [TABLE: 表名]         → 表注自动编号 表章号-序       例：表3-1 表名（表编号在表上方）
 *   作者若在标题/图名/表名里写了旧编号（一、/1.1/图1-1 等）会被自动剥除后重新编号。
 *
 * 格式实测基准（同类型标书成品）：正文宋体小四/行距360(1.5倍)/首行缩进2字；
 *   表头底色读 格式.表头底色（南网预设 DEEAF6，认可稿某能源实测；缺省 D8D8D8）、单元格垂直居中、段前6磅、左右内边距、列宽按内容、长句列左对齐；
 *   图编号在图下方、表编号在表上方。
 */

const fs = require("fs");
const { parseFormula } = require("./formula.js");
const path = require("path");
const crypto = require("crypto");
const JSZip = require("jszip");        // docx 自带依赖；生成后用它写入 docx 不暴露的 docGrid

// ── 覆盖守卫 ─────────────────────────────────────────────────────────────
// 实测踩过两次：用户把批注过的 docx 放回 输出/，脚本按原名直接覆盖，改动全没。
// 自动备份能救回来，但用户看到的是"我的十条意见没了"。所以在写入前拦一道：
// 只有本脚本自己产出的文件才准覆盖；来路不明的一律拒绝，除非显式 FORCE_OVERWRITE=1。
const REGISTRY = ".built_by_harness.json";
// 台账放配置目录而非输出目录——输出/ 只放交付物，台账是过程数据
const registryPath = () => path.join(projectDir("配置"), REGISTRY);
const md5 = (p) => crypto.createHash("md5").update(fs.readFileSync(p)).digest("hex");

/**
 * 覆盖守卫已移交 `release.py`。
 *
 * 它原先长在这里，检查的是生成器即将写入的 `outFile`。2026-08-20 把生成目标
 * 改成暂存目录后，这个守卫检查的就成了**每次都全新的暂存件**——
 * 永远放行，等于失去保护对象。真正需要守卫的是原子移入前的 `输出/` 目标，
 * 那一步只发生在 release 里，守卫也就必须在那里。
 *
 * 一并删掉的还有 `FORCE_OVERWRITE=1` 旁路：它与「不提供强制覆盖旁路」直接矛盾。
 * 守卫拦住时唯一出路是走意见回流把改动收回源文件。
 */

function recordBuilt(outFile) {
  const reg = registryPath();
  let hashes = [];
  try { hashes = JSON.parse(fs.readFileSync(reg, "utf-8")).hashes || []; } catch { /* 新建 */ }
  hashes.push(md5(outFile));
  fs.writeFileSync(reg, JSON.stringify({ 说明: "本脚本产出过的 docx 指纹，用于覆盖守卫", hashes: hashes.slice(-40) }, null, 1));
}
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  Header, Footer, AlignmentType, HeadingLevel,
  BorderStyle, WidthType, ShadingType, PageNumber, VerticalAlign, ImageRun,
  Math: DocxMath, MathRun, MathSubScript,
} = require("docx");

// ─── 配置加载（预设 + 格式配置 + 项目配置）────────────────────────────────────

const ROOT = path.resolve(__dirname, "..", "..");      // harness 根（lib/scripts → repo 根；框架层，所有项目共享 presets）
// 活动项目根：读 .current_project；不存在/失效则回退 ROOT（兼容旧单项目布局）
function dataRoot() {
  const cp = path.join(ROOT, ".current_project");
  if (fs.existsSync(cp)) {
    const p = path.resolve(ROOT, fs.readFileSync(cp, "utf-8").trim());
    if (fs.existsSync(p)) return p;
  }
  return ROOT;
}
const DATA_ROOT = dataRoot();

// 目录别名兼容层：新项目用中文目录（配置/输入/…），老项目用英文（config/inputs/…）。
// 实测事故：skill 闸往 config/ 落了个 ack 文件，凭空造出一个空的 config/，
// 把真正的 配置/ 顶掉，出件直接报"缺章节段"。所以不能只按名字挑——
// 候选里优先取"存在且非空"的那个，两个都非空时按下表次序（中文在前）。
// 本表须与 lib/scripts/_paths.py 的 _DIR_ALIASES 保持同步。
const DIR_ALIASES = {
  配置: ["配置", "config"], 输入: ["输入", "inputs"], 工具: ["工具", "tools"],
  草稿: ["草稿"], 输出: ["输出"], 预处理: ["预处理"], 素材库: ["素材库"], 备份: ["备份"], 中间件: ["中间件"],
};
function projectDir(kind) {
  const cands = DIR_ALIASES[kind] || [kind];
  const exists = cands.filter(c => {
    const p = path.join(DATA_ROOT, c);
    return fs.existsSync(p) && fs.statSync(p).isDirectory();
  });
  const nonEmpty = exists.find(c => fs.readdirSync(path.join(DATA_ROOT, c)).some(f => !f.startsWith(".")));
  return path.join(DATA_ROOT, nonEmpty || exists[0] || cands[0]);
}
const CONFIG_DIR = projectDir("配置");
const PRESETS_DIR = path.join(ROOT, "assets", "presets");

function deepMerge(base, override) {
  const out = { ...base };
  for (const [k, v] of Object.entries(override || {})) {
    if (v && typeof v === "object" && !Array.isArray(v) && typeof out[k] === "object" && !Array.isArray(out[k])) {
      out[k] = deepMerge(out[k], v);
    } else {
      out[k] = v;
    }
  }
  return out;
}

function loadMergedConfig() {
  // 始终按 预设 + 格式配置 + 项目配置 现合并（项目配置最后覆盖，可携带 格式 覆盖块）。
  // 不再盲读 运行时配置.json 缓存——它易与项目配置脱节，是历史"串味/格式错"的根源。
  const projPath = path.join(CONFIG_DIR, "项目配置.json");
  const proj = fs.existsSync(projPath) ? JSON.parse(fs.readFileSync(projPath, "utf-8")) : {};
  const grid = proj.电网 || "南网";
  const presetPath = path.join(PRESETS_DIR, `${grid}.json`);
  const preset = fs.existsSync(presetPath) ? JSON.parse(fs.readFileSync(presetPath, "utf-8")) : {};
  const fmtPath = path.join(CONFIG_DIR, "格式配置.json");
  const fmt = fs.existsSync(fmtPath) ? JSON.parse(fs.readFileSync(fmtPath, "utf-8")) : {};
  return deepMerge(deepMerge(preset, fmt), proj);
}

const CFG = loadMergedConfig();
const FMT = CFG.格式 || {};

// docx-js 不认 { name, eastAsia }，必须用显式四字段键
const FONT_BODY = FMT.正文字体 || { ascii: "Times New Roman", hAnsi: "Times New Roman", eastAsia: "宋体", cs: "Times New Roman" };
const FONT_HEADING = FMT.标题字体 || { ascii: "宋体", hAnsi: "宋体", eastAsia: "宋体", cs: "宋体" };
const CONTENT_WIDTH = FMT.内容区宽度 || 8306;
const LINE_BODY = FMT.正文行距 || 360;
const BODY_INDENT = FMT.正文首行缩进 || 482;
const CELL_BEFORE = FMT.单元格段前 || 120;
const TABLE_HEADER_FILL = FMT.表头底色 || "D8D8D8";
const LINE_TABLE_HEADER = FMT.表头行距 || 360;   // 表头行：1.5 倍
const LINE_TABLE_DATA = FMT.表数据行距 || 240;   // 表数据行：1 倍
const PAGE_MARGINS = FMT.页边距 || { top: 1440, right: 1800, bottom: 1440, left: 1800, footer: 992 };
const CHAPTER_ALIGN = (FMT.章标题对齐 || "center") === "left" ? AlignmentType.LEFT : AlignmentType.CENTER;
const CELL_MARGIN = { top: 40, bottom: 40, left: 108, right: 108 };

// 图宽档位：想压页数只能删图，不能把图排小——图宽固定按版心宽，是 4.1 篇幅算术里最刚性的一项
// （见 docs/harness问题清单_2026-09-07.md 5.3）。这里补一个全局缩放比例，默认 1.0 = 占满版心，
// 与既有行为完全一致；合法区间 [0.3, 1.0]（低于 0.3 图太小失去可读性，高于 1.0 会超出版心）。
// 越界直接报错退出，不做静默钳制——钳制会让"设了比例但没看出效果"式的沉默失效再犯一次。
const IMG_WIDTH_RATIO = (() => {
  const v = FMT.图宽比例;
  if (v === undefined || v === null) return 1.0;
  if (typeof v !== "number" || !(v >= 0.3 && v <= 1.0)) {
    console.error(`❌ 格式.图宽比例 越界，须在 [0.3, 1.0] 区间内，当前为 ${JSON.stringify(v)}`);
    process.exit(2);
  }
  return v;
})();

function formatChapterHeading(chap) {
  // 章级可用 章标题格式 覆盖全局模板——摘要、前言这类无序号章节用 "{标题}" 即可。
  const tpl = chap.章标题格式 || CFG.章标题格式 || "（{中文编号}）{标题}";
  const out = tpl
    .replace("{节编号}", chap.节编号 || String(chap.章号))
    .replace("{中文编号}", chap.中文编号 || "")
    .replace("{标题}", chap.标题);
  // 中文编号为空时模板会留下悬空的分隔符（如 "、管理层摘要""（）摘要"），在此清理
  return out.replace(/^[（(]\s*[)）]\s*/, "").replace(/^[、.．·\s]+/, "").trim();
}

function numberPrefix(chap) {
  if (CFG.编号体系 === "arabic_section" && chap.节编号) return chap.节编号;
  return String(chap.章号);
}

function figTablePrefix(chap) {
  if (chap.节编号) return chap.节编号;
  return String(chap.章号);
}

// ─── 编号工具 ─────────────────────────────────────────────────────────────────

/** 剥除标题文本开头的旧编号：一、 / （一） / 1.1 / 1.2.3 / 1、 / （1） 等 */
function stripLeadNum(t) {
  return String(t)
    .replace(/^\s*（[一二三四五六七八九十0-9]+）\s*/, "")
    .replace(/^\s*[一二三四五六七八九十]+[、.．]\s*/, "")
    .replace(/^\s*\d+(\.\d+)*[、.．\s]\s*/, "")
    .trim();
}
/** 剥除图/表名开头的旧编号或裸"图/表"前缀：图1-1 / 表 3-2 / 图5.6-V / 图5.6-1 / "图 总体架构" 等 */
function stripLeadFigTbl(t) {
  return String(t)
    // 章号可带小数点(图5.6-)、序号可为数字或字母(-1 / -V)：覆盖 图X-Y、图5.6-1、图5.6-V 各式手写编号
    .replace(/^\s*[图表]\s*[\d一二三四五六七八九十]+(\.\d+)*\s*[-－—]\s*[0-9A-Za-z]+[\s　.]*/, "")
    .replace(/^\s*[图表][\s　]+/, "")                                            // 裸"图 "/"表 "前缀
    .trim();
}

// ─── 段落辅助 ─────────────────────────────────────────────────────────────────

function body(text) {
  return new Paragraph({
    spacing: { line: LINE_BODY, lineRule: "auto", after: 0 },
    indent: { firstLine: BODY_INDENT, firstLineChars: 200 },
    alignment: AlignmentType.JUSTIFIED,
    children: [new TextRun({ text, font: FONT_BODY, size: 24 })],
  });
}

/** 公式行：居中、不首行缩进、与正文同字号。用于 ``` 围栏内的算式与符号定义。 */
function formulaLine(text) {
  return new Paragraph({
    spacing: { line: LINE_BODY, lineRule: "auto", after: 0 },
    indent: { firstLine: 0 },
    alignment: AlignmentType.CENTER,
    children: parseInline(text, { font: FONT_BODY, size: 24 }),
  });
}

// ─── 公式块（docx-cn 体例）────────────────────────────────────────────────────
// 中文技术文档的公式不是一行居中文字，而是一个无框线表格：
//   行0：[居中算式（OMML，真数学域）] [式（N）]
//   行1：其中：
//   行2+：符号——说明
// 用表格而非制表位，是为了让式号稳定贴右、算式稳定居中，且不受正文缩进影响。
const NB = { style: BorderStyle.NONE, size: 0, color: "FFFFFF" };
// 边框必须连 insideHorizontal/insideVertical 一起给：只给四周时 docx-js 仍会画默认内框线（实测踩过）
const NO_BORDERS = { top: NB, bottom: NB, left: NB, right: NB, insideHorizontal: NB, insideVertical: NB };

/** 把 X_sub 形式的标识符转成真下标；其余字符原样进 OMML */
function mathChildren(expr) {
  const out = [];
  // 下标段允许再含下划线：P_grid_max 过去只吃到 P_grid，剩下的 "_max" 原样漏进算式。
  const re = /([A-Za-zΑ-ω][A-Za-z0-9Α-ω]*)_([A-Za-z0-9Α-ω]+(?:_[A-Za-z0-9Α-ω]+)*)/g;
  let last = 0, m;
  const plain = (s) => { if (s) out.push(new MathRun(s)); };
  while ((m = re.exec(expr)) !== null) {
    plain(expr.slice(last, m.index));
    out.push(new MathSubScript({ children: [new MathRun(m[1])], subScript: [new MathRun(subText(m[2]))] }));
    last = m.index + m[0].length;
  }
  plain(expr.slice(last));
  return out.length ? out : [new MathRun(expr)];
}

/** 符号定义行：符号（斜体，下标真下标）——说明（正体） */
function symbolRuns(sym, desc) {
  const runs = [];
  const m = sym.match(/^([^_]+)_(.+)$/);
  const it = (t, sub) => new TextRun({ text: t, font: FONT_BODY, size: 21, italics: true, subScript: !!sub });
  if (m) { runs.push(it(m[1])); runs.push(it(subText(m[2]), true)); }
  else runs.push(new TextRun({ text: sym, font: FONT_BODY, size: 21, italics: /^[A-Za-z]/.test(sym) }));
  runs.push(new TextRun({ text: `——${desc}`, font: FONT_BODY, size: 21 }));
  return runs;
}

function formulaCell(children, width, span) {
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    columnSpan: span,
    verticalAlign: VerticalAlign.CENTER,
    margins: { top: 20, bottom: 20, left: 0, right: 0 },
    children,
  });
}

/**
 * fenceLines 形如：
 *   P_bound=P_grid+P_re−P_reserve      ← 首行是算式
 *   P_bound|当前时刻供电保障边界（kW）   ← 其后每行 符号|说明
 * label 支持两种写法：
 *   "4-1"          → 右列渲染「式（4-1）」（编号式，旧口径）
 *   "供电保障边界式" → 右列渲染该名称（命名式）
 * 命名式系用户 2026-08-18 要求："不要出现章节号和公式号，给公式取名称"。
 * 编号在报告里要求读者回翻才知道指什么，名称自解释——与交叉引用不写章号是同一条道理。
 * 留空则右列不出内容（用于代入行）。
 */
/** 拆 ```formula 的 label：`4-1 | 供电保障边界` → {number:"4-1", name:"供电保障边界"} */
function parseFormulaMeta(label) {
  const raw = String(label || "").trim();
  if (!raw) return { number: "", name: "" };
  const k = raw.indexOf("|");
  if (k < 0) return { number: raw, name: "" };
  return { number: raw.slice(0, k).trim(), name: raw.slice(k + 1).trim() };
}

/**
 * 算式 → OMML。优先走 LaTeX 子集解析器（分式/求和上下限/根式/上下标/希腊字母），
 * 解析失败时退回只认下标的老路径——退化好过整条公式变成占位框。
 */
function buildMath(expr) {
  try {
    const r = parseFormula(expr);
    if (r && r.math) return r.math;
  } catch (e) {
    console.warn(`⚠️  公式解析失败，退回纯文本渲染：${expr.slice(0, 40)}（${e.message}）`);
  }
  return new DocxMath({ children: mathChildren(expr) });
}

function formulaBlock(fenceLines, label) {
  const body_ = fenceLines.map(l => l.trim()).filter(Boolean);
  if (!body_.length) return null;
  const expr = body_[0];
  const syms = body_.slice(1).map(l => {
    const k = l.indexOf("|");
    return k < 0 ? null : [l.slice(0, k).trim(), l.slice(k + 1).trim()];
  }).filter(Boolean);

  // label 形如 `4-1 | 供电保障边界`：编号进标号位、名称只给检查器用，不进版面。
  // 必须先拆再判——旧实现对完整串做 /^\d+[-—]\d+$/ 测试，
  // `4-1 | 供电保障边界` 会被整体判成"非数字名称"原样写进右列。
  const { number, name } = parseFormulaMeta(label);
  void name;                       // 名称由 check_report_style 的引出句检查消费
  const isNum = /^\d+[-—]\d+$/.test(number);
  const labelText = !number ? "" : (isNum ? `式（${number}）` : number);
  const NUM_W = !labelText ? 600 : Math.min(3200, Math.max(1100, dispLen(labelText) * 120 + 260));
  const EXPR_W = CONTENT_WIDTH - NUM_W;
  const para = (children, align, leftIndent) => new Paragraph({
    alignment: align, spacing: { line: LINE_BODY, lineRule: "auto", after: 0 },
    indent: { firstLine: 0, left: leftIndent || 0 }, children,
  });

  const rows = [new TableRow({
    children: [
      formulaCell([para([buildMath(expr)], AlignmentType.CENTER)], EXPR_W),
      formulaCell([para(labelText ? [new TextRun({ text: labelText, font: FONT_BODY, size: 21 })] : [], AlignmentType.RIGHT)], NUM_W),
    ],
  })];
  if (syms.length) {
    rows.push(new TableRow({ children: [formulaCell([para([new TextRun({ text: "其中：", font: FONT_BODY, size: 21 })], AlignmentType.LEFT)], CONTENT_WIDTH, 2)] }));
    for (const [s, d] of syms)
      rows.push(new TableRow({ children: [formulaCell([para(symbolRuns(s, d), AlignmentType.LEFT, 480)], CONTENT_WIDTH, 2)] }));
  }
  return new Table({ width: { size: CONTENT_WIDTH, type: WidthType.DXA }, columnWidths: [EXPR_W, NUM_W], borders: NO_BORDERS, rows });
}

function listItem(text, level = 0) {
  const leftIndent = 482 + level * 360;
  return new Paragraph({
    spacing: { line: LINE_BODY, lineRule: "auto", after: 0 },
    indent: { left: leftIndent, firstLine: 0 },
    alignment: AlignmentType.JUSTIFIED,
    children: [new TextRun({ text, font: FONT_BODY, size: 24 })],
  });
}

/** 章标题：（中文编号）标题。居中、小三、加粗。
 *  单文件模式下每章另起一页（首章除外）——用户批注「后续章节末可以加一个分页符」。
 *  分页放在"下一章标题之前"而不是"上一章正文之后"，是因为末尾插空段会在
 *  目录与页码上留一个空行，而 pageBreakBefore 由标题自己携带，改章序也不会错位。 */
function chapterTitle(text, breakBefore = false) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_1,
    alignment: CHAPTER_ALIGN,
    spacing: { line: 360, lineRule: "auto", before: FMT.章标题段前 ?? 0, after: FMT.章标题段后 ?? 120 },
    pageBreakBefore: breakBefore,
    children: [new TextRun({ text, font: FONT_HEADING, bold: true, size: FMT.章标题字号 || 30 })],
  });
}
/** 节标题 章号.n（四号，加粗，左对齐） */
function sectionH(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_2,
    alignment: AlignmentType.LEFT,
    spacing: { line: 360, lineRule: "auto", before: 120, after: 60 },
    children: [new TextRun({ text, font: FONT_BODY, bold: true, size: FMT.节标题字号 || 28 })],
  });
}
/** 子节标题 章号.n.m（小四，加粗，左对齐） */
function subSectionH(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_3,
    alignment: AlignmentType.LEFT,
    spacing: { line: 360, lineRule: "auto", before: 60, after: 60 },
    children: [new TextRun({ text, font: FONT_BODY, bold: true, size: FMT.子节标题字号 || 24 })],
  });
}
/** 子模块标题 章号.n.m.k（第4级，小四加粗黑） */
function subModuleH(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_4,
    alignment: AlignmentType.LEFT,
    spacing: { line: 360, lineRule: "auto", before: 60, after: 60 },
    children: [new TextRun({ text, font: FONT_BODY, bold: true, size: 24, color: "000000" })],
  });
}

/** 子功能标题 章号.n.m.k.j（第5级，小四加粗黑） */
function subFunctionH(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_5,
    alignment: AlignmentType.LEFT,
    spacing: { line: 360, lineRule: "auto", before: 60, after: 60 },
    children: [new TextRun({ text, font: FONT_BODY, bold: true, size: 24, color: "000000" })],
  });
}

/** 图片占位符（灰框）+ 图注（图编号在图下方）
 *
 * 口径同 docx-cn skill 的 createImagePlaceholder：单段、居中、细灰框、浅灰底，
 * 框内写 `（描述：…）`。**描述要详到能直接拿去生图**，不是「架构图」三个字。
 * 旧写法输出 `[IMAGE: …]`——那是源码标记语法漏进交付件，读者会当成没渲染出来的错误。
 * 只需与正文区别开，不撑高度：占位块撑开反而打乱版面，替换真图时也对不上位置。
 */
function imagePlaceholder(desc, caption) {
  const BOX = { style: BorderStyle.SINGLE, size: 1, color: "CCCCCC", space: 1 };
  const els = [
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { before: 120, after: caption ? 0 : 120 },
      border: { top: BOX, bottom: BOX, left: BOX, right: BOX },
      shading: { type: ShadingType.CLEAR, fill: "F0F0F0" },
      children: [new TextRun({ text: `（描述：${desc}）`, font: FONT_BODY, size: 21, color: "666666" })],
    }),
  ];
  if (caption) {
    els.push(new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { before: 60, after: 120 },
      children: [new TextRun({ text: caption, font: FONT_BODY, size: 21, bold: true })],
    }));
  }
  return els;
}

// 读 PNG/JPEG 真实像素尺寸（嵌图按真实宽高比缩放，不写死 16:9）。读不出返回 null。
function getImageSize(buf) {
  if (buf.length >= 24 && buf.toString("ascii", 1, 4) === "PNG") {
    return { w: buf.readUInt32BE(16), h: buf.readUInt32BE(20) };
  }
  if (buf.length >= 4 && buf[0] === 0xff && buf[1] === 0xd8) {
    let off = 2;
    while (off + 9 < buf.length) {
      if (buf[off] !== 0xff) { off++; continue; }
      const marker = buf[off + 1];
      if (marker >= 0xc0 && marker <= 0xcf && marker !== 0xc4 && marker !== 0xc8 && marker !== 0xcc) {
        return { h: buf.readUInt16BE(off + 5), w: buf.readUInt16BE(off + 7) };
      }
      off += 2 + buf.readUInt16BE(off + 2);
    }
  }
  return null;
}

// 真实素材直插：把素材库里的截图/图片按真实宽高比嵌入（最大宽 600px≈正文宽）。
// 素材缺失时优雅降级为占位框 + 告警，不让整篇渲染崩。
// widthRatio：单图覆盖比例（来自 [IMAGE_ASSET: 路径 | 图名 | 宽=0.6]），
// 优先于全局 IMG_WIDTH_RATIO；省略或越界则退回全局比例。占位框（素材缺失兜底、
// [IMAGE:] 描述框）是纯文字，不吃这个比例。
function imageEmbed(absPath, caption, widthRatio) {
  let buf;
  try { buf = fs.readFileSync(absPath); }
  catch (e) {
    console.warn(`⚠️ 素材缺失，改用占位框: ${absPath}`);
    return imagePlaceholder(`素材缺失：${path.basename(absPath)}（请将真实截图放入素材库后重渲染）`, caption);
  }
  const size = getImageSize(buf);
  let ratio = (typeof widthRatio === "number" && widthRatio >= 0.3 && widthRatio <= 1.0) ? widthRatio : IMG_WIDTH_RATIO;
  // 图宽下限（格式配置.图宽下限，缺省 1.0）：防止为压页数把插图缩成小图，标书式插图应占满版心。
  // 2026-10-21 用户原话："别为了页码要求，把图全部缩小啊"。确需小图时在项目里调低并说明理由。
  ratio = Math.max(ratio, typeof FMT.图宽下限 === "number" ? FMT.图宽下限 : 1.0);
  // 图宽上限按版心宽动态推算，避免越界：CONTENT_WIDTH(twips)/1440*96=版心像素宽，留 8px 安全边；
  // 再乘图宽比例（全局档位或单图覆盖）。ratio=1.0 时与原逻辑完全一致。
  const baseMaxW = Math.max(120, Math.floor(CONTENT_WIDTH / 15) - 8);
  const maxW = Math.max(60, Math.round(baseMaxW * ratio));
  let w = maxW, h = Math.round((maxW * 9) / 16);
  if (size && size.w && size.h) { w = Math.min(maxW, size.w); h = Math.round((w * size.h) / size.w); }
  const els = [new Paragraph({
    alignment: AlignmentType.CENTER,
    spacing: { before: 120, after: caption ? 0 : 120 },
    children: [new ImageRun({ data: buf, transformation: { width: w, height: h } })],
  })];
  if (caption) {
    els.push(new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { before: 60, after: 120 },
      children: [new TextRun({ text: caption, font: FONT_BODY, size: 21, bold: true })],
    }));
  }
  return els;
}

/** 表注（放表格上方），居中、五号、加粗；与下方表格同页（keepNext），不让表题单独落在上一页 */
function tableCaption(caption) {
  return new Paragraph({
    keepNext: true,
    keepLines: true,
    alignment: AlignmentType.CENTER,
    spacing: { before: 120, after: 60 },
    children: [new TextRun({ text: caption, font: FONT_BODY, size: 21, bold: true })],
  });
}

const TABLE_BORDERS = {
  top:    { style: BorderStyle.SINGLE, size: 4, color: "auto" },
  bottom: { style: BorderStyle.SINGLE, size: 4, color: "auto" },
  left:   { style: BorderStyle.SINGLE, size: 4, color: "auto" },
  right:  { style: BorderStyle.SINGLE, size: 4, color: "auto" },
  insideHorizontal: { style: BorderStyle.SINGLE, size: 4, color: "auto" },
  insideVertical:   { style: BorderStyle.SINGLE, size: 4, color: "auto" },
};

/** 表头单元格：灰底、加粗、水平+垂直居中、段前6磅、内边距 */
function headerCell(text, width) {
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    shading: { fill: TABLE_HEADER_FILL, type: ShadingType.CLEAR },
    verticalAlign: VerticalAlign.CENTER,
    margins: CELL_MARGIN,
    children: [new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { line: LINE_TABLE_HEADER, lineRule: "auto", before: CELL_BEFORE, after: 0 },
      children: parseInline(text, { size: 21, bold: true }),
    })],
  });
}

// 现金流类表格的数值着色：负数红、正数蓝。只在表注显式声明 [TABLE: 名 | 数值着色]
// 的表上生效——全局着色会把"占比 35%""2,400 架"这类中性数字也染上，反而干扰阅读。
const numColor = (s) => {
  const t = String(s).replace(/[,，\s]/g, "").replace(/\*\*/g, "");
  if (!/^[−–\-+]?\d+(\.\d+)?%?$/.test(t)) return null;
  return /^[−–\-]/.test(t) ? "C00000" : "1F4E79";
};

/** 内容单元格：垂直居中、段前6磅、内边距；长文本列左对齐、短列居中 */
function bodyCell(text, width, align = AlignmentType.CENTER, colorNums = false) {
  const c = colorNums ? numColor(text) : null;
  const children = c
    ? [new TextRun({ text: String(text).replace(/\*\*/g, ""), font: FONT_BODY, size: 21, color: c })]
    : parseInline(text, { size: 21 });
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    verticalAlign: VerticalAlign.CENTER,
    margins: CELL_MARGIN,
    children: [new Paragraph({
      alignment: align,
      spacing: { line: LINE_TABLE_DATA, lineRule: "auto", before: CELL_BEFORE, after: 0 },
      indent: { firstLine: 0 },
      children,
    })],
  });
}

// ─── Markdown 解析器（带全书自动编号） ─────────────────────────────────────────

function parseMd(lines, ctx) {
  // ctx: { 章号, n2, n3, fig, tbl }
  const elements = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i].trimEnd();

    if (!line.trim()) { i++; continue; }            // 空行跳过
    if (/^---+\s*$/.test(line)) { i++; continue; }  // 分隔线跳过

    // 围栏块（```）：过去未处理，反引号会原样渲进 Word（实测漏了 10 处）。
    // 现按公式块处理：吃掉围栏行，块内每行作居中、不缩进的公式段落。
    // ```formula 4-1 → 按 docx-cn 公式体例渲染（算式+式号+其中+符号表）
    // 裸 ``` → 退化为逐行居中，保持老行为
    const fence = line.match(/^```\s*(.*)$/);
    if (fence) {
      const info = fence[1].trim();
      const buf = [];
      i++;
      while (i < lines.length && !/^```/.test(lines[i].trimEnd())) { buf.push(lines[i]); i++; }
      i++;                                          // 跳过收尾围栏
      if (/^formula\b/i.test(info)) {
        const blk = formulaBlock(buf, info.replace(/^formula\s*/i, "").trim());
        // 表后必须跟一个段落，否则 Word 会把相邻表格并成一张；用紧凑空段而非 body("")，
        // 正文行距的空段在公式块后留白过大（实测约一行半）。
        if (blk) {
          elements.push(blk);
          elements.push(new Paragraph({ spacing: { line: 120, lineRule: "auto", after: 0 }, children: [new TextRun({ text: "", size: 10 })] }));
        }
      } else {
        for (const t of buf) { const s = t.trim(); if (s) elements.push(formulaLine(s)); }
      }
      continue;
    }
    // 引用/过程批注（> 开头）跳过，避免写作备注混入正文
    if (/^>\s/.test(line)) { i++; continue; }

    // 标题：## "节"(章号.n)，### "子节"(章号.n.m)，#### "子模块"，##### "子功能"(均保留作者文本)
    const hm = line.match(/^(#{1,5})\s+(.*)$/);
    if (hm) {
      const hashes = hm[1].length;
      const rawText = hm[2].trim();
      // 保留标题编号：作者已在 md 标题里写好编号（如渲染某章的 5.5-5.9 子区间）时，
      // 置 config 保留标题编号=true，节/子节标题原样保留作者编号、只套节/子节样式，不再从 .1 自动重排。
      const KEEP_NUM = CFG.保留标题编号 === true;
      if (hashes <= 2) {
        ctx.n2 += 1; ctx.n3 = 0; ctx.n4 = 0; ctx.n5 = 0;
        elements.push(sectionH(KEEP_NUM ? rawText : `${ctx.prefix}.${ctx.n2} ${stripLeadNum(rawText)}`));
      } else if (hashes === 3) {
        if (ctx.n2 === 0) ctx.n2 = 1;
        ctx.n3 += 1; ctx.n4 = 0; ctx.n5 = 0;
        elements.push(subSectionH(KEEP_NUM ? rawText : `${ctx.prefix}.${ctx.n2}.${ctx.n3} ${stripLeadNum(rawText)}`));
      } else if (hashes === 4) {
        if (ctx.n3 === 0) ctx.n3 = 1;
        ctx.n4 += 1; ctx.n5 = 0;
        elements.push(subModuleH(KEEP_NUM ? rawText : `${ctx.prefix}.${ctx.n2}.${ctx.n3}.${ctx.n4} ${stripLeadNum(rawText)}`)); // #### 子模块，编号 章号.n.m.k
      } else {
        if (ctx.n4 === 0) ctx.n4 = 1;
        ctx.n5 += 1;
        elements.push(subFunctionH(KEEP_NUM ? rawText : `${ctx.prefix}.${ctx.n2}.${ctx.n3}.${ctx.n4}.${ctx.n5} ${stripLeadNum(rawText)}`)); // ##### 子功能，编号 章号.n.m.k.j
      }
      i++; continue;
    }

    // 游离标记清洗（健壮性兜底）：闭合标签 [/TABLE]/[/IMAGE]/[/xxx]、以及只有开括号没有闭合的
    // 残标记（如 "[TABLE" 单独成行）一律吞掉，绝不能漏成 Word 正文文本。子代理偶尔会写
    // [TABLE: 名]…表格行…[/TABLE] 这种带闭合标签的形式，闭合标签在此被静默丢弃。
    if (/^\[\/[A-Za-z]+\]\s*$/.test(line.trim()) || /^\[(TABLE|IMAGE|IMAGE_ASSET)\b[^\]]*$/i.test(line.trim())) {
      i++; continue;
    }

    // 兼容裸 [TABLE]（无冒号，子代理常见笔误）：把其后紧邻的"表N 标题"行当作表名，
    // 归一化为 [TABLE: 标题]，避免裸标记被当正文原样输出。
    if (/^\[TABLE\]\s*$/i.test(line.trim())) {
      let j = i + 1;
      while (j < lines.length && lines[j].trim() === "") j++;
      let name = "";
      if (j < lines.length) {
        const nxt = lines[j].trim();
        // 下一行是"表3 标题/表3-1 标题"式题注、或不含竖线的短标题行
        const mm = nxt.match(/^表\s*[\d一二三四五六七八九十]+(?:[-—]\d+)?[\s、.:：-]*(.+)$/);
        if (mm) { name = mm[1].trim(); i = j + 1; }
        else if (!nxt.startsWith("|") && !nxt.startsWith("#") && !nxt.startsWith("[") && [...nxt].length <= 30) { name = nxt; i = j + 1; }
        else { name = "说明表"; i++; }
      } else { name = "说明表"; i++; }
      ctx.tbl += 1;
      elements.push(tableCaption(`表${ctx.figPrefix}-${ctx.tbl} ${stripLeadFigTbl(name)}`));
      continue;
    }

    // 表注 [TABLE: 表名] → 自动编号 表章号-序
    if (/^\[TABLE:/i.test(line)) {
      const m = line.match(/\[TABLE:\s*([^\]]+)\]/i);
      if (m) {
        let raw = m[1].trim();
        const fm = raw.match(/^(.*?)\s*\|\s*数值着色\s*$/);
        ctx.colorNums = !!fm;                       // 只作用于紧随其后的那一张表
        if (fm) raw = fm[1].trim();
        ctx.tbl += 1;
        elements.push(tableCaption(`表${ctx.figPrefix}-${ctx.tbl} ${stripLeadFigTbl(raw)}`));
      }
      i++; continue;
    }

    // 表格
    if (/^\|/.test(line)) {
      const tableLines = [];
      while (i < lines.length && /^\|/.test(lines[i].trimEnd())) { tableLines.push(lines[i].trimEnd()); i++; }
      const tableEl = parseTable(tableLines, { colorNums: !!ctx.colorNums });
      ctx.colorNums = false;
      if (tableEl) elements.push(tableEl);
      continue;
    }

    // 标记行后面若还粘着正文，过去连同标记一起被吞掉——整句话不进 docx 且无任何提示。
    // 实测（2026-08-19）第七章一句「本方案的处理是：…」因此静默丢失，是回流比对才发现的。
    // 现在改为：把尾随正文切出来当独立段落处理，并在控制台报出，让作者知道源码写法不规范。
    {
      const mk = line.match(/^(\[(?:IMAGE_ASSET|IMAGE|TABLE)[^\]]*\])(.+)$/i);
      if (mk && mk[2].trim()) {
        console.warn(`⚠️  标记行尾随正文已切为独立段落（源码应换行）：${mk[2].trim().slice(0, 28)}…`);
        lines.splice(i, 1, mk[1], mk[2].trim());
        continue;
      }
    }

    // 真实素材直插 [IMAGE_ASSET: 素材库/xxx.png | 图名 | 宽=0.6] → 嵌入真实图片 + 图注自动编号
    // 第三段（宽=<0.3~1.0>）可选，单图覆盖全局图宽比例；旧写法（无第三段）原样兼容。
    if (/^\[IMAGE_ASSET:/i.test(line.trim())) {
      const m = line.match(/\[IMAGE_ASSET:\s*([^\]]+)\]/i);
      if (m) {
        const parts = m[1].split("|").map((s) => s.trim());
        const rel = parts[0];
        const abs = path.isAbsolute(rel) ? rel : path.join(DATA_ROOT, rel);
        let caption = "";
        if (parts[1]) { ctx.fig += 1; caption = `图${ctx.figPrefix}-${ctx.fig} ${stripLeadFigTbl(parts[1])}`; }
        let widthOverride;
        const wm = (parts[2] || "").match(/宽\s*=\s*([\d.]+)/);
        if (wm) {
          const v = parseFloat(wm[1]);
          if (v >= 0.3 && v <= 1.0) widthOverride = v;
          else console.warn(`⚠️ [IMAGE_ASSET] 单图宽度覆盖越界已忽略（须在 [0.3,1.0]）：${wm[1]}`);
        }
        elements.push(...imageEmbed(abs, caption, widthOverride));
        i++; continue;
      }
    }

    // 图片占位 [IMAGE: desc | 图名] → 图注自动编号 图章号-序（在图下方）
    if (/\[IMAGE:/i.test(line)) {
      const m = line.match(/\[IMAGE:\s*([^\]|]+?)(?:\s*\|\s*([^\]]+))?\]/i);
      if (m) {
        const desc = m[1].trim();
        let caption = "";
        if (m[2]) { ctx.fig += 1; caption = `图${ctx.figPrefix}-${ctx.fig} ${stripLeadFigTbl(m[2].trim())}`; }
        elements.push(...imagePlaceholder(desc, caption));
        i++; continue;
      }
    }

    // 列表项
    if (/^[-•]\s/.test(line)) { elements.push(listItem(line.replace(/^[-•]\s/, ""))); i++; continue; }
    if (/^\d+\.\s/.test(line)) { elements.push(listItem(line)); i++; continue; }
    if (/^\s{2,}[-•]\s/.test(line)) { elements.push(listItem(line.replace(/^\s+[-•]\s/, ""), 1)); i++; continue; }

    // 普通段落（行内 **粗体**）
    elements.push(new Paragraph({
      spacing: { line: LINE_BODY, lineRule: "auto", after: 0 },
      indent: { firstLine: 482, firstLineChars: 200 },
      alignment: AlignmentType.JUSTIFIED,
      children: parseInline(line.trim()),
    }));
    i++;
  }
  return elements;
}

/** 行内 **粗体** → TextRun 序列。size/bold 可覆盖，供表格单元格复用（表格用五号、表头整体加粗）。 */
function parseInline(text, opts = {}) {
  const size = opts.size || 24;
  const baseBold = opts.bold === true;
  const mk = (t, b) => new TextRun({ text: t, font: FONT_BODY, size, bold: b || baseBold });
  const runs = [];
  // **粗体** 与 `变量` 一起解析。行内代码过去完全没处理，反引号原样渲进 Word——
  // 正文里的 `T_available` 显示成带反引号的字面量（用户批注「变量渲染有问题」）。
  // 正文变量的正确形态与公式符号一致：斜体主体 + 真下标。
  const re = /\*\*(.+?)\*\*|`([^`]+)`/g;
  let last = 0, m;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) runs.push(mk(text.slice(last, m.index), false));
    if (m[1] !== undefined) runs.push(mk(m[1], true));
    else runs.push(...varRuns(m[2], size, baseBold));
    last = m.index + m[0].length;
  }
  if (last < text.length) runs.push(mk(text.slice(last), false));
  return runs.length ? runs : [mk(text, false)];
}

/** 正文中的变量：X_sub → 斜体 X + 下标 sub。多段下标 P_grid_max 归一成 grid,max，
 *  否则下标里会留一个裸下划线（用户批注「公式中的参数渲染也有问题」）。 */
function varRuns(sym, size = 24, bold = false) {
  const m = sym.match(/^([A-Za-z\u0391-\u03c9][A-Za-z0-9\u0391-\u03c9]*)_(.+)$/);
  if (!m) return [new TextRun({ text: sym, font: FONT_BODY, size, bold, italics: /^[A-Za-z]/.test(sym) })];
  return [
    new TextRun({ text: m[1], font: FONT_BODY, size, bold, italics: true }),
    new TextRun({ text: subText(m[2]), font: FONT_BODY, size, bold, italics: true, subScript: true }),
  ];
}

/** 下标文本归一：grid_max → grid,max */
function subText(s) { return String(s).replace(/_/g, ","); }

// 显示宽度：汉字/全角字符记 2，半角记 1（与列宽算法、审计脚本同口径）
const dispLen = (s) => { let n = 0; for (const ch of String(s)) n += /[一-龥＀-￯，。；：、！？（）《》—…·]/.test(ch) ? 2 : 1; return n; };

// 每显示单位的 DXA 宽度：正文 12pt、宋体全角=240DXA/字=120DXA/显示单位（经成品标书标定确认）
const DXA_PER_UNIT = 12 * 20 / 2;   // = 120
// 表头一行所需列宽 = 表头显示宽 × 120 + 单元格左右内边距
const headerNeedDxa = (hDisp, marg) => hDisp * DXA_PER_UNIT + marg;

/**
 * 表头优先的列宽分配（纯列宽、不改字号/内容；目标：尽量多的表头维持一行）。
 *   情况一 Σ表头需求 ≤ 表宽：锁定各列表头一行需求，余量按“正文一行欲求”比例分配（长句列多分、少换行）。
 *   情况二 预算不足（列多/表头长，物理放不下全部表头）：按表头需求等比缩，各列折行数接近；
 *          单列表头需求封顶 40% 表宽，CAP 截断产生的富余再按正文一行欲求补给长句列。
 *          （2026-09-12 前这里是贪心「最便宜的表头优先满足」，会饿死需求最大的那列，见下方注释。）
 * 返回整数列宽数组，且列宽和恰为 W。
 */
function allocColWidths(hDisp, bDisp, W, marg) {
  const n = hDisp.length;
  const effMin = Math.min(760, Math.floor(W / n));          // 列多到 760 都放不下时按均分兜底
  const need = hDisp.map(h => Math.max(headerNeedDxa(h, marg), effMin));
  const want = bDisp.map(b => Math.max(b * DXA_PER_UNIT + marg, effMin));  // 正文一行欲求（软，可换行）
  let w;
  if (need.reduce((a, b) => a + b, 0) <= W) {
    const surplus = W - need.reduce((a, b) => a + b, 0);
    const extra = need.map((nd, i) => Math.max(0, want[i] - nd));
    const tot = extra.reduce((a, b) => a + b, 0);
    w = need.map((nd, i) => nd + (tot > 0 ? surplus * extra[i] / tot : surplus / n));
  } else {
    // 🔥 预算不足时按表头需求「等比缩」，不要贪心满足一部分列而饿死其余列。
    // 实测反例（2026-09-12 某县项目，用户标注「表头高度异常」两处）：原实现按需求
    // 从小到大贪心，`if (rem >= c)` 在预算不够时**整列跳过**，需求最大的那列就停在
    // 保底 760dxa。表 28 的「运营成本（万元/年）」需求 2500 却只分到 775，而同样
    // 17~19 显示宽的邻列拿到 2256——该列表头被迫折成四行，整行高度按它计，看上去就是
    // 表头畸高。等比缩让各列的折行数接近，表头总高反而更低。
    const CAP = 0.4 * W;
    const capNeed = need.map(nd => Math.min(nd, CAP));
    const floor = Math.min(effMin, Math.floor(W / n));
    const base = floor * n;
    const over = capNeed.map(nd => Math.max(0, nd - floor));
    const overTot = over.reduce((a, b) => a + b, 0);
    const rem = Math.max(0, W - base);
    w = capNeed.map((_, i) => floor + (overTot > 0 ? rem * over[i] / overTot : rem / n));
    // 若等比缩后仍有富余（CAP 截断所致），按正文一行欲求补给长句列
    const used = w.reduce((a, b) => a + b, 0);
    let left = W - used;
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

function parseTable(tableLines, opts = {}) {
  const dataLines = tableLines.filter(l => !/^\|[-:| ]+\|?\s*$/.test(l));
  if (dataLines.length < 1) return null;
  const parseRow = (line) => line.replace(/^\||\|$/g, "").split("|").map(c => c.trim());
  const rows = dataLines.map(parseRow);
  const colCount = rows[0].length;

  // 表头显示宽、正文各列最大显示宽 → 表头优先分配列宽
  // 量宽前先剥掉 **粗体** 标记，否则每处加粗多算 4 个字符宽，列宽分配失真
  const plain = (s) => (s || "").replace(/\*\*(.+?)\*\*/g, "$1");
  const headerDisp = rows[0].map(c => dispLen(plain(c)));
  const bodyDisp = Array(colCount).fill(0);
  for (let ri = 1; ri < rows.length; ri++)
    for (let ci = 0; ci < colCount; ci++) bodyDisp[ci] = Math.max(bodyDisp[ci], dispLen(plain(rows[ri][ci])));
  const CELL_MARG = CELL_MARGIN.left + CELL_MARGIN.right;
  const colWidths = allocColWidths(headerDisp, bodyDisp, CONTENT_WIDTH, CELL_MARG);

  // 长文本列（任一内容单元格显示宽度>20，约10汉字）整列左对齐，避免长句居中难看
  const longCol = bodyDisp.map(b => b > 20);

  const tableRows = rows.map((rowData, ri) => {
    const isHeader = ri === 0;
    return new TableRow({
      tableHeader: isHeader,
      children: rowData.map((cellText, ci) =>
        isHeader ? headerCell(cellText, colWidths[ci])
                 : bodyCell(cellText, colWidths[ci], longCol[ci] ? AlignmentType.LEFT : AlignmentType.CENTER, !!opts.colorNums)),
    });
  });

  return new Table({ width: { size: CONTENT_WIDTH, type: WidthType.DXA }, columnWidths: colWidths, borders: TABLE_BORDERS, rows: tableRows });
}

// ─── 页眉/页脚：三态 ──────────────────────────────────────────────────────────
//  HF 不存在(旧项目未实测)        → 兜底"居中页码"页脚，无页眉（保持老行为不回退）
//  HF.页眉/页脚 = null(模板确无)  → 忠实地不输出该部件
//  HF.页眉/页脚 = 对象(实测内容)  → 原样复刻
const HF = CFG.页眉页脚;              // undefined=旧项目；对象=实测结果(权威)
const HF_SIZE = FMT.页眉页脚字号 || 18;

function hfAlign(s) {
  return s === "center" ? AlignmentType.CENTER
       : s === "right"  ? AlignmentType.RIGHT
       : s === "both"   ? AlignmentType.JUSTIFIED
       :                  AlignmentType.LEFT;
}

/** 把实测的页眉/页脚段落复刻成 docx 段落（文本 + 可选页码域）。无可用段落则返回 null。 */
function hfParagraphs(spec) {
  if (!spec || !Array.isArray(spec.段落) || spec.段落.length === 0) return null;
  return spec.段落.map((ln, idx) => {
    const runs = [];
    const txt = (ln.文本 || "").replace(/\s+$/, "");
    if (txt) runs.push(new TextRun({ text: txt, font: FONT_BODY, size: HF_SIZE }));
    // 含页码域：把"当前页码"放到第一段（模板若本无页码域则不加）
    if (spec.含页码域 && idx === 0) {
      if (txt) runs.push(new TextRun({ text: " ", font: FONT_BODY, size: HF_SIZE }));
      runs.push(new TextRun({ children: [PageNumber.CURRENT], font: FONT_BODY, size: HF_SIZE }));
    }
    if (runs.length === 0) runs.push(new TextRun({ text: "", font: FONT_BODY, size: HF_SIZE }));
    return new Paragraph({ alignment: hfAlign(ln.对齐), children: runs });
  });
}

function buildHeaders() {
  if (!HF) return undefined;                 // 旧项目：无页眉
  const ps = hfParagraphs(HF.页眉);           // 页眉=null → 模板确无 → 不输出
  return ps ? { default: new Header({ children: ps }) } : undefined;
}

function buildFooters() {
  if (!HF) {                                  // 旧项目兜底：居中页码，保证不回退
    return { default: new Footer({ children: [new Paragraph({
      alignment: AlignmentType.CENTER,
      children: [new TextRun({ children: [PageNumber.CURRENT], font: FONT_BODY, size: HF_SIZE })],
    })] }) };
  }
  const ps = hfParagraphs(HF.页脚);            // 页脚=null → 模板确无 → 不输出
  return ps ? { default: new Footer({ children: ps }) } : undefined;
}

// ─── 文档构建 ─────────────────────────────────────────────────────────────────

const PAGE_SIZE = {
  width: (FMT.页面尺寸 && FMT.页面尺寸.w) || 11906,
  height: (FMT.页面尺寸 && FMT.页面尺寸.h) || 16838,
};

function buildDoc(chapterHeadingText, bodyElements) {
  return new Document({
    features: { updateFields: true },
    styles: {
      default: { document: { run: { font: FONT_BODY, size: FMT.正文字号 || 24 } } },
      paragraphStyles: [
        { id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.章标题字号 || 30, bold: true, font: FONT_HEADING },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 0, after: 120 }, alignment: CHAPTER_ALIGN, outlineLevel: 0 } },
        { id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.节标题字号 || 28, bold: true, font: FONT_BODY },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 120, after: 60 }, alignment: AlignmentType.LEFT, outlineLevel: 1 } },
        { id: "Heading3", name: "Heading 3", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.子节标题字号 || 24, bold: true, font: FONT_BODY },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 60, after: 60 }, alignment: AlignmentType.LEFT, outlineLevel: 2 } },
        { id: "Heading4", name: "Heading 4", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.子节标题字号 || 24, bold: true, font: FONT_BODY, color: "000000" },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 60, after: 60 }, alignment: AlignmentType.LEFT, outlineLevel: 3 } },
        // 显式定义 Heading5/6（否则 docx 库回退到 Word 默认样式=蓝色，与全文黑体标题不一致）
        { id: "Heading5", name: "Heading 5", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.子节标题字号 || 24, bold: true, font: FONT_BODY, color: "000000" },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 60, after: 60 }, alignment: AlignmentType.LEFT, outlineLevel: 4 } },
        { id: "Heading6", name: "Heading 6", basedOn: "Normal", next: "Normal", quickFormat: true,
          run: { size: FMT.子节标题字号 || 24, bold: true, font: FONT_BODY, color: "000000" },
          paragraph: { spacing: { line: LINE_BODY, lineRule: "auto", before: 60, after: 60 }, alignment: AlignmentType.LEFT, outlineLevel: 5 } },
      ],
    },
    sections: [{
      properties: { page: { size: PAGE_SIZE, margin: PAGE_MARGINS } },
      headers: buildHeaders(),
      footers: buildFooters(),
      // 不再插入独立标题页；章标题作为首个元素直接位于第1页顶部
      children: Array.isArray(chapterHeadingText)
        ? chapterHeadingText                                  // 单文件模式：调用方已备好完整 children
        : [chapterTitle(chapterHeadingText), ...bodyElements], // 分章模式：章标题 + 正文
    }],
  });
}

// ─── 主程序 ───────────────────────────────────────────────────────────────────

const DRAFT_DIR = path.join(DATA_ROOT, CFG.草稿目录 || "草稿");
/**
 * 产物目录。**生成器只写 release 指定的暂存目录，代码里没有任何路径能写 输出/。**
 *
 * 为什么是结构性约束而不是环境变量：`RELEASE=1` 谁都能设，不是强制。
 * 唯一向 输出/ 做 os.replace 的组件是 release.py，它在原子移入前跑覆盖守卫，
 * 因此"绕过闸直接出件"这条路在代码层面就不存在。
 *
 * 直接 `npm run gen` 仍可用——只是产物落在 中间件/待发布/，不是正式输出。
 */
const STAGE_DIR = process.env.HARNESS_STAGE_DIR;
if (!STAGE_DIR && (CFG.输出目录 || "").includes("..")) {
  console.error("❌ 配置的输出目录含 ..，拒绝执行"); process.exit(2);
}
const TMPL_DIR = STAGE_DIR
  ? STAGE_DIR
  : path.join(DATA_ROOT, "中间件", "待发布");
// 输出名做 containment 校验：`../x.docx` 之类会逃出预期目录
{
  const nm = CFG.单文件输出名 || "解决方案报告.docx";
  if (nm.includes("/") || nm.includes("\\") || nm.includes("..")) {
    console.error(`❌ 单文件输出名含路径分隔符或 ..：${nm}`); process.exit(2);
  }
}
const BACKUP_DIR = path.join(DATA_ROOT, "备份");

const prefix = process.argv[2];

// ─── 单文件模式：node generate_docx.js all ────────────────────────────────────
// 售前方案报告的产出物是**单文件 Word**（摘要 + 六章），不是分章交付。
// 逐章各建一个 ctx（图表编号按章独立起算），再把所有章的元素串成一个 children 数组。
if (prefix === "all" || !prefix) {
  // 🔥 必须按「章号」排序，不能直接用 Object.entries 的键顺序。
  // JS 规范：对象的「规范整数字符串」键（"10"、"11"…）被当作数组索引，
  // 一律提到最前并按数值升序；而 "00"…"09" 前导零不是规范整数，按插入顺序排在其后。
  // 实测 12 章项目的键顺序变成 10,11,00,01,…,09 —— 交付件里第十章跑到了最前面。
  // 章号是配置里的权威顺序，缺章号时退回键的字符串序（稳定且与文件名一致）。
  const chapters = Object.entries(CFG.章节 || {}).sort(([ka, a], [kb, b]) => {
    const na = a && a.章号 != null ? Number(a.章号) : NaN;
    const nb = b && b.章号 != null ? Number(b.章号) : NaN;
    if (!Number.isNaN(na) && !Number.isNaN(nb) && na !== nb) return na - nb;
    return String(ka).localeCompare(String(kb));
  });
  if (!chapters.length) {
    console.error("❌ config/项目配置.json 缺「章节」段，无法生成");
    process.exit(2);
  }
  const children = [];
  let figTotal = 0, tblTotal = 0;
  for (const [key, c] of chapters) {
    if (c.章号 == null && c.节编号 == null) c.章号 = Number.isNaN(parseInt(key, 10)) ? key : parseInt(key, 10);
    const md = path.join(DRAFT_DIR, c.draft);
    if (!fs.existsSync(md)) { console.error(`❌ 草稿不存在: ${c.draft}`); process.exit(2); }
    const ctx = { 章号: c.章号, prefix: numberPrefix(c), figPrefix: figTablePrefix(c), n2: 0, n3: 0, n4: 0, n5: 0, fig: 0, tbl: 0 };
    const body = parseMd(fs.readFileSync(md, "utf-8").split("\n"), ctx);
    // 短篇汇报稿：格式.章前分页=false 时各章连排（缺省仍每章另起一页）。
    const breakBefore = FMT.章前分页 !== false && children.length > 0;
    children.push(chapterTitle(formatChapterHeading(c), breakBefore), ...body);
    figTotal += ctx.fig; tblTotal += ctx.tbl;
    console.log(`  ${formatChapterHeading(c)}  图${ctx.fig} 表${ctx.tbl} 元素${body.length}`);
  }
  // 汇报稿的篇首：配置了「文档标题」「导语」才插入，缺省不改变既有产出。
  const front = [];
  if (CFG.文档标题) front.push(new Paragraph({
    alignment: AlignmentType.CENTER, spacing: { line: 360, lineRule: "auto", after: 240 },
    children: [new TextRun({ text: CFG.文档标题, font: FONT_HEADING, bold: true, size: 36 })],
  }));
  if (CFG.导语) front.push(new Paragraph({
    alignment: AlignmentType.JUSTIFIED, indent: { firstLine: 480 }, spacing: { line: LINE_BODY, lineRule: "auto" },
    children: [new TextRun({ text: CFG.导语, font: FONT_BODY, size: 24 })],
  }));
  children.unshift(...front);
  const outName = CFG.单文件输出名 || "解决方案报告.docx";
  const outFile = path.join(TMPL_DIR, outName);
  if (!fs.existsSync(TMPL_DIR)) fs.mkdirSync(TMPL_DIR, { recursive: true });
  if (fs.existsSync(outFile)) {
    const ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
    const bk = path.join(BACKUP_DIR, `${ts}-auto-all`);
    fs.mkdirSync(bk, { recursive: true });
    fs.copyFileSync(outFile, path.join(bk, outName));
    console.log(`  已备份: 备份/${ts}-auto-all/${outName}`);
  }
  Packer.toBuffer(buildDoc(children))
    .then(async (buf) => {
      const g = FMT.文档网格;
      if (!g || (g.linePitch == null && g.charSpace == null)) return buf;
      const zip = await JSZip.loadAsync(buf);
      let xml = await zip.file("word/document.xml").async("string");
      let a = ""; if (g.type) a += ` w:type="${g.type}"`;
      if (g.linePitch != null) a += ` w:linePitch="${g.linePitch}"`;
      if (g.charSpace != null) a += ` w:charSpace="${g.charSpace}"`;
      const tag = `<w:docGrid${a}/>`;
      xml = /<w:docGrid\b[^>]*\/>/.test(xml) ? xml.replace(/<w:docGrid\b[^>]*\/>/g, tag)
                                             : xml.replace(/<\/w:sectPr>/, tag + "</w:sectPr>");
      zip.file("word/document.xml", xml);
      return zip.generateAsync({ type: "nodebuffer" });
    })
    .then((buf) => {
      fs.writeFileSync(outFile, buf);
      recordBuilt(outFile);
      console.log(`✅ 单文件已生成: ${outFile}`);
      console.log(`   共 ${chapters.length} 章，图 ${figTotal}、表 ${tblTotal}，元素 ${children.length}`);
    })
    .catch((e) => { console.error("❌ 生成失败:", e.message); process.exit(2); });
  return;
}

const chap = CFG.章节 && CFG.章节[prefix];
if (!chap) {
  console.error(`用法: node lib/scripts/generate_docx.js [all|<章节编号>]\n可用编号: ${Object.keys(CFG.章节 || {}).join(", ")}`);
  process.exit(2);
}
// 健壮性：配置漏填 章号 时，回退用章节键（多为阿拉伯数字，如 "10"），避免编号渲染成 "undefined.1"。
if (chap.章号 == null && chap.节编号 == null) {
  const n = parseInt(prefix, 10);
  chap.章号 = Number.isNaN(n) ? prefix : n;
  console.warn(`⚠️ 章节[${prefix}] 缺 章号，已回退用章节键 = ${chap.章号}`);
}

const mdPath = path.join(DRAFT_DIR, chap.draft);
const outPath = path.join(TMPL_DIR, chap.out);
if (!fs.existsSync(mdPath)) {
  console.error(`❌ MD 草稿不存在: ${chap.draft}（请先在 ${CFG.草稿目录} 写好）`);
  process.exit(2);
}
if (!fs.existsSync(TMPL_DIR)) fs.mkdirSync(TMPL_DIR, { recursive: true });

if (fs.existsSync(outPath)) {
  const ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const backupSubdir = path.join(BACKUP_DIR, `${ts}-auto-${prefix}`);
  fs.mkdirSync(backupSubdir, { recursive: true });
  fs.copyFileSync(outPath, path.join(backupSubdir, chap.out));
  console.log(`  已备份: 备份/${ts}-auto-${prefix}/${chap.out}`);
}

const lines = fs.readFileSync(mdPath, "utf-8").split("\n");
const ctx = { 章号: chap.章号, prefix: numberPrefix(chap), figPrefix: figTablePrefix(chap), n2: 0, n3: 0, n4: 0, n5: 0, fig: 0, tbl: 0 };
const bodyElements = parseMd(lines, ctx);
const chapterHeading = formatChapterHeading(chap);

// docx 不暴露 docGrid（行网格）；若实测到则在生成后注入 word/document.xml
const DOC_GRID = FMT.文档网格;
function gridXml(g) {
  let a = "";
  if (g.type) a += ` w:type="${g.type}"`;
  if (g.linePitch != null) a += ` w:linePitch="${g.linePitch}"`;
  if (g.charSpace != null) a += ` w:charSpace="${g.charSpace}"`;
  return `<w:docGrid${a}/>`;
}
async function applyDocGrid(buf) {
  if (!DOC_GRID || (DOC_GRID.linePitch == null && DOC_GRID.charSpace == null)) return buf;
  const zip = await JSZip.loadAsync(buf);
  let xml = await zip.file("word/document.xml").async("string");
  const g = gridXml(DOC_GRID);
  xml = /<w:docGrid\b[^>]*\/>/.test(xml)
      ? xml.replace(/<w:docGrid\b[^>]*\/>/g, g)
      : xml.replace(/<\/w:sectPr>/, g + "</w:sectPr>");
  zip.file("word/document.xml", xml);
  return zip.generateAsync({ type: "nodebuffer" });
}

const doc = buildDoc(chapterHeading, bodyElements);
Packer.toBuffer(doc)
  .then(applyDocGrid)
  .then((buf) => {
    fs.writeFileSync(outPath, buf);
    console.log(`✅ 已生成: ${outPath}`);
    console.log(`   章标题: ${chapterHeading}   节数:${ctx.n2} 图:${ctx.fig} 表:${ctx.tbl} 元素:${bodyElements.length}`);
  })
  .catch((err) => { console.error("❌ 生成失败:", err.message); process.exit(2); });
