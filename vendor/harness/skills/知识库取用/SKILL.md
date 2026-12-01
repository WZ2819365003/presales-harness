---
name: 知识库取用
description: 从跨 harness 知识库（知识库抽取harness）取写作参考——体裁画像（形/构/法的区间与阈值，只用认可稿算）、脱敏切片检索、按主题备料，以及把本 harness 的认可成稿回流知识库。当用户或写作子代理说「参考一下以前怎么写的」「这类文档一般几章/多少字/几张图」「给我备一份大纲/写作/排版参考」「查一下知识库」「把这份成稿入库/标成认可」「知识库快照过期了」时触发。
---

# 知识库取用（通用售前方案Harness）

跨 harness 知识库在兄弟目录 `../知识库抽取harness`；本 harness 通过转发壳 `lib/scripts/kb` 调它（同机、同一 harness_project/ 下），
**不 import 它的代码**。没有它时，离线快照 `assets/知识库/`（`profiles/售前方案/card.md` 等）照样可读。

本 harness 对应的体裁：**售前方案**；回流来源标记：`--origin 售前`；专属导出：`kb 导出 --target 售前`。

## 一、取用

```bash
lib/scripts/kb 画像 售前方案                                   # 一屏画像卡（= assets/知识库/profiles/售前方案/card.md）
lib/scripts/kb 查 "<词>" --genre 售前方案 [--layer 文|卡|料]      # 全文检索，只读脱敏副本
lib/scripts/kb 取 <id>                                        # 取切片 / 料条目（脱敏）
lib/scripts/kb 备料 --genre 售前方案 --for 大纲|写作|排版|PPT --query "<主题>" --budget 8000 [--out pack.md]
```

`kb 备料` 产出可直接贴进写作子代理 prompt 的上下文包：画像要点 + 结构范例（优先认可稿）+ 相关切片 + 可用料条目，
每段带来源，某市写明复用政策与事实防火墙。

- 本 harness 的 `assets/案例资源库/` 由知识库导出（`kb 导出 --target 售前`），`fetch_reference` / `retrieve_format_reference` 照旧用；闸读的 `图表密度基准.json`、`颗粒度基准.json` 归本 harness 自己维护（案例库更新后跑 `npm run 配图基准`），知识库实测的数只作参考，放在 `assets/知识库/实测/`；
  知识库多给的是**跨项目**的画像与备料：认可稿（某能源、某市、某港区用户版）定标尺，生成稿只做对照。
- 写一块之前：`lib/scripts/kb 备料 --genre 售前方案 --for 写作 --query "<块名关键词>" --budget 6000`，把包贴进写作子代理 prompt。
- 新稿用户认可后回流：`lib/scripts/kb 入库 <终稿.docx> --genre 售前方案 --origin 售前 --alias <案例ID> --alias-target 售前`，
  `lib/scripts/kb 元数据 设置 售前 <doc_id> '{"case_type":"…","tags":[…]}'`，`lib/scripts/kb 成熟度 设置 认可 <doc_id>`，
  `lib/scripts/kb 导出 --target 售前 --write`。

## 二、红线

- **事实防火墙**：包里的数字、名称、案例事实来自别的项目的脱敏副本，只借结构、节奏、表图承载方式与书面表达；
  项目名称、规模、价格、成本、收益、政策事实一律不得进入新稿；`〔金额〕〔单位〕` 占位符不得还原或臆补。
- 画像的区间与阈值只用**认可稿**算；草稿（生成稿、中间版）只做对照，不当标尺。
- 不要手改 `assets/知识库/`（快照）和知识库导出的资产；要改就回知识库改，再 `kb 导出 --target 售前 --write`。
- 快照是否过期：`lib/scripts/kb 导出 --target 通用 --to . --check`（本仓库根下执行；退出码 2 = 被手改或过期）。
