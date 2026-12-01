/**
 * 行间/行内公式渲染器 —— 一行转发，真源在共用模块。
 *
 * ── 来历（保留原头注的两句判词，它们是这件东西存在的理由）────────────────
 * **移植自通用专利 Harness（2026-08-20），机制层照搬，不复用任何专利内容。**
 * 售前原先的公式写成纯文本算式，`formulaBlock()` 只把 `X_sub` 转成真下标，
 * 其余字符原样进 OMML：
 *     x'=(x−x_worst)÷(x_best−x_worst)   ← ÷ 不是分式，出来仍是一行文字
 *     e_j=−k×Σp_ij×ln(p_ij)             ← Σ 没有上下限，× 是字面乘号
 * 那句判词说得准：「不要把公式写成一行普通文字——`Ptotal = Σ ρgQiHi/ηi`
 * 这样写出来是技术说明文」。售前方案给客户决策层看，同样不该是技术说明文。
 *
 * 售前保留自己的 docx-cn 版面外壳（无框表格 / 算式+式号 / 其中 / 符号——说明），
 * 只把算式那一格的构造换成本模块——两边各取其长：算式内部结构、售前的版面体例。
 *
 * ── 2026-09-07：三个 harness 的公式件抽成共用模块 ──────────────────────────
 * 渲染器真源在共用模块，本文件只转发。副本在 lib/scripts/formula_kit/formula.js
 * （由 harness_project/公式模块/ 的同步脚本拷进来并写版本戳 FORMULA_KIT_VERSION），
 * 副本与源漂移时由开工预检报出来。
 *
 * 不要在本文件里改渲染逻辑：改了会被下一次同步覆盖，且三个 harness 的渲染结果
 * 从此分叉——共用模块的存在就是为了让判据与渲染器只有一份。要改渲染器，
 * 去共用模块改，再同步回来。
 *
 * 调用方（generate_docx.js 的 require("./formula.js")）不受影响：
 * parseFormula / tokenize / supportedCommands / toOmmlXml 等导出原样透出。
 */
module.exports = require("./formula_kit/formula.js");
