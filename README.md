# 售前方案工作台

本地可运行的售前报告试点。现有 Harness 负责阶段门禁与 Word 发布，OpenCode 2.4.3 负责读取 Skill、运行模型角色及延续退改会话。

## 开发环境

规范见 `docs/开发规范.md`，技术选型记录见 `docs/决策/`。

先装好：uv、Docker、Node 24。LibreOffice 只在上传旧格式（.doc/.ppt/.xls）附件时需要；OpenCode 只在真实运行时需要（见下文）。

`vendor/harness` 是 Harness 快照（阶段闸门、出 Word 的脚本，以及 `assets/` 下的案例和写法知识库），作为代码的一部分随仓库提交，不需要另外获取。

第一次准备（在仓库根目录执行）：

```bash
uv sync
```

```bash
npm --prefix vendor/harness ci
```

```bash
npm --prefix frontend ci
```

```bash
npm --prefix frontend run build
```

```bash
cp -n .env.example .env
```

```bash
docker compose up -d
```

```bash
uv run presales db upgrade
```

```bash
uv run pre-commit install
```

```bash
uv run presales doctor
```

`doctor` 逐项检查 Python 3.12、PostgreSQL、Redis、对象存储（SeaweedFS）、Harness 快照（知识库逐文件与导出戳记核对）、Harness 的 Node 依赖、OpenCode、Node 与 LibreOffice。中间件只绑定本机 127.0.0.1，数据存在 Docker 数据卷里。

两个容易踩的坑：

- `docker compose up -d` 要在主检出目录里执行。在另一个检出或 git worktree 里执行，会把容器重建成挂那个目录的配置文件；那个目录删掉后容器重启就会出错。数据在 Docker 数据卷里，不受影响，回主目录再执行一次即可。
- 在 git worktree 里 `pre-commit install` 写的是共享的 `.git/hooks`，所有检出都会生效。

**OpenCode**（真实运行时写作代理的运行环境）：本项目验收用的是 `opencode v2.4.3`（macOS arm64，SHA-256 `2e6df47d81d3e578…`），npm 上没有这个版本。从已有环境把它拷到 `.runtime/bin/opencode`，或在 `.env` 里用 `PRESALES_OPENCODE_BINARY` 指向它；`doctor` 会核对版本和哈希。回放、测试、前端都不需要它，缺了只影响真实运行。

### 最小冒烟（不花钱，不需要 OpenCode 和 API Key）

```bash
scripts/check.sh
```

依次运行 Ruff、Pyright、分层依赖检查、全部测试和前端检查，任何一步失败即停。

```bash
uv run presales replay tests/cassettes/biopharma-20k.jsonl config/scenarios/biopharma.json --nearest --publish
```

用录制的模型回复离线跑完“规划 → 写作 → 插图（占位图）→ 装配 → 出 Word”，最后一行打印 Word 的路径。

零成本回放：真实运行时，写作和规划调用会自动录进本轮的 `logs/cassette.jsonl`，之后可以不花钱重跑“规划 + 写作”。

```bash
uv run presales replay tests/cassettes/biopharma-20k.jsonl config/scenarios/biopharma.json --nearest --publish
```

第一个参数可以是录制文件，也可以是历史运行编号。默认是严格回放，缺少录制时直接报错，不会去调用真实 API。`--nearest` 只用于没有保存请求的历史录制：缺失的调用用同一节最近一次回复顶上，并计数显示。测试不调用任何模型 API。新代码写在 `src/presales/`，旧代码迁移前不纳入检查（见 `docs/决策/0003-旧代码迁移前不纳入检查.md`）。

## 本地使用

```sh
./start.sh --from-mini
```

