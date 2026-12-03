"""方案正文里不能点名历史案例里的其他客户（陷阱工况发现：写作引用了别家客户的名字）。"""

import json

from presales.agents import prompts
from presales.gates import sections


def test_customer_names_come_from_case_file_names():
    names = sections.case_customer_names(
        ["06-历史案例-澜川电子厂.docx", "案例_星河科技有限公司.pdf"]
    )
    assert names == ["澜川电子厂", "澜川", "星河科技有限公司", "星河科技"]
    assert sections.case_customer_names(["历史案例-A厂.docx"]) == ["A厂"], (
        "太短的简称不收，免得误伤"
    )


def test_section_naming_another_customer_is_returned(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / sections.OTHER_CUSTOMERS).write_text(
        json.dumps(["澜川电子厂", "澜川"], ensure_ascii=False)
    )
    body = "## 空压站优化\n澜川电子厂案例证明，群控结合检漏能够形成节电效果。"
    problems = sections._other_customer_problems(tmp_path, body)
    assert problems and "澜川电子厂、澜川" in problems[0] and "同类项目经验表明" in problems[0]
    assert sections._other_customer_problems(tmp_path, "## 空压站优化\n同类项目经验表明……") == []


def test_no_case_files_means_no_check(tmp_path):
    assert sections._other_customer_problems(tmp_path, "澜川电子厂") == []


def test_writer_rule_says_cases_are_only_for_style():
    assert "历史案例只作写法参考：不写其客户名称，不引用其数字" in prompts._COMMON
