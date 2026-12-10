"""可插拔的 Skill 优化插件：采集问题 → 关联上下文 → 分类与根因 → 候选修改 → 人工审核、应用、回滚。

与具体 Harness 解耦：插件只认 `Adapter`（采集信号、列出可改的 Skill 文件、调用模型），
不导入任何 Harness 的代码。拔掉插件 = 删掉适配器和命令入口，Harness 照常运行。

三类问题分开处理，避免把个别案例沉淀成全局规则：
- 项目个性化：只记在该项目名下，不生成 Skill 修改；
- 通用 Skill 缺陷：至少在 `min_projects` 个不同项目里出现过，才生成候选修改；
- 程序缺陷：记成工程问题清单，交给开发修代码，不改 Skill。
"""

from skillopt.model import Adapter, Case, Proposal, Signal

__all__ = ["Adapter", "Case", "Proposal", "Signal"]
