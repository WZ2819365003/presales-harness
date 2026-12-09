"""运行诊断的“测算与档位”一节：积累 AI 选项、计入、缺参、三个档位、下限实测和费用。"""

import json

from presales.report import diagnose


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))


def test_calc_and_tier_section_shows_choices_gaps_tiers_and_measure(tmp_path):
    work = tmp_path / "workspace"
    _write(tmp_path / "status.json", {"tier": "auto", "tier_planned": "详版",
                                      "tier_delivered": "详版"})  # fmt: skip
    _write(work / "logs/outline.json", {"测算项": [{"项": "load_shift", "判断": "启用",
                                                    "理由": "有可迁移负荷"}]})  # fmt: skip
    _write(work / "project/配置/项目配置.json", {"测算": {
        "计入": [{"名称": "移峰收益"}], "完整": False,
        "未计入": [{"名称": "固定运维", "原因": "缺参数：运维费"}],
        "待补": [{"标签": "运维费", "原因": "资料里没有"}],
        "测算期": {"取值": 15, "出处": "测算期 15 年"}}})  # fmt: skip
    _write(work / "logs/minimums.json", {
        "写作后估算": 14000, "正文字下限": 25000, "补写": [{"节": "21"}], "补写后估算": 19000,
        "暂存Word": {"实测": {"chars": 19500, "pages": 30, "images": 9},
                     "缺口": [{"项": "正文字", "实测": 19500, "下限": 25000}]}})  # fmt: skip
    text = "\n".join(diagnose._calc_lines(diagnose.calc_and_tier(tmp_path)))
    assert "请求 auto，规划 详版，交付 详版" in text
    assert "load_shift（启用：有可迁移负荷）" in text and "完整 否" in text
    assert "固定运维，缺参数：运维费" in text and "测算期：15" in text
    assert "补写 1 节后约 19000 字" in text and "正文字 19500/25000" in text
