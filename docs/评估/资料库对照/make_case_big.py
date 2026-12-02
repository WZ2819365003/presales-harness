# ruff: noqa
"""资料库对照实验用的大资料包（全部虚构）：在长材料对照的 8 份资料上再加 3 份长文档，超过 4 万字。

新加的 4 条关键事实故意埋在长文档中段，检验资料多时写作能不能找到。
用法：python make_case_big.py <输出目录>
"""

import random
import subprocess
import sys
from pathlib import Path

import docx

here = Path(__file__).resolve().parent
out = Path(sys.argv[1])
subprocess.run([sys.executable, str(here.parent / "长材料对照/make_case.py"), str(out)], check=True)
rng = random.Random(20261203)


def save(name, title, paragraphs):
    d = docx.Document()
    d.add_heading(title, 0)
    for p in paragraphs:
        if p.startswith("# "):
            d.add_heading(p[2:], 1)
        else:
            d.add_paragraph(p)
    d.save(out / name)


# ---------- 9 冷机与冷库运维日志（12 个月）----------
log = []
for month in range(1, 13):
    log.append(f"# 2025 年 {month} 月")
    for day in (2, 5, 8, 11, 14, 17, 20, 23, 26, 29):
        unit = rng.choice(
            ["甲站 1 号冷机", "甲站 2 号冷机", "乙站 1 号冷机", "乙站速冻间", "甲站 3 号库门"]
        )
        temp = rng.choice(["-19.6", "-20.1", "-18.8", "-21.0", "-19.9"])
        log.append(
            f"{month} 月 {day} 日巡检：{unit} 运行正常，回风温度 {temp}℃，吸气压力 {rng.randint(88, 112)} kPa，"
            f"排气温度 {rng.randint(62, 78)}℃，油位正常。融霜按计划执行，未见结霜异常。"
            f"值班员记录门帘与风幕状态良好，月台作业 {rng.randint(6, 14)} 车次。"
        )
    if month == 7:
        log.append(
            "7 月 18 日专题：经设备厂家现场评估，甲站 2 号冷机压缩机累计运行已到大修周期，"
            "定于 2026 年 3 月计划大修，停机 6 天，期间负荷由 1 号、3 号冷机分担，夜间移峰空间相应减少。"
        )
    log.append(f"{month} 月小结：本月无停机事故，备件消耗正常，下月继续按周巡检。")
save("冷机与冷库运维日志2025.docx", "冷机与冷库运维日志（2025 年）", log)

# ---------- 10 招标技术要求（节选）----------
spec = ["# 一、总体要求"]
for i in range(1, 61):
    spec.append(
        f"{i}. 投标方案应说明第 {i} 项功能的实现方式、数据来源、权限边界和验收方法，"
        "并提供同类项目的运行证明。所有界面须支持中文，关键操作须留存日志不少于 180 天，"
        "接口须提供文档与测试环境，变更须经甲方书面确认后方可上线。"
    )
spec += ["# 二、安全与场地"]
for i in range(1, 31):
    spec.append(
        f"安全条款 {i}：施工与运行须符合园区安全管理规定，动火作业须提前报批，"
        "电气设备须有接地与防雷措施，消防通道保持畅通，夜间作业须两人以上。"
    )
    if i == 9:
        spec.append(
            "储能舱布置要求：储能舱与冷库外墙防火间距不小于 12 米，并设置独立的消防监测与排风。"
        )
spec += ["# 三、平台与数据"]
for i in range(1, 31):
    spec.append(
        f"平台条款 {i}：数据采集频率不低于每 15 分钟一次，历史数据保存不少于 3 年，"
        "报表可导出 Excel，权限按岗位分级，外部访问须经堡垒机。"
    )
    if i == 7:
        spec.append("数据库要求：平台须支持国产数据库（达梦或人大金仓），不得依赖境外云服务。")
save("招标技术要求节选.docx", "海沄冷链园区能源管理平台招标技术要求（节选）", spec)

# ---------- 11 往来邮件汇编 ----------
mail = []
topics = [
    "现场踏勘安排",
    "点位清单补充",
    "电费账单补发",
    "会议纪要确认",
    "方案提纲意见",
    "保密协议",
    "报价口径",
]
for i in range(1, 61):
    t = rng.choice(topics)
    mail.append(f"# 邮件 {i}：{t}")
    mail.append(
        f"发件人：园区运营部；收件人：方案团队。关于{t}，请按上次沟通的口径整理，"
        "涉及数字的部分以园区提供的原始台账为准，如有出入请列出差异说明。"
        "另请注意本周四园区有消防演练，现场人员请提前报备。"
    )
    if i == 17:
        mail.append("财务部补充：合同付款条件须满足首付款不超过合同额 30%，其余按验收节点支付。")
save("往来邮件汇编.docx", "海沄冷链园区项目往来邮件汇编", mail)
print("ok", out)