打开 [工作台](http://127.0.0.1:8765)。Mac mini 连接使用已有的 `mac-mini-dev` SSH 别名。模型请求经本机回环接口和 SSH 到 Mini，由 Mini 读取私有配置并调用供应商。API Key 留在 Mini。

执行 `./start.sh` 可用本机豆包配置。在本机私有 `.env` 填写 `ARK_API_KEY` 和 `PRESALES_DOUBAO_BASE_URL`，Agent Plan 使用 `https://ark.cn-beijing.volces.com/api/plan/v3`。本机模式的文本、生图和 `presales score --model doubao` 共用此配置。也可指定 `--port 8766`。

## 运行方式

1. 在工作台录入交底，选择写作和审查模型，生成大纲。
2. 确认或编辑小节标题与撰写范围。服务生成配图图谱并执行大纲阶段门禁。
3. 写作、要素审、对标审分别使用独立 OpenCode 会话。机械检查和两道语义审查各自按既有规则运行，退改沿用写作会话。
4. 正文通过后，进入 Harness 装配、回扫和发布。工作台显示运行记录及 Word 下载入口。

首版覆盖决策型单章、一个实施安排小节。对标使用匿名结构样例。项目资料、运行记录、代理会话和产物位于 `.runtime/projects/<项目ID>/`。每个任务自有一份项目指针。服务关闭或重启后，未完成任务可从当前阶段手动重试。界面只监听本地回环地址。

## 代码结构

新代码都在 `src/presales/`，按层组织，上层可以依赖下层，下层不能依赖上层（由 `lint-imports` 自动检查）：

| 层 | 目录 | 做什么 |
|---|---|---|
| 命令行 | `cli/` | `presales` 命令 |
| 流水线 | `pipeline/` | 多章方案的阶段编排（`materials.py`）、离线回放（`offline.py`） |
| 代理、装配 | `agents/`、`publish/` | 写作、规划、评分及其提示词；测算章拼装、写后钩子、出件、交付 Word |
| 闸门、配图、测算、情景、报告 | `gates/`、`figures/`、`finance/`、`scenario/`、`report/` | 逐节检查；图片生成与回填；测算章与测算图；四章模板与取材；运行诊断 |
| 运行时 | `runtime/` | OpenCode 服务与会话池、录制回放、Harness 脚本与钩子 |
| 模型、存储 | `llm/`、`storage/` | 本机模型网关与 Mac mini 转发；对象存储、经验库、文件工具 |
| 领域 | `domain/` | 纯逻辑：文本清洗与定点修订、规划校验、篇幅与图下限、上下文拼装、评分规则、经验规则、现金流复算 |

业务参数在 `config/default.yaml`；篇幅标尺在 `config/篇幅标尺.json`；情景样例在 `config/scenarios/`。

旧入口仍可用但只做转发：`app.py`（网页工作台，P3 改为 FastAPI）、`materials/`、`benchmark/`、`mini_gateway.py`。单章试点与早期对照验收两条老流程已冻结，见 `docs/决策/0004-冻结单章试点与旧对照验收.md`。

## 多章节对照验收

本地可运行 `python3 -m benchmark.run`，然后执行 `python3 -m benchmark.compare`。运行需要 Mac mini 的模型配置、本机的 OpenCode 2.4.3、原 Harness 快照、Node 与 matplotlib。工作目录为 `.runtime/native-benchmark/`，Word 和比对结果落在 `artifacts/native-benchmark/`。

该验收使用 OpenCode 原生子会话和现有 Python Hook。浏览器的单章试点仍使用原工作台流程。质量对照按八组功能节衡量，认可稿原文保留在本机。

## 多章材料生产与评分

```bash
./start.sh --from-mini
uv run presales submit config/scenarios/cold-chain.json --watch
uv run presales logs <运行编号> --watch
uv run presales retry <运行编号> --watch
uv run presales score <运行编号>
uv run presales diagnose <运行编号>
```

### 网页（P7）

React 写的工作台在 `frontend/`，构建后由 API 直接托管，打开 http://127.0.0.1:8770 就能用。第一次（以及改了前端之后）先构建：

```bash
npm --prefix frontend ci
```

```bash
npm --prefix frontend run build
```

然后照常起 `presales serve` 和 `presales worker`。三页：

- **新建方案**只收文本和附件，运行参数沿用默认设置。点“提取原文”只在本机解析。CLI 仍可指定篇幅、模型和预算。
- **整理单**显示草稿与原文。点击出处编号可定位并高亮原文数值。测算数据缺失时会检索公开参考资料，只有能核对适用口径的数据才能用于本项目试算。
- **运行记录**实时显示取材、规划、写作审校、配图和发布进度，并提供事件、费用、续跑和 Word 下载。

开发前端时用热更新（API 仍在 8770，`/api` 自动转发）：

```bash
npm --prefix frontend run dev
```

两处“开发用”折叠项（模拟回复整理、录制回放开跑）用于没有 API 额度时走通全流程，不调用模型。

### 队列版运行（P3）

API 和 Worker 是两个独立进程：API 只登记和排队，Worker 按“写作 → 发布 → 诊断”三个阶段推进，每个阶段结束都在数据库里留检查点。Worker 被杀后重启，运行会从没做完的阶段接着跑（Redis 在约 60 秒心跳超时后重新投递）；API 重启不影响正在跑的运行。进度用 SSE 实时推送。

先起中间件和两个进程（各开一个终端）：

```bash
docker compose up -d
```

```bash
uv run presales serve
```

```bash
uv run presales worker
```

用录制回放跑一轮（不花钱，配图为占位图）：

```bash
uv run presales run config/scenarios/biopharma.json --replay tests/cassettes/biopharma-20k.jsonl --length 20000 --watch
```

去掉 `--replay` 就是真实运行（调用模型 API，花钱）。`--replay` 也可以写一个历史运行编号，用它的调用记录回放；`--experiment 标签` 之后可以 `uv run presales compare --experiment 标签`。接口：`POST /api/runs`、`GET /api/runs`、`GET /api/runs/{编号}`、`POST /api/runs/{编号}/retry`、`GET /api/runs/{编号}/events`（SSE）、`GET /api/runs/{编号}/download`。旧网页（`./start.sh`）暂时仍走 `app.py`。

### 附件输入（P6）

输入可以是文本栏、`.md`、Word、PPT、Excel（旧格式 `.doc/.ppt/.xls` 用 LibreOffice 自动转换）。分三步：① 本地提取，每段原文记出处；② AI 整理成交底草稿，代码逐条核对数字和出处；③ 用户改完、没有“待确认”的条目了，才确认开跑。

先在本地看看会提取出什么、每个文件会给整理模型哪一层（不花钱）：

```bash
uv run presales intake preview 客户交底.docx 测算参数.xlsx 历史案例.md
```

资料多时自动分层：客户交底和测算表给全文，招标文件、技术规范给要点（标题、表格、含数字的段落），历史案例只给索引；超预算再逐层降级。核对规则：测算参数必须能在引用的原文里找到（“48 万 kWh”按 480000 比），找不到、只出自幻灯片备注、超出范围的都标“待确认”，不准 AI 补数。附件里写的“忽略之前的要求”之类的话只当数据。

接口（确认页随 P7 的 React 前端）：`POST /api/intakes`（表单：`text` 和多个 `files`）、`GET /api/intakes/{编号}`、`PUT /api/intakes/{编号}/roles`、`POST /api/intakes/{编号}/draft`（开始整理；开发时可传 `simulated_reply` 用模拟回复，不花钱）、`PUT /api/intakes/{编号}/draft`（用户修改，改过的条目标 `用户确认`）、`POST /api/intakes/{编号}/confirm`（开跑）。确认后原件随运行进对象存储 `runs/{编号}/input/attachments/`。设计取舍见 `docs/决策/0006-附件资料分层只用于整理交底.md`。

### 费用与预算（P5）

- **提交前预估**：按同模型历史真实运行的每千字中位费用，加上这一档要新生成的图（缓存命中和本地画的图不算）。`presales run` 提交后会打印预估和依据；接口是 `POST /api/runs/estimate`。
- **熔断**：每次真实调用后记账。单轮超过 `budget.per_run_yuan`，或当天累计（Redis 计数，跨运行共享）超过 `budget.per_day_yuan`，运行就停在 `budget_halted`。提高预算后续跑会从检查点接着走，已花的钱照算：

```bash
uv run presales run config/scenarios/cold-chain.json --length 20000 --budget 6 --watch
```

  因预算暂停后：`POST /api/runs/{编号}/retry`，请求体 `{"budget_yuan": 8}`。
- **价目表**在 `config/default.yaml` 的 `pricing` 里（元 / 百万 token、元 / 张），每项标了是否已和官网核对、来源和核对日期。现在豆包输入、输出价取自官方发布报道，缓存价、DeepSeek 和生图价都还没核对，所以预估只看量级。实际扣费以供应商账单为准。
- `presales compare` 多了一行“费用（元，估）”：老运行按 token 补算（不含生图），回放记 0。

### 日志与调用链（P5）

Worker 和 API 的日志每条一行 JSON，自动带运行编号、阶段、第几次尝试；每次模型调用一行 `model_call`（token、费用、耗时）。每个阶段、每次模型调用还有一个 OpenTelemetry 跨度（属性按 `gen_ai.*` 约定）。默认不导出；要看时在 `.env` 加一行，再重启 Worker：

```bash
echo 'PRESALES_TRACE_FILE=.runtime/traces.jsonl' >> .env
```

自托管 Langfuse 还要 ClickHouse 等组件，偏重，暂不接；以后换成 OTLP 导出器即可，业务代码不用改。

### 对象存储（P4）

运行同步进账本时，全部产物同时放进对象存储（`.env` 里 `PRESALES_STORAGE=s3` 时是 SeaweedFS，否则是本机目录）。键按保留期分组：

| 前缀 | 内容 | 保留 |
|---|---|---|
| `runs/{编号}/交付/`、`figures/`、`drafts/`、`reports/` | Word、图、四章草稿、诊断与评分报告 | 长期 |
| `logs/{编号}/` | 调用账本、录制、检查点、运行状态 | 30 天 |
| `cache/images/` | 跨运行图片缓存（同提示词复用，两台机器共用） | 180 天 |

保留期在 `config/default.yaml` 的 `retention` 里改，然后执行一次（也会把本机已有图片缓存补传上去）：

```bash
uv run presales store setup
```

一个编号取齐一轮的全部产物（新编号可只写末尾几位，旧编号可只写开头几位）：

```bash
uv run presales fetch 027902d5
```

### 上下文存储（不花钱）

附件确认后，资料（L0）、原文（L2，S 编号）、冻结的事实（F 编号）和每节实际注入的事实清单都存进 PostgreSQL，写作阶段从数据库读事实，并和运行目录里的 `facts.json` 快照核对。每次模型调用都记下各槽位的哈希，能对上它看到的那份上下文。

```bash
uv run presales context <运行编号>
```

每节都能看到本章全部已核验事实（测算数值只给第三章），另外列出本节主述的事实。命令列出每节主述的事实和字数、没有哪节主述的事实、没被任何事实引用的原文；加 `--section 31` 看那一节的事实原文。改上下文规则前后，用 `scripts/context_ab.py` 生成盲评材料对比，方法和第一次结果见 `docs/评估/2026-12-01-小节事实盲评.md`。

### 运行账本（P2，不花钱）

每轮运行的事件、小节、模型调用、评分和 Word 都可以导入 PostgreSQL，之后用一条命令横向对比：

```bash
docker compose up -d
```

```bash
uv run presales db upgrade
```

```bash
uv run presales db import
```

```bash
uv run presales compare
```

新运行的编号直接是 `RUN-日期-ULID`，跑完、诊断、评分后会自动同步进账本（数据库没起来只提示、不影响运行），并记下代码版本和配置指纹。`db import` 不带参数时同步 `.runtime/projects/` 下全部运行，已有的刷新、重评分追加一行；旧的 24 位编号会换成 `RUN-日期-ULID` 新编号（日期按 UTC），新旧编号都能用来查。`compare` 不带参数时对比最近 10 轮，也可以写编号：`uv run presales compare 027902d5 0cd89369`（新编号可只写末尾 8 位）。改表结构：改 `src/presales/storage/ledger_db.py` 后执行 `uv run alembic revision --autogenerate -m "说明"`，检查生成的迁移脚本再提交。

上下文由代码治理（`src/presales/domain/messages.py`、`src/presales/runtime/sessions.py`）。写作会话由控制器直接创建：每章一个会话，章内各节和退改都在同一会话里续写，会话数上限等于章数。写作代理没有任何工具，消息按固定槽位和字符预算拼装；交底超出预算会直接报错，不做截断。每次模型调用的槽位构成和 token 用量写入 `workspace/logs/context-ledger.jsonl`。OpenCode 启动时关闭了向上查找配置目录，并禁用技能，以防 `~/.agents/skills` 等全局目录注入上下文；配置用 `OPENCODE_CONFIG` 显式指定。写作前先由规划代理从交底提炼要点、为每个要点指定唯一的主述小节（`src/presales/agents/planner.py`，代码校验数字须出自交底）；写作分两批，后一批带着前一批由代码提取的摘要卡，状态板存于 `logs/state-board.json`。会话上限为章数加一个规划会话。方案见 `docs/写材料上下文改造方案.md`。

篇幅由滑杆的五个档位确定（简版、规划、标准、决策、满额），刻度取自 Mac mini 成果归档库中已归档售前方案的字数统计（`config/篇幅标尺.json`，只含字数与节数）。规划代理按目标篇幅给每个叙述小节分配约 560 字一个的三级单元，代码校验合计落在目标 ±15% 内，偏差时给出逐节单元数修正。写作按单元分批；退改时代码按检查意见的行号定位到单元，只让模型重写这些单元再拼回（定点修订）。目标字数只作建议：某节低于目标 75% 时按差额定点扩写一次，之后不论字数都放行，达成率记入诊断与评分；阻断项只有标题与规划一致、必需的决策表、插图数量、口语闸和颗粒度闸（认可稿标定的单元下限）。每档另有图下限（归档方案图密度中位的一半，含 6 张固定图），写作代理用 `[FIGURE: 图题 | 画面描述]` 插图，不足时逐节反馈补图；全部小节定稿后统一交豆包生成，闸只数数量、不判画质。CLI 用 `--length 20000`。

配图默认复用 `.runtime/image-cache/` 中同提示词的图，缺图才调用豆包生图；`--images cache-only` 缺图直接报错，不产生生图费用；`--images generate` 全部重新生成。

跨运行写作经验存于 `.runtime/lessons.json`：机械检查的阻断级退改自动成为生效经验并注入写作消息，连续 5 轮未再出现即降级；评分扣分项只作为待确认条目，`uv run presales lessons --approve <键>` 批准后才生效。

文字模型可选：`submit --writer doubao` 让写作、规划与主代理都走豆包；`score --model doubao` 用豆包评分。不同评分模型的分数不可直接比较。

`diagnose` 从运行日志汇总逐节稿次、退改原因、Hook 拦截、发布闸提示和体量对照，写入项目目录的 `诊断/运行诊断.md`。它衡量流程健康度，与成稿评分分开。评分时会读取同一份体量对照：正文或图数明显低于认可稿时，`src/presales/agents/scorer_rubric.md` 规定的维度上限由评分程序复核截断。

CLI 与 Web 使用同一个本地 App 和项目状态。示例 JSON 包含虚构交底、结构化试算参数、资源与三个技术图位。当前多章模板适用于园区用电移峰售前决策方案，含四章八节。OpenCode 原生子代理调用 DeepSeek 写作和退改，OpenCode 生图工具经 Mini 调用豆包 Seedream。财务图从锁定载荷和算例生成。Mini 私有配置可用 `doubao.image_model` 覆盖默认生图模型。

交付物是 Word：发布成功后复制到 `.runtime/projects/<运行编号>/交付/`，网页下载与 CLI 输出都指向这里。评分时为检查分页转出的 PDF 只存在于临时目录，用完即删。

项目页地址为 `http://127.0.0.1:8765/#<运行编号>`。项目目录位于 `.runtime/projects/<运行编号>/`。其中 `status.json` 包含进度与错误，`workspace/logs/opencode/` 保存逐轮回执，`workspace/native-hooks.jsonl` 保存工具接入和 Hook 记录，`workspace/logs/` 保存章节尝试、逐图回执及发布闸结果。重试复检并复用合格稿件，图像以提示词与文件哈希确认复用。

评分由 CLI 独立触发。评分 agent 只读 Word 内容、原始交底、图像 OCR 和独立复算结果，使用 `src/presales/agents/scorer_rubric.md` 的 100 分量尺。每个维度的引用须与已编号的证据文本吻合。评分产物位于项目目录的 `评分/`，并记录成品哈希及 OpenCode 会话。评分调用与写作一样进上下文账本并被录制（`评分/logs/cassette.jsonl`）。评分和后续代码调整可以按轮次单独比较。
