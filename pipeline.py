"""Connect the existing report contracts and release scripts to the browser job."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import runtime

ENGINE = runtime.ENGINE
PROMPTS = ENGINE / "skills/逐块撰写/prompts"
SAMPLE_REFERENCE = """写法结构样例（人工构造，无真实项目事实）：先给出本节拟解决的交付问题和实施顺序。
用两至三个段落说明每步涉及哪个对象、核验依据、触发异常时的处置责任和可交付物。
表格用于横向比较阶段、责任与输出。表前给判断和比较目的，表后解释关键取舍与实施边界。
收束段写清交付的进入条件，以及条件无法满足时保留的待确认项。"""


def setup(work: Path, job: dict) -> None:
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Python resolves its source path, so scripts need a private physical copy.
    shutil.copytree(ENGINE / "lib/scripts", work / "lib/scripts", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("assets", "skills", "docs", "node_modules", "lib/tests", ".claude", ".codex"):
        path = work / name
        if not path.exists():
            path.symlink_to(ENGINE / name, target_is_directory=True)
    if not (work / "project").exists():
        shell(work, "new_project.py", "project", "--type", "决策型", "--chapters",
              job["chapter"], "--no-costing", "--projects-dir", str(work), "--no-date")
    (work / ".current_project").write_text("project\n")
    project = work / "project"
    conf = project / "配置"
    cfg = json.loads((conf / "项目配置.json").read_text())
    cfg.update(客户名称=job["customer"], 报告标题=job["name"], 单文件输出名=job["name"]+".docx",
               框架依据="面向售前决策与实施评审，按决策型报告结构制作单章试写。",
               参照案例说明="首轮按匿名写法样例校准，客户事实只取本项目交底。")
    cfg["参照案例"] = [{"case_id":"不参照", "参照":[], "说明":"采用匿名结构样例进行单章试写。"}]
    cfg["测算章"]["理由"] = "此工作区用于非测算章节试写。"
    runtime.dump(conf / "项目配置.json", cfg)
    facts = json.loads((conf / "数据来源.json").read_text())
    facts["事实型章节说明"] = "本章描述客户输入与拟采取的实施步骤，外部事实须单独登记。"
    runtime.dump(conf / "数据来源.json", facts)
    runtime.dump(conf / "客户交底.json", {"客户名称":job["customer"], "建设需求":job["brief"]})
    (project / "输入" / "交底.md").write_text(job["brief"] + "\n")
    runtime.configure(work)
    gate(work, "harness_run.py", "run", "p0")
    gate(work, "harness_run.py", "run", "p1")


def shell(work: Path, name: str, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {m[3] for m in runtime.MODELS.values()}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run([sys.executable, str(work / "lib/scripts" / name), *args],
                          cwd=work, text=True, capture_output=True, timeout=90, env=env)


def gate(work, name, *args):
    result = shell(work, name, *args)
    if result.returncode not in (0, 1):
        message = (result.stdout + result.stderr).strip().replace(str(work) + "/", "")
        raise RuntimeError(f"{name} · {message[-4000:]}")
    return result


def output_json(text):
    matches = re.findall(r"(?m)^\s*(\{[^\n]+\})\s*$", text)
    if matches:
        return json.loads(matches[-1])
    return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I))


def outline(work, job, event):
    setup(work, job)
    response, session, tools = runtime.run(work, job["writer"], "outline",
        "先使用 skill 工具加载 outline。只拟定章内一个二级小节，用一行 JSON 输出 "
        '{"title":"简洁节名","scope":"本节论证范围和重点"}。不新增客户事实。\n'
        f"章名：{job['chapter']}\n客户交底资料：\n{job['brief']}")
    value = output_json(response)
    title, scope = str(value["title"]).strip(), str(value["scope"]).strip()
    if not title or len(title) > 42 or "\n" in title or not scope or len(scope) > 500:
        raise RuntimeError("大纲输出超出标题或范围长度，请重试。")
    event("大纲", "OpenCode 已拟定章内结构" + ("，调用了 Skill" if "skill" in tools else ""))
    return {"title": title, "scope": scope, "session": session}


def template(path, values):
    items = iter(values)
    return re.sub(r"\{\{(.*?)\}\}", lambda m: m[0] if m[1] == "…" else next(items),
                  path.read_text(), flags=re.S)


def contract():
    text = (ENGINE / "assets/contracts/块级要素契约.md").read_text()
    fill = text[text.index("## 二、"):text.index("## 二·五、")]
    block = text[text.index("### 块型 10"):text.index("### 块型 11")]
    return fill, block


def mechanical_checks(work, candidate):
    scripts = [
        ("颗粒度", "check_granularity.py", "--strict"),
        ("口语", "check_colloquial.py"),
        ("报告体", "check_report_style.py"),
        ("公式语法", "check_formula_syntax.py"),
        ("公式合理性", "check_formula_sanity.py"),
    ]
    feedback = []
    for label, script, *flags in scripts:
        result = shell(work, script, str(candidate), *flags)
        if result.returncode == 1 and script == "check_report_style.py":
            warnings = re.findall(r"\[提示·([^\]]+)\]", result.stdout)
            if warnings and set(warnings) == {"独子小节"}:
                continue
        if result.returncode != 0:
            # Return only gate diagnostics. The whole project or filesystem paths never enter the prompt.
            detail = (result.stdout + result.stderr).replace(str(work) + "/", "").strip()
            feedback.append(f"{label}（{result.returncode}）\n{detail[-1900:]}")
    return "\n\n".join(feedback)


def draft_and_release(work, job, event):
    project = work / "project"
    chosen = job["outline"]
    title, scope = chosen["title"], chosen["scope"]
    heading = f"## {title}"
    outline_text = f"## 第一章 {job['chapter']}\n\n### 1.1 {title}\n\n{scope}\n\n块型：10 实施安排与风险\n分量档：常规\n图表：0 图 1 表\n"
    (project / "预处理" / "大纲.md").write_text(outline_text)
    gate(work, "figure_plan.py")
    (project / "配置" / "大纲已确认").touch()
    gate(work, "harness_run.py", "run", "p2")
    gate(work, "harness_run.py", "run", "p3a")

    fill, block = contract()
    target = "决策型报告，常规档。以下以颗粒度闸实测为准。"
    template_src = PROMPTS / "写作子代理.md"
    values = [outline_text, "##", outline_text, "常规", "4 段且不少于 555 汉字",
              "2 段且不少于 350 汉字", job["brief"], SAMPLE_REFERENCE,
              "用阶段、责任、输出三列承载实施清单；在正文中说明关键判断。", "10 实施安排与风险", block, fill, "常规"]
    prompt = template(template_src, values)
    prompt += f"\n\n最终输出只含从 {heading} 开始的 Markdown 正文。不要报告自检过程。"
    temp = project / "中间件" / "待审.md"
    session_file = temp.with_name("写作会话.txt")
    session = session_file.read_text().strip() if session_file.is_file() else ""
    feedback = previous = ""
    for attempt in range(1, 5):
        event("撰写", f"写作子代理 · 第 {attempt} 稿")
        instruction = (prompt if not feedback else
            f"下列是第 {attempt-1} 稿的复核意见。根据具体意见修订上一稿，保留原有事实口径。"
            f"标题为 {heading}。只返回完整 Markdown，不要代码围栏。\n\n{feedback}\n\n上一稿：\n{previous}")
        if attempt == 1 and temp.is_file():
            raw = temp.read_text()
            event("撰写", "继续复核最近保存的候选稿。")
        else:
            if feedback and not session:
                instruction = prompt + "\n\n" + instruction
            raw, session, _ = runtime.run(work, job["writer"], "writer", instruction, session)
            if session:
                session_file.write_text(session + "\n")
        body = re.sub(r"^```(?:markdown|md)?\s*\n|\n```$", "", raw, flags=re.I).strip()
        previous = body
        if not body or body.splitlines()[0] != heading or re.search(r"(?m)^#{1,6} ", "\n".join(body.splitlines()[1:])):
            feedback = f"只允许一个二级标题，必须是「{heading}」。"
            event("退改", feedback)
            continue
        temp.write_text(body + "\n")
        feedback = mechanical_checks(work, temp)
        if feedback:
            event("退改", feedback)
            continue
        event("机械门禁", "颗粒度、口语、报告体、公式语法与合理性均通过。")
        review = template(PROMPTS / "要素审子代理.md", [block + "\n" + fill, body])
        review += f"\n全章大纲：{outline_text}\n分量档：常规。\n"
        result, feedback = review_stage(work, job["reviewer"], "element", review, "要素审", event)
        if feedback:
            continue
        review = template(PROMPTS / "对标审子代理.md",
                          [SAMPLE_REFERENCE, target, "text", result, body])
        _, feedback = review_stage(work, job["reviewer"], "benchmark", review, "对标审", event)
        if not feedback:
            break
    else:
        raise RuntimeError("本次仍有审查意见待处理。可调整交底后新建任务，或重试。\n" + feedback[-2600:])

    cfg = json.loads((project / "配置/项目配置.json").read_text())
    destination = project / "草稿" / cfg["章节"]["01"]["draft"]
    destination.write_text(body + "\n")
    gate(work, "harness_run.py", "run", "p3")
    event("出件", "草稿已写入，开始装配与回扫。")
    staged = gate(work, "release.py", "--stage-only")
    assembled = gate(work, "harness_run.py", "run", "p4")
    released = gate(work, "harness_run.py", "run", "p5")
    output = project / "输出" / cfg["单文件输出名"]
    if not output.is_file():
        raise RuntimeError("发布脚本未返回 Word 产物。")
    event("发布", "Word 已发布" + ("，门禁有提示项" if max(staged.returncode, assembled.returncode, released.returncode) else "。"))
    return {"preview": body, "filename": output.name}


def review_stage(work, provider, role, prompt, label, event):
    event(label, f"正在运行{label}子代理")
    prompt += '\n完成逐项审查后，独立一行用 JSON 给出最终裁定：{"pass":true,"feedback":""}；' \
              '有实质不通过项时使用 false，并在 feedback 写出具体修改要求。'
    result, _, _ = runtime.run(work, provider, role, prompt)
    verdict = output_json(result)
    if verdict.get("pass") is True:
        event(label, "通过", result)
        return result, ""
    feedback = str(verdict.get("feedback") or "逐项审查未通过，按完整检查结论修订。")
    event("退改", f"{label} · {feedback}", result)
    return result, result
