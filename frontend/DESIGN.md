# 前端设计规范

这份文件是前端视觉与交互的唯一标准。Claude、Codex 和人改前端都按它来；技能（skills）给建议，冲突时以这里为准。

## 定位

**深色、极简、看得见机器在干活。** 气质参照“编辑感的极简”（大留白、衬线标题、克制配色），加上技术感（等宽数字、细线、只在“正在发生”的地方发光）。参照其气质，不照搬任何公司的品牌：不用别人的标志、专有字体或插画。

一屏只讲一件事。最重要的是**运行现场**：规划、各节写作、闸门、配图、发布按真实事件点亮；能点开看每节拿到了什么上下文、改了几稿、为什么退改。

## 颜色

深色为默认，浅色保留（会上投影或打印时用）。全部走 CSS 变量（shadcn 的 `--background` 等），组件里不写死色值。

| 用途 | 变量 | 深色值 | 说明 |
|---|---|---|---|
| 页面底 | `--background` | `#0B0C0E` | 近黑的炭色，不用纯黑 |
| 面板 | `--card` | `#121418` | 比底稍亮一级 |
| 细线 | `--border` | `#23262D` | 1px 发丝线代替阴影 |
| 正文 | `--foreground` | `#EDEAE3` | 偏暖的米白，不用纯白 |
| 次要文字 | `--muted-foreground` | `#8B8F98` | |
| 进行中（谷蓝） | `--primary` | `#5BC0EB` | **只**用于“正在发生”：运行中的节点、流动的连线、实时计数 |
| 待确认（峰琥珀） | `--warning` | `#E0A03A` | **只**用于待确认、提示级问题 |
| 通过 | `--success` | `#4FB286` | |
| 阻断 / 失败 | `--destructive` | `#E5534B` | |

沿用项目原来的“峰 / 谷”含义：谷蓝是操作和进行中，峰琥珀是待确认。一屏里强调色面积不超过 5%。

## 字体

| 用途 | 字体 | 包 |
|---|---|---|
| 标题 | Noto Serif SC（中文衬线） | `@fontsource-variable/noto-serif-sc`（OFL，按字符区间分片，浏览器只下载用到的片） |
| 正文、界面 | Geist，中文回落到系统黑体（PingFang SC 等） | `@fontsource-variable/geist`（OFL） |
| 数字、编号、费用、token | Geist Mono，`font-variant-numeric: tabular-nums` | `@fontsource-variable/geist-mono`（OFL） |

字号阶梯：12 / 14 / 16 / 20 / 28 / 40 / 56。大数字（总费用、已写字数、评分）用 40–56 等宽。

## 间距、圆角、阴影

- 间距按 4 的倍数：4 / 8 / 12 / 16 / 24 / 32 / 48 / 64。
- 圆角：小 4px（标签），中 8px（卡片、面板），不用大圆角药丸按钮。
- 不用投影和渐变做层次，用 1px 细线和底色深浅。唯一例外：运行中的节点可以有一圈很淡的谷蓝光晕。

## 动效

动效只做三件事：**告诉人哪里正在发生、哪里刚完成、点了有反应。** 没有目的的动效删掉。

| 令牌 | 值 | 用在哪 |
|---|---|---|
| 悬停进入 / 离开 | 150ms / 120ms | 按钮、可点的行和卡片 |
| 按下 | 90ms | 按钮 |
| 面板展开 / 收起 | 200ms / 120ms | 侧边面板、折叠 |
| 指示器移动 | 240ms | 标签页下划线 |
| 计数滚动 | 约 1000ms | 费用、字数等大数字 |
| 缓动 | `cubic-bezier(.2,.8,.2,1)`，入场 `cubic-bezier(.22,1,.36,1)` | 全局统一；不回弹、不过冲 |

- 只动 `transform`、`opacity`（悬停可以变颜色），不动宽高和边距。
- 滚动时内容不淡入、不视差。
- 一律尊重 `prefers-reduced-motion`：关掉循环和计数滚动，直接显示终值。

（时长与缓动参考了 taste-skill 的 motion 规范。）

## 组件从哪来

不从零写。按下表取，取来的代码进仓库，归我们维护。

| 需要 | 来源 | 位置 |
|---|---|---|
| 基础组件（按钮、标签、标签页、侧边面板、提示、滚动区、进度条） | shadcn/ui（Radix 底座，Nova 预设） | `src/components/ui/` |
| 运行流程图（画布、节点、连线、控件） | AI Elements 工作流组件（底层 React Flow `@xyflow/react`） | `src/components/ai-elements/` |
| 图表（评分六维、费用） | shadcn chart（Recharts） | `src/components/ui/chart.tsx` |
| 计数滚动、边框流光、动态网格底纹 | Magic UI（number-ticker、border-beam、animated-grid-pattern） | `src/components/ui/` |
| 动效 | Motion（`motion/react`） | — |
| 模型调用时间线（以后） | AgentPrism 的数据转换（`@evilmartians/agent-prism-data`，读 OpenTelemetry）；它的现成组件按 Tailwind 3 写，要改到 Tailwind 4 再用 | 未安装 |

