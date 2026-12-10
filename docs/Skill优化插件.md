# Skill 优化插件（skillopt）

把用户改稿意见、AI 闸退改意见和运行失败收集起来，分成三类，只对“通用 Skill 缺陷”生成候选修改，人工批准后才写入，随时可回滚。

## 三类问题

| 类别 | 判定 | 处理 |
|---|---|---|
| 项目个性化 | 只对这个客户有意义（改某个数、加客户特有内容） | 只记录，不改 Skill |
| 通用 Skill 缺陷 | 换个项目也会出，且**至少在 2 个不同项目**出现 | 生成候选修改，等人工审核 |
| 程序缺陷 | 代码、闸的扫描范围、格式解析出错 | 列入清单交开发修，不改 Skill |

只在 1 个项目出现的通用问题标为“待观察”，等别的项目也出现再提，避免把个别案例沉淀成全局规则。

客户改参数、改金额、增删章节、改标题都算项目个性化；只有能看出系统没执行好之前的要求（如改过的数字别处还是旧值），才算缺陷。

## 关闭与复发

- 已修好的问题用 `close` 关闭，`--since` 写修复生效的时间（如修复提交的时间）。
- 关闭后再收进来的、修复之前的运行只算历史，不重新提；修复之后的运行又出现，标为“复发”，排在报告最前面。
- 改稿意见说的是上一版的问题，按上一版的生成时间判断。
- 应用 Skill 修改会自动关闭对应问题，回滚会重新打开；改过 Skill 仍复发的才会再生成候选修改。

## 用法（在 Mini 的仓库目录）

```bash
export SKILLOPT_ADAPTER=presales.skillopt_adapter:make
uv run skillopt collect RUN-20261210-…  RUN-…   # 收集信号，不调模型
uv run skillopt triage                           # 归并、分类、写根因（一次模型调用）
uv run skillopt propose                          # 给通用缺陷生成候选修改（每个问题一次调用）
uv run skillopt report                           # 看问题清单和候选修改
uv run skillopt approve <编号>                   # 或 reject <编号> --note 原因
uv run skillopt apply <编号>                     # 写入 Skill 文件，写前自动备份
uv run skillopt rollback <编号>                  # 恢复备份
uv run skillopt close <问题编号> --note 已修复 --since 2026-12-09T12:26:02+09:00
```

状态存在 `.skillopt/`（不进 git）。可改的 Skill 只有三份：写作提示词（`agents/prompts.py`）、测算取参提示词（`agents/calc_planner.py`）、评分标准（`agents/scorer_rubric.md`）；vendor 引擎不碰。

## 安全检查

- 候选修改：原句必须在文件里唯一找到；净增不超过 600 字；不许出现项目名；改完的 .py 必须能编译。
- 应用：只应用已批准的；文件在生成修改后被别人改过就拒绝，请重新生成。
- 回滚：文件在应用后又被改过就拒绝，请人工处理，避免覆盖别人的修改。
- 应用后仍需按平常流程跑测试、提交 git；插件不自动发布。

## 插拔与复用

- 插件代码在 `src/skillopt/`，不导入任何 presales 代码。
- 接入一个 Harness 只需写一个适配器，实现 `collect(运行)`、`skills()`、`ask(提示)` 三个方法，可选 `validate(名字, 全文)`。本项目的适配器是 `src/presales/skillopt_adapter.py`。
- 拔出：删掉适配器文件和 `src/skillopt/`，去掉 pyproject 里的 `skillopt` 入口；主流程不引用它们，照常运行。
