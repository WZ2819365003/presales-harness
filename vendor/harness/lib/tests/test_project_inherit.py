#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""派生件继承（工作包 C2）：`母本` + `extends` 的合并视图。

实测背景：某港区汇报简版是完整版的派生件（事实、数字、口径完全一致，只做取舍压缩），
可它把母本的 **42 条**数据来源登记逐条抄了一遍。抄本一旦出现，母本改一个数字，
派生件不会跟着改，也没有任何机器提示——两份件从此各说各话。

本测试验四件事：
1. 派生件只写 `{"extends": "母本"}`，合并视图里就有母本的全部登记；
2. 派生件写了同名项（同 id / 同 case_id / 同术语）时，以派生件为准；
3. 三个闸的**读取点**确实换成了合并视图（不是只有模块自己能合并）；
4. 母本更新而派生件未同步时，`check_draft_sync` 出提示级命中（不是阻断）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import project_config as PC  # noqa: E402
from conftest import build_mini_project, point_current_project  # noqa: E402


# ── 夹具：一对母本／派生件 ──────────────────────────────────────────────────
def _write(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def 母本与派生件(tmp_path) -> tuple[Path, Path]:
    """两个各自完整的最小项目：派生件的 `母本` 字段指向母本，但还没写 extends。"""
    母本 = build_mini_project(tmp_path / "母本")
    派生 = build_mini_project(tmp_path / "派生")

    # 母本登记两条事实、一条术语、一个参照案例。
    src = _read(母本 / "配置" / "数据来源.json")
    src["登记"].append({
        "id": "F-M01", "规范文本": "母本登记的外部事实", "类别": "外部事实",
        "证据": {"出处": "母本的出处"}, "作用域": [], "失效时间": None, "豁免理由": None,
    })
    _write(母本 / "配置" / "数据来源.json", src)
    _write(母本 / "配置" / "术语表.json",
           {"统一术语": {"园区": "物流园区", "储能站": "储能电站"}, "例外": ["园区级智算中心"]})
    cfg = _read(母本 / "配置" / "项目配置.json")
    cfg["参照案例"] = [{"case_id": "母本案例", "参照": ["写作画像"], "说明": "母本登记"}]
    cfg["外部参考件"] = []
    _write(母本 / "配置" / "项目配置.json", cfg)

    # 派生件：只声明母本，暂不继承——各用例按自己的场景补 extends。
    cfg = _read(派生 / "配置" / "项目配置.json")
    cfg["母本"] = str(母本)
    _write(派生 / "配置" / "项目配置.json", cfg)
    return 母本, 派生


def _继承(派生: Path, *, 数据来源=None, 术语表=None, 参照案例=None) -> None:
    if 数据来源 is not None:
        _write(派生 / "配置" / "数据来源.json", {"extends": "母本", **数据来源})
    if 术语表 is not None:
        _write(派生 / "配置" / "术语表.json", {"extends": "母本", **术语表})
    if 参照案例 is not None:
        cfg = _read(派生 / "配置" / "项目配置.json")
        cfg["参照案例"] = {"extends": "母本", "增量": 参照案例}
        _write(派生 / "配置" / "项目配置.json", cfg)


# ── ① 只写 extends：合并视图里有母本的全部登记 ──────────────────────────────
def test_extends_only_inherits_everything(母本与派生件):
    母本, 派生 = 母本与派生件
    _继承(派生, 数据来源={}, 术语表={}, 参照案例=[])

    src = PC.load_merged("数据来源", root=派生)
    ids = {i["id"] for i in src["登记"]}
    assert {"F-T01", "F-M01"} <= ids, f"母本的登记没被继承：{ids}"
    assert src["事实型章节"] == _read(母本 / "配置" / "数据来源.json")["事实型章节"]

    terms = PC.load_merged("术语表", root=派生)
    assert terms["统一术语"] == {"园区": "物流园区", "储能站": "储能电站"}
    assert terms["例外"] == ["园区级智算中心"]

    cases = PC.load_merged("参照案例", root=派生)
    assert [c["case_id"] for c in cases] == ["母本案例"]

    # 派生件自己那份文件里一条登记都没有——继承不是"抄一遍"。
    assert _read(派生 / "配置" / "数据来源.json").get("登记") is None


# ── ② 增量覆盖同名项 ────────────────────────────────────────────────────────
def test_increment_overrides_same_key(母本与派生件):
    母本, 派生 = 母本与派生件
    _继承(
        派生,
        数据来源={"登记": [
            {"id": "F-M01", "规范文本": "派生件改写过的同一条事实"},
            {"id": "F-D02", "规范文本": "派生件独有的事实", "类别": "示意值",
             "证据": {"标注句式": "以下数值为示意值，实际以甲方核定为准"},
             "作用域": [], "失效时间": None, "豁免理由": None},
        ]},
        术语表={"统一术语": {"园区": "临港园区", "重卡": "新能源重卡"}},
        参照案例=[{"case_id": "母本案例", "说明": "派生件改写了参照说明"},
                  {"case_id": "派生案例", "参照": ["章节结构"], "说明": "派生件新增"}],
    )

    src = PC.load_merged("数据来源", root=派生)
    by = {i["id"]: i for i in src["登记"]}
    assert by["F-M01"]["规范文本"] == "派生件改写过的同一条事实"
    # 逐字段覆盖，不是整条替换：母本给的证据字段要留着，否则闸会判"没有证据的登记"。
    assert by["F-M01"]["证据"] == {"出处": "母本的出处"}
    assert by["F-M01"]["类别"] == "外部事实"
    assert "F-D02" in by and "F-T01" in by

    terms = PC.load_merged("术语表", root=派生)
    assert terms["统一术语"] == {"园区": "临港园区", "储能站": "储能电站", "重卡": "新能源重卡"}

    cases = {c["case_id"]: c for c in PC.load_merged("参照案例", root=派生)}
    assert cases["母本案例"]["说明"] == "派生件改写了参照说明"
    assert cases["母本案例"]["参照"] == ["写作画像"]      # 未写的字段继承母本
    assert "派生案例" in cases


# ── ③ 三个闸的读取点确实换成了合并视图 ──────────────────────────────────────
def test_gates_read_the_merged_view(母本与派生件, monkeypatch):
    母本, 派生 = 母本与派生件
    _继承(派生, 数据来源={}, 术语表={}, 参照案例=[])

    import check_fact_safety as FS
    # 事实登记的唯一读取入口（`load_registry`）在合并链的最下一层接的就是本模块，
    # 它带 project 参数，不必切当前项目。
    reg = FS.load_registry(派生)
    assert any(i.get("规范文本") == "母本登记的外部事实" for i in reg["登记"]), \
        "check_fact_safety 仍在读派生件自己那份，没走合并视图"

    with point_current_project(派生, monkeypatch):
        import check_report_style as RS
        terms, exempt = RS._terms()
        assert terms.get("园区") == "物流园区" and "园区级智算中心" in exempt, \
            "check_report_style 仍在读派生件自己那份，没走合并视图"

    # 案例参照闸：整程序跑一遍（它有 --project，不必切当前项目）。
    r = subprocess.run([sys.executable, str(SCRIPTS / "check_case_reference.py"),
                        "--project", str(派生)], capture_output=True, text=True)
    assert "母本案例" in r.stdout, r.stdout


def test_broken_inherited_file_is_execution_error(母本与派生件):
    """母本那份写坏了 → 执行错误（2），不能静默当成"没有登记"放行。

    静默放行的后果是登记表整个不见了而闸照样报绿——闸协议第一节点名的那种失效。
    继承之后，**母本的文件也是本项目闸的输入**，输入损坏的口径必须一视同仁。
    """
    母本, 派生 = 母本与派生件
    _继承(派生, 术语表={})
    (母本 / "配置" / "术语表.json").write_text("{ 坏", encoding="utf-8")

    with pytest.raises(PC.InheritError):
        PC.load_merged("术语表", root=派生)

    with point_current_project(派生):
        r = subprocess.run([sys.executable, str(SCRIPTS / "check_report_style.py")],
                           capture_output=True, text=True)
    assert r.returncode == 2, r.stdout + r.stderr


def test_cycle_is_reported(母本与派生件):
    母本, 派生 = 母本与派生件
    cfg = _read(派生 / "配置" / "项目配置.json")
    cfg["母本"] = str(派生)
    _write(派生 / "配置" / "项目配置.json", cfg)
    _继承(派生, 术语表={})
    with pytest.raises(PC.InheritError):
        PC.load_merged("术语表", root=派生)


# ── ④ 母本更新 → 提示级命中 ────────────────────────────────────────────────
def test_stale_parent_is_reported(母本与派生件, capsys):
    母本, 派生 = 母本与派生件
    _继承(派生, 数据来源={})

    st = {s["继承项"]: s for s in PC.inheritance_status(派生)}
    assert "数据来源" in st

    # 母本比派生件新 → 过期
    import os
    import time
    now = time.time()
    os.utime(母本 / "配置" / "数据来源.json", (now + 10, now + 10))
    assert PC.inheritance_status(派生)[0]["过期"] is True

    import check_draft_sync as DS
    assert DS.report_inheritance(派生) is True
    out = capsys.readouterr().out
    assert "母本已更新·派生件未同步" in out

    # 记下母本指纹后不再按 mtime 判——内容没变就不该报。
    d = _read(派生 / "配置" / "数据来源.json")
    d["母本指纹"] = PC.fingerprint("数据来源", 母本)
    _write(派生 / "配置" / "数据来源.json", d)
    assert PC.inheritance_status(派生)[0]["过期"] is False
    assert DS.report_inheritance(派生) is False


def test_parent_field_accepts_a_sentence(母本与派生件):
    """既有项目的 `母本` 写的是带说明的句子，不能要求用户改写配置才叫"字段生效"。"""
    母本, 派生 = 母本与派生件
    cfg = _read(派生 / "配置" / "项目配置.json")
    cfg["母本"] = f"{母本} 的初步规划方案；本件是其汇报版，事实与口径完全一致。"
    _write(派生 / "配置" / "项目配置.json", cfg)
    assert PC.parent_root(派生) == 母本.resolve()
