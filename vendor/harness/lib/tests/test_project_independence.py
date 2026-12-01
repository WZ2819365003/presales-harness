#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""元测试：全套测试的结果不得随 `.current_project` 指哪个项目而变。

**为什么单列一道元测试**：这类耦合是"看不见的"——每个用例单看都合理，
只有把当前项目换掉才暴露。实测（问题清单 3.1）：
`.current_project` 指向 汇报简版 时 13 红、指向 临港物流园区 时 5 红、
指向 算电协同 时 8 红，**不存在一个能让全套绿的当前项目**，测试套件在说谎。
修完之后如果没有这道闸，下一个用例照旧会 `glob("projects/*/配置/xxx.json")`，
而红要等到别人切了项目才会出现。

做法：把 `.current_project` 依次指向每个真实项目，各起一个子进程跑一遍全套
（排除本文件自身，否则无限递归），比对三样东西：

1. `test_failure_set_is_identical_under_every_real_project` —— **本工作包真正拥有的判据**：
   各项目下的失败集合必须逐项相同。集合不同 ⇒ 一定有用例在读当前项目。
2. `test_suite_is_green_under_every_real_project` —— 套件整体健康：那个公共失败集合应为空。
   它红而 ① 绿时，问题**不是**项目耦合，而是某个闸/某个用例本身当下就是红的
   （多代理并行改同一棵树时常见），断言消息会点名到用例。
3. `test_suite_leaves_no_files_in_real_projects` —— 跑完不许在真实项目里留下文件。
   原先 `test_release` 的逃逸用例会往"当时恰好是当前项目"的那个项目里真写一份 docx
   （实测：临港物流园区的 中间件/待发布/ 平白多出一份交付件）。

约 6 秒 × 项目数，一次跑完三条判据共用。

本文件自己也遵守同一条纪律：`.current_project` 逐字节还原（走 conftest 的
`point_current_project`），session 级守卫会复核。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import NESTED_ENV, ROOT, point_current_project

PROJECTS_DIR = ROOT / "projects"
SELF = Path(__file__).name

# 只看会被测试写脏的三个目录——输入/素材库/预处理 是人放进去的，测试根本不碰。
WATCHED = ("备份", "输出", "中间件")

_FAILED = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.M)


def _real_projects() -> list[Path]:
    if not PROJECTS_DIR.is_dir():
        return []
    return sorted(p for p in PROJECTS_DIR.iterdir()
                  if p.is_dir() and (p / "配置").is_dir())


def _inventory() -> dict[str, list[str]]:
    """真实项目里三个易脏目录的文件清单（相对路径 + 大小）。"""
    inv: dict[str, list[str]] = {}
    for proj in _real_projects():
        items: list[str] = []
        for kind in WATCHED:
            d = proj / kind
            if not d.is_dir():
                continue
            for f in sorted(d.rglob("*")):
                if f.is_file():
                    items.append(f"{f.relative_to(proj)}\t{f.stat().st_size}")
        inv[proj.name] = items
    return inv


def _run_suite() -> subprocess.CompletedProcess:
    """起一层子会话跑全套。

    `NESTED_ENV` 告诉子会话"`.current_project` 的会话锁已由父会话持有，别再抢"——
    不给这个标记的话，父持锁、子等锁，直接死等到超时。
    子会话在锁内改指针再还原是允许的，父只在起子进程**之前**写一次。
    """
    return subprocess.run(
        [sys.executable, "-m", "pytest", "lib/tests", "-q",
         f"--ignore=lib/tests/{SELF}", "-p", "no:cacheprovider"],
        capture_output=True, text=True, cwd=ROOT,
        env={**os.environ, NESTED_ENV: "1"})


@pytest.fixture(scope="module")
def sweep() -> dict:
    """把 `.current_project` 依次指向每个真实项目各跑一遍全套，只跑这一次。

    返回 {"失败": {项目名: 失败用例集合}, "清单前": …, "清单后": …}。
    """
    projects = _real_projects()
    if len(projects) < 2:
        pytest.skip(f"真实项目不足两个（{len(projects)}），无从比较")
    before = _inventory()
    失败: dict[str, set[str]] = {}
    for proj in projects:
        with point_current_project(proj):
            r = _run_suite()
        失败[proj.name] = set(_FAILED.findall(r.stdout))
    return {"失败": 失败, "清单前": before, "清单后": _inventory()}


def test_failure_set_is_identical_under_every_real_project(sweep):
    """各真实项目下的失败集合必须逐项相同——这是"去项目耦合"的直接判据。

    集合相同（哪怕都非空）说明没有任何用例在读 `.current_project`；
    集合一旦不同，差集里的用例就是还没去耦合的那几个，直接点名。
    """
    失败 = sweep["失败"]
    公共 = set.intersection(*失败.values())
    漂移 = {k: sorted(v - 公共) for k, v in 失败.items() if v != 公共}
    assert not 漂移, (
        "有用例只在某些项目下红——它们仍在读 `.current_project`：\n  "
        + "\n  ".join(f"当前项目 {k}：{'、'.join(v)}" for k, v in 漂移.items()))


def test_suite_is_green_under_every_real_project(sweep):
    """公共失败集合应为空。

    它红而上一条绿时，红的原因**不是**项目耦合（那几个用例在每个项目下都红），
    而是被测代码或那几个用例本身当下就是红的——多代理并行改同一棵树时常见。
    """
    公共 = set.intersection(*sweep["失败"].values())
    assert not 公共, (
        "全套在每个真实项目下都红同样几条（与当前项目无关，属被测代码或该用例自身的问题）：\n  "
        + "\n  ".join(sorted(公共)))


def _diff_inventory(before: dict, after: dict) -> list[str]:
    out = []
    for name in sorted(set(before) | set(after)):
        b, a = set(before.get(name, [])), set(after.get(name, []))
        out += [f"{name}: 多出 {x}" for x in sorted(a - b)]
        out += [f"{name}: 少了 {x}" for x in sorted(b - a)]
    return out


def test_suite_leaves_no_files_in_real_projects(sweep):
    """跑完整轮，真实项目的 备份/输出/中间件 清单必须与开始时一致。

    只断言"没多没少没变大"，不断言 mtime——闸不写文件，
    但读文件会不会更新时间戳由文件系统决定，那不是测试的副作用。

    发现差异不当场判死：整轮扫描要三十秒，这期间**别人**（另一个代理、
    用户自己开着的 Word）也可能往真实项目里落文件，那不是测试的副作用。
    所以复核一次——再单跑一遍全套，只把**两轮都出现**的那几项算数。
    真漏了写操作的用例必然复现，别人顺手落的文件不会。
    """
    diffs = _diff_inventory(sweep["清单前"], sweep["清单后"])
    if not diffs:
        return
    before = _inventory()
    _run_suite()
    again = set(_diff_inventory(before, _inventory()))
    reproduced = [d for d in diffs if d in again]
    assert not reproduced, (
        "测试在真实项目目录里留下了痕迹（复核仍复现）：\n  " + "\n  ".join(reproduced))
