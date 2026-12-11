# 售前方案 Harness：看得见的写材料 Agent

> 给一份客户资料，自动写出一份能直接交给客户的售前方案 Word；每一步在网页上看得见、点得开、改得动。

**在线体验：** [http://203.176.93.249:18085/](http://203.176.93.249:18085/) （不登录可以看历史运行的回放；公开演示不接收真实资料或登录凭据）

![运行看板：五列流水线，悬停小节卡片看执行摘要](docs/images/demo/09.png)

---

## 目录

- [它解决什么问题](#它解决什么问题)
- [运行效果](#运行效果)
- [快速开始](#快速开始)
- [设计原理](#设计原理)
- [整体架构](#整体架构)
- [四个核心机制](#四个核心机制)
- [命令行、API 与 MCP](#命令行api-与-mcp)
- [项目结构](#项目结构)
- [开发日志与文档](#开发日志与文档)
- [联系](#联系)
- [许可证](#许可证)

---

## 它解决什么问题

写售前方案、标书、可研这类材料，用大模型“一把梭”很快，但交不出去：

| 痛点 | 常见做法的问题 | 本项目的做法 |
|---|---|---|
| **黑箱** | Agent 跑十几分钟，只看到最后一份文件，中间哪步出错、哪节返工几次都不知道 | 运行探针把每一步投影成一张实时看板，可悬停、可点开、可回放 |
| **编数字** | 模型为了写得像，凭空给投资额、回收期 | 测算参数必须能在客户原文里找到出处；缺什么就写缺什么，不编预算 |
| **质量靠运气** | 提示词里写“不要口语化”，模型时听时不听 | 质量闸是代码：逐节检查标题、表、图、口语、颗粒度，不过就带意见退改 |
| **改稿推倒重来** | 改一个数字要整篇重写，前后版本对不上 | 修改单只重写涉及的节，人确认后才动；v1/v2/v3 版本链可随时切换 |
| **经验留不住** | 同样的问题下个项目再犯一次 | 自适应优化插件收集问题、分类，人审后再改提示词，可回滚 |

一句话：**Harness 的深度（分阶段、有闸门、可续跑）+ LangGraph 式的可视化（节点、状态、链路一目了然）。**

---

## 运行效果

下面截图来自线上环境的一次真实运行（虚构的医院能源管理项目，约 12 分钟，费用 ¥4.65）。

![从输入到出 Word 的全过程](docs/images/demo/overview.jpg)

| 输入需求 | 统稿规划 |
|---|---|
| ![首页](docs/images/demo/02.png) | ![统稿规划](docs/images/demo/05.png) |
| **分批写作（第 1 批 / 第 2 批 / 配图并行）** | **逐节检查不过就退改重写** |
| ![写作分批](docs/images/demo/07.png) | ![退改重写](docs/images/demo/08.png) |
| **质量闸** | **成品页：字数、用时、费用** |
| ![质量闸](docs/images/demo/10.png) | ![成品页](docs/images/demo/12.png) |
| **网页里直接看 Word：正文与表格** | **Word 里的架构图** |
| ![Word 正文](docs/images/demo/14.png) | ![Word 架构图](docs/images/demo/15.png) |

---

## 快速开始

### 1. 零成本试跑（不需要 API Key、不需要数据库）

用仓库里录好的模型回复，离线跑完“规划 → 写作 → 插图 → 装配 → 出 Word”，**不调用任何模型，不花钱**。

需要：[uv](https://docs.astral.sh/uv/)、Node 20+。

```bash
git clone https://github.com/WZ2819365003/presales-harness.git
cd presales-harness
uv sync
npm --prefix vendor/harness ci
cp .env.example .env
PRESALES_STORAGE=local uv run presales replay tests/cassettes/biopharma-20k.jsonl config/scenarios/biopharma.json --nearest --publish
```

最后一行会打印生成的 Word 路径，例如：

```
回放完成：8 节，回放调用 21 次，近似 0 次，真实调用 0 次。
Word：.runtime/replays/<时间>/交付/北岚生物医药产业园用能移峰试点售前方案.docx
```

> 过程中出现“发布 p5 已完成，退出码 1”是只提示、不拦截的闸门警告，不影响出件。

### 2. 完整运行（网页工作台 + 队列 + 真实模型）

还需要：Docker（PostgreSQL、Redis、SeaweedFS）、一个兼容 OpenAI 接口的模型服务（项目用的是火山方舟豆包）。

```bash
npm --prefix frontend ci && npm --prefix frontend run build   # 构建网页
docker compose up -d                                          # 起中间件
uv run presales db upgrade                                    # 建表
uv run presales user add admin --role admin                    # 建管理员（交互输入密码）
uv run presales doctor                                        # 逐项自检
```

然后开两个终端：

```bash
uv run presales serve --port 8770
```

```bash
uv run presales worker --threads 2
```

打开 http://127.0.0.1:8770 ，用管理员登录，在左下角“LLM 配置”里填写作模型和画图模型的地址、密钥、模型名（也可以写在 `.env` 的 `ARK_API_KEY` 等变量里）。在首页粘贴客户资料或拖入 Word/PPT/Excel，回车即可开写。

> 密钥只放在 `.env`（已被 git 忽略）或网页的管理员配置里，不要写进代码。
> 开源版不带作者私有的“认可稿写法样板”和案例资源库，写作只按 `vendor/harness/assets/contracts/` 里的契约约束；效果会比作者环境略弱，结构和流程完全一致。

### 3. 云端部署

`deploy/cloud/` 里是 Dockerfile、compose 和部署脚本（API、Worker、PostgreSQL、Redis，数据库只在内网）。按需修改主机名后：

```bash
deploy/cloud/deploy.sh <git tag>
```

更细的开发环境说明见 [docs/运行手册.md](docs/运行手册.md)，代码规范见 [docs/开发规范.md](docs/开发规范.md)。

---

## 设计原理

### 执行记录是接口，看板是读出来的视图

```mermaid
flowchart LR
    subgraph Agent["Agent（执行侧）"]
        A1[整理] --> A2[规划] --> A3[分批写作] --> A4[质量闸] --> A5[出 Word]
    end
    A1 & A2 & A3 & A4 & A5 -- 只追加结构化事件 --> E[(事件日志<br/>带序号、节号、稿次)]
    E --> P[运行探针<br/>旁路读者]
    P -- 投影 --> T[(容器树<br/>节点 + 状态 + 边)]
    T -- SSE 快照/增量 --> UI[运行看板]
    E -- 同一套投影 --> R[历史回放]
```

- **Agent 不知道看板存在**：它只追加事件；探针挂了、慢了，任务照样交付。
- **实时和回放走同一套投影代码**：同一个游标下画面一致，任何一次运行都能从头回放。
- **事件显式带节号和稿次**：不靠调用名、文件名去猜“这是哪一节第几稿”。

这就是“打破 Harness 黑箱”的方法：既保留 Harness 分阶段、闸门、续跑的深度，又得到 LangGraph 那种节点级的可视化，而且两者解耦。

### 程序管，AI 写，人在关键处点头

- 能用代码判断的（出处、单位、篇幅下限、标题格式、口语词）都写成代码检查，不交给提示词。
- 花钱和定稿的地方（确认大纲、确认修改单）必须有人点头；AI 通过 MCP 调用时也一样。
- 成品只放正式文字；校验、假设、修正痕迹留在机制层（工作台、诊断、日志）。

---

## 整体架构

```mermaid
flowchart TB
    subgraph Entry["入口（同一套业务逻辑）"]
        Web[React 工作台]
        CLI[presales 命令行]
        MCP[MCP /mcp<br/>给 Claude、Codex 等 AI]
    end
    Web & CLI & MCP --> API[FastAPI 服务<br/>鉴权 · 运行 · 改稿 · 版本 · SSE]
    API -- 入队 --> Q[(Redis + Dramatiq)]
    Q --> W[Worker<br/>阶段编排 · 检查点 · 续跑]
    W --> Agents[代理<br/>整理 · 规划 · 测算取参 · 写作 · 改稿 · 评分]
    W --> Gates[质量闸<br/>逐节检查 · 全文下限]
    W --> Pub[出件<br/>测算图 · 装配 · Word]
    Agents --> LLM[(模型服务<br/>OpenAI 兼容接口)]
    W -- 事件 --> Probe[运行探针] --> API
    W --> PG[(PostgreSQL<br/>运行账本 · 上下文 · 容器树)]
    W --> S3[(对象存储<br/>Word · 图片 · 草稿)]
    Opt[自适应优化插件<br/>src/skillopt] -. 读运行目录 .-> W
```

| 层 | 技术 | 说明 |
|---|---|---|
| 前端 | React、Tailwind 4、shadcn/ui、React Flow | 侧栏任务、三个标签（运行看板 / 资料与上下文 / 成品）、浏览器本地缓存 |
| 服务 | FastAPI、SSE、MCP | 网页、命令行、MCP 共用一组接口；权限按令牌身份 |
| 执行 | Dramatiq + Redis | Web 只收请求，Worker 跑任务；阶段检查点 + 至少一次投递，重启可续跑 |
| 存储 | PostgreSQL、SeaweedFS（S3 接口） | 每次运行一个执行编号 `RUN-日期-ULID`，从输入到花费全程可追溯 |
| 出件 | vendor/harness（Node + Python 脚本） | 契约、闸门脚本、Word 渲染 |
| 质量 | pytest、录制回放、Ruff、Pyright、import-linter | 测试不调用真实模型；分层依赖由工具检查 |

---

## 四个核心机制

### 1. Agent 可视化探针

一次运行被投影成五列画布：**消化素材 → 统稿规划 → 写作（一批 / 二批 / 配图）→ 质量闸 → 生成 Word**。

- 每张卡片显示状态、稿次、产物；悬停看执行摘要（用时、稿次、检查结论、花费），点开看这一步的完整输入和产出。
- 运行中节点会发光、实时增长；结束后可“从头回放”。
- 实现：`src/presales/probe/`（探针、回放）、`src/presales/flowtree/`（通用树内核，零业务依赖）、`src/presales/flow_projection.py`（业务事件 → 树操作的适配器）、`frontend/src/workspace/CanvasBoard.tsx`。

### 2. 上下文管理

- **资料分层**（借鉴 OpenViking 的 L0/L1/L2）：客户资料整理成概览、要点、原文三层，写作代理按需只读翻查，动笔前先查概览、写数字前回原文核对。
- **以客户原文为准**：整理出的要点只作索引；评估实验显示，整包原文能保住 16/18 条关键事实，只给整理稿只剩 3/18。
- **规划逐条分配要求**：把客户资料里的具体要求逐条分给小节，“埋藏事实”保留率从 15/22 提到 20/22。
- **测算取参**：每个参数写出处，分“客户资料 / 公开参考 / 工程假设”三类；缺数据时做情景测算和盈亏平衡，不编预算。
- 实现：`src/presales/intake/`、`src/presales/agents/context.py`、`agents/calc_planner.py`、`domain/calc_rules.py`。

### 3. 质量闸

```mermaid
flowchart LR
    D[一节初稿] --> C{逐节检查}
    C -- 阻断 --> F[带定位的退改意见] --> D
    C -- 通过/仅提示 --> G{全文下限<br/>字数 · 页数 · 有效图}
    G -- 不足 --> S[同章补写] --> G
    G -- 达标 --> P[出 Word]
```

- 逐节：标题式样、表、图数、口语、颗粒度、报告体、被资料修正过的旧数字。
- 分**阻断**和**提示**两级；只有阻断才退改，只从阻断级命中学经验。
- 多稿仍有小问题时按初稿放行：删掉不宜进成品的句子，其余记进机制层，不让整轮失败。
- 实现：`src/presales/gates/`、`vendor/harness/lib/scripts/`、`domain/lessons.py`。

### 4. 自适应优化（可插拔）

```mermaid
flowchart LR
    S1[用户改稿意见] & S2[闸门退改] & S3[运行失败] --> C[收集 · 归并]
    C --> T{AI 分类}
    T -- 项目个性化 --> X[不改全局]
    T -- 程序缺陷 --> Y[交给人改代码]
    T -- 通用 Skill 缺陷<br/>至少 2 个项目出现 --> Z[候选提示词改法]
    Z --> H[人工审核] --> A[应用（先备份）] --> B[可回滚]
```

- 问题可关闭；修复后再出现标为“复发”，避免反复提同一条建议。
- 插件本体 `src/skillopt/` 不 import 主项目，只通过一个适配器 `src/presales/skillopt_adapter.py` 接入；其他 Harness 写自己的适配器即可复用。
- 用法见 [docs/Skill优化插件.md](docs/Skill优化插件.md)。

### 改稿与版本

用户在成品页写意见 → AI 拟修改单（改哪几节、怎么改、依赖关系）→ **人确认**（可取消非必做项）→ 只重写涉及的节 → 过闸 → 新版本。

- 改稿总是基于最新交付版，不分叉；失败的尝试单独记录、不占版本号。
- 侧栏每份方案一条，任务顶部 `v1 v2 v3` 切换，三个标签一起切。

---

## 命令行、API 与 MCP

三种入口调同一组服务端接口，规则只写一份。

| 用途 | 命令行 | MCP 工具 |
|---|---|---|
| 了解项目 | `presales about` | `about_project` |
| 新建方案 | `presales run` | `create_proposal` |
| 查任务 | `presales logs <编号>` | `list_tasks`、`get_task` |
| 取成品 | — | `get_task_outputs`、`get_word_download_url` |
| 改稿 | `presales edit <编号> "意见"` → `presales edit-confirm <新编号>` | `revise_proposal` → `get_revision_plan` → `confirm_revision` |

MCP 改稿时，`get_revision_plan` 返回完整修改单和指纹 `plan_token`，并提示调用方 AI 先给用户看、等用户明确同意；`confirm_revision` 必须带这个指纹，修改单变了会被拒绝。

命令行和 MCP 用令牌登录：网页左下角菜单“命令行与 AI 接入”生成，`presales login` 保存。MCP 地址是 `<服务地址>/mcp`，请求头 `Authorization: Bearer <令牌>`。

---

## 项目结构

```
src/presales/
  intake/      资料提取、分层、AI 整理与代码核对、联网补参数
  agents/      规划、大纲、测算取参、写作、改稿、评分代理与提示词
  gates/       逐节检查与全文下限
  pipeline/    阶段编排、改稿轮、离线回放
  publish/     测算章、装配、出 Word
  probe/       运行探针、回放、正文预览
  flowtree/    通用容器树内核（纯函数）
  service/     FastAPI、鉴权、MCP、Worker
  storage/     PostgreSQL 账本、对象存储
  domain/      纯业务规则（测算、篇幅、经验、评分）
  cli/         presales 命令行
src/skillopt/  可插拔的自适应优化插件
frontend/      React 工作台
vendor/harness 出件引擎：契约、闸门脚本、Word 渲染
config/        参数配置、情景样例（均为虚构客户）
tests/         单元与集成测试、录制回放
deploy/cloud/  云端部署
docs/          设计、决策、评估、验收、测试集
```

---

## 开发日志与文档

- **[开发日志.md](开发日志.md)**：从立项到开源的 11 天，里程碑、架构演进、关键决策和踩坑。
- [docs/工程化方案.md](docs/工程化方案.md)：从脚本到平台的改造方案。
- [docs/决策/](docs/决策/)：技术选型记录（为什么选 Dramatiq、SeaweedFS、PostgreSQL 存上下文……）。
- [docs/评估/](docs/评估/)：上下文方案的对照实验与盲评。
- [docs/验收/](docs/验收/)：各阶段真实运行的验收记录。
- [docs/测试集/](docs/测试集/)：五行业、五种数据完整度的独立测试集与评价。
- [docs/Skill优化插件.md](docs/Skill优化插件.md)：自适应优化插件。
- [frontend/DESIGN.md](frontend/DESIGN.md)：工作台设计规范。

## 联系

演示反馈与合作：[zhuowang541@gmail.com](mailto:zhuowang541@gmail.com)。

## 许可证

[Apache License 2.0](LICENSE)。随附组件的许可见 [NOTICE](NOTICE)。仓库里的客户名均为虚构；作者私有的案例资料和写法样板未包含在内。
