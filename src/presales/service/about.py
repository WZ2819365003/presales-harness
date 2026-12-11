"""项目介绍：给 AI 客户端和新接手的人看的一页说明。

同一份内容从三个入口给出：GET /api/about（不用登录）、presales about、MCP 工具 about_project。
只写公开的用法和结构，不含登录账号、密钥、客户资料。
"""

from __future__ import annotations

ABOUT = """# 售前方案生成平台（presales）

把客户的一段需求或交底资料，自动写成一份正式的售前方案 Word（含配图、表格、投资测算），
写完可以按修改意见改稿，每改一次多一个版本（v2、v3…），旧版本一直能看、能下载。

## 一份方案怎么产生

1. 整理需求：用户贴需求文字或上传附件，AI 整理成需求单，用户确认（可改）后开写。
2. 统稿规划：按档位（简版 / 中版 / 详版，或自动）定章节、每节篇幅、要不要测算。
3. 联网补参考：客户没给的行业价格、参数用联网搜索补，标明出处。
4. 投资测算：能算的按“数量 × 单价”等公式算净现值、回收期；数据不全时做情景测算、
   投资上限或最低收益要求分析，算不了的列为“未计入”，不按零计。
5. 分批写作：各节并行写，每稿过机械检查和 AI 质检（AI 闸），不合格退回重写。
6. 配图与出件：生成示意图，装配成 Word，过出件检查后交付。

## 改稿（修改功能）

1. 对已交付的一版提修改意见（如“投资改成 100 万”“第三章加一节数据安全”）。
2. AI 先拟修改单：列出要改哪些节、怎么改；状态为“待确认修改单”。
3. 用户确认（可去掉不想改的节）后只重写这些节，生成新版本；上一版原样保留。

## 用命令行

先在网页左下角“命令行与 AI 接入”生成令牌，然后：

    presales login                 # 粘贴令牌
    presales about                 # 本说明
    presales run 情景.json --watch # 交一份情景开写
    presales edit 运行编号 "修改意见"            # 提修改意见，等 AI 拟好修改单并打印
    presales edit-confirm 新运行编号 [--drop 31]  # 确认修改单开改；--drop 去掉不改的节

## 用 HTTP API（请求头 Authorization: Bearer 令牌）

    GET  /api/about                        本说明（不用登录）
    GET  /api/runs                         最近的运行（带 version：第几版）
    GET  /api/runs/{编号}                  运行详情与事件
    GET  /api/runs/{编号}/versions         整条版本链：v1→v2→…，每版的修改意见
    GET  /api/runs/{编号}/download         下载 Word
    POST /api/runs/{编号}/edits            提修改意见 {"feedback": "…"} → 新运行编号和版本号
    GET  /api/runs/{编号}/edit-plan        AI 拟的修改单
    POST /api/runs/{编号}/retry            确认修改单 {"dropped": ["31"]}；也用于出错后续跑

## 用 MCP（AI 客户端，地址 /mcp，同样带令牌）

about_project、list_tasks、get_task、get_task_outputs、get_word_download_url、
create_proposal（新方案）、revise_proposal（提修改意见）、get_revision_plan（看修改单）、
confirm_revision（确认开改）。

## 公开演示与联系

- 在线演示：http://203.176.93.249:18085/ （只用来查看示例，请勿输入账号或真实资料。）
- 演示反馈与合作：zhuowang541@gmail.com

## 规则

- 会调用大模型的操作按篇花钱（一份初稿约 5 元，一次改稿约 1–2 元），需要登录。
- 不登录只能看回放，不能提交或修改。
- 交付的 Word 是正式文稿；检查意见、假设和内部过程留在系统里，不写进 Word。
"""


def about() -> dict[str, str]:
    """项目说明（Markdown）。"""
    return {"markdown": ABOUT}
