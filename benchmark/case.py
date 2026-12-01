"""An anonymized four-chapter comparison case, with invented commercial inputs."""
from __future__ import annotations

import json
from copy import deepcopy
import re
import statistics
from pathlib import Path

import runtime

ANCHOR = "某综合能源综合能源管理平台"
NAME = "示范园区综合用能协同试点售前方案"
ALIAS = "示范园区能源运行组"
BRIEF = """本交底由同类认可稿的业务主题重新编制，站点、规模、价格和预算均为虚构示意值，实际以尽调与初步设计核定为准。
园区有甲、乙两个站区。甲站有冷站、充电区和既有总表，乙站有分布式光伏、可错峰生产负荷和既有总表。设备点号、控制权、可暂停负荷范围和生产窗口须由园区值班组逐项复核。园区目前按班次复核用电，暂未形成贯穿电表、设备和调节结果的证据链。甲站优先打通只读采集；乙站先以仿真方式校验计划，条件具备后再做人工批准的调控试点。首期无自动闭环控制，控制权留给现场值班组；通信中断、点位争议或生产冲突时，平台冻结策略并进入人工复核，禁止发控制指令。
平台需保留采集点表、调节登记、计划版本、审批记录、执行记录和量测对账。进入实控前使用同口径基线回放；回落考核需区分负荷迁移、生产计划变化和不可用资源三种原因。建设过程分为点表核验、仿真对账和有人值守的试点；以点表确认、对账通过、回退演练通过分别作为阶段进入条件。交易补贴、对外售电收入和容量补偿均未确认，均不纳入本轮现金流。
测算只评估园区自用时段迁移的电费节约。试算假设为稳定年可迁移电量60万千瓦时、综合峰谷价差0.60元/千瓦时、系统总投资96万元、固定运营费用8万元/年、折旧年限10年、测算期10年、折现率8%。首年投资，收益达成率从50%到85%再到100%。数值只供方案筛选，客户财务签认后才可用于采购决策。"""
# 实现已迁到 presales.scenario.template（P1）；下面保留旧名字供冻结的老流程使用。
from presales.scenario import template as _template
from presales.domain.text import HAN

CHAPTERS = _template.CHAPTERS
MODEL = _template.MODEL
scrub = _template.scrub
case_profile = _template.case_profile
cost_fragments = _template.cost_fragments


def prepare(work, job=None):
    job = job or {"name": NAME, "customer": ALIAS, "brief": BRIEF}
    return _template.prepare(work, job, runtime.ENGINE)