新增组件优先 `npx shadcn@latest add`。AI Elements 的独立命令行 2026 年 11 月底停用，之后从 shadcn 取。

## 运行看板（`#/board/<运行编号>`，演示页 `#/demo` 同一套）

版式按用户手绘原型，五列从左到右是真实的先后顺序：

1. **用户输入处理**：处理用户输入（上）→ 合并项目上下文（中）← 检索缺失信息（下，未上线时虚线、标“未启用”）。
2. **统稿规划**：要点数、各节单元分配。
3. **写作**：第一批 → 第二批，各列 4 节；配图在两批下方。
4. **闸**：四章写后检查、发布步骤。
5. **成品**：Word、费用、下载。

- 卡片顶边对齐，列标题在上，连线是直角折线；只有数据正在流过的连线才动。
- 每张卡片、每一行小节都有**悬停摘要**（键盘聚焦也会弹出）：状态、耗时、稿次与检查结论、调用次数与费用、产出。**不放上下文**。
- 点小节行，右侧滑出小节面板（规划要点、它拿到的上下文、稿次、定稿节选）；看板本身占满整宽。
- 每张卡片底部显示产出文件和重跑按钮；单步重跑开放前按钮置灰。
- React Flow 的节点不可拖、不可选时默认不接收鼠标，所以节点显式设了 `pointer-events: all`。

## 运行现场演示（`#/demo`）

第一个按本规范做的页面：用 C 轮真实运行的记录（`src/demo/run-c.json`，由运行日志整理）按倍速回放。

- `src/demo/replay.ts`：给定时间 t 推出全部状态（纯函数，有测试）；页面只负责画。
- 只展示真实发生过的东西：事件、模型调用的上下文与用量、稿次与检查问题都来自日志；中间稿的文字没有留存，所以小节通过后才显示定稿节选。
- 按需加载，不进主包。

## 旧样式与新样式并存

- 旧版 `styles.css` 放在 `legacy` 层：高于 Tailwind 的重置，低于 Tailwind 的类。旧页面外观不变，新页面的类能盖过旧的元素规则。
- 旧样式的类名不要和 Tailwind 的类名重名（旧的 `.block` 已改成 `.source-block`；重名时旧样式里 Tailwind 没设的属性会漏进新页面）。
- 深色新页面在 components 层清掉了旧版按元素写的按钮样式（`.dark button`）。
- 旧样式的 CSS 变量不要和 shadcn 的变量重名（`--muted`、`--border`、`--radius` 等）。重名时 shadcn 的值会赢，旧页面会变色；已把旧的 `--muted` 改名为 `--muted-ink`。

## 禁止

- 紫色渐变、玻璃拟态、霓虹描边、满屏粒子。
- 对称三栏卡片墙、居中大标题加三个特性卡的模板脸。
- emoji 当图标（图标统一 Lucide）。
- 同一屏出现两种以上强调色；强调色用在不是“正在发生”的东西上。
- 进度靠正则解析日志文字（现在的 AgentProgress 就是这样，重做时改成结构化事件）。

## 无障碍

- 正文对比度 ≥ 4.5:1，大字 ≥ 3:1。
- 所有可点元素有可见的键盘焦点。
- 状态不只靠颜色区分，配文字或图标（“进行中 / 已完成 / 已暂停”）。

## 设计辅助技能

| 技能 | 状态 | 用法 |
|---|---|---|
| frontend-design（Anthropic 官方） | 已在 Claude Code 里装好 | 打底：视觉方向、排版判断 |
| ui-ux-pro-max（社区，MIT） | 已审阅后装进 `.claude/skills/ui-ux-pro-max/` | 当字典查配色、字体、UX 准则、图表类型：`python3 .claude/skills/ui-ux-pro-max/scripts/search.py "<关键词>" --domain <color/typography/ux/chart/style>`。查到的是参考，定下来的写进本文件 |
| taste-skill（社区，MIT） | **没装** | 2.5 版已变成“做公司官网”的工具（摄影图、着色器特效、一屏一节），并且会挂一个每次回复结束都跑最长 10 分钟、启动无头 Chrome 的 Stop 钩子，还会联网下载图片和图标。它的动效时长和缓动规则已吸收进上面的“动效” |
| web-artifacts-builder（Anthropic 官方） | 不用 | 它把 React 打包成单个 HTML 给 claude.ai 用；我们是 FastAPI 托管的 Vite 工程 |

## 依赖与许可证（2026-12-02 核对）

| 包 | 版本 | 许可证 |
|---|---|---|
| tailwindcss、@tailwindcss/vite | 4.3.5 | MIT |
| shadcn（命令行）、cn | 4.23.1、0.5.2 | MIT（cn 由 shadcn 维护，替代 clsx + tailwind-merge） |
| radix-ui、lucide-react | 见 package.json | MIT / ISC |
| @xyflow/react | 13.0.3 | MIT |
| AI Elements 组件代码 | 1.9.1 | Apache-2.0 |
| motion | 14.14.0 | MIT |
| recharts | 随 shadcn chart | MIT |
| Magic UI 组件代码 | — | MIT |
| Geist、Geist Mono、Noto Serif SC | fontsource 5.3 | OFL-1.1 |
