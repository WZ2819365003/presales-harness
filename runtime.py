"""Local OpenCode runner. Provider credentials are inherited only by this process."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / "vendor/harness"
BINARY = ROOT / ".runtime/bin/opencode"
MODELS = {
    "doubao": ("豆包 Seed 2.1 Pro", "doubao-seed-2-1-pro-260915", "https://ark.cn-beijing.volces.com/api/v3", "ARK_API_KEY"),
    "deepseek": ("DeepSeek V4 Pro", "deepseek-v4-pro", "https://api.deepseek.com", "DEEPSEEK_API_KEY"),
}
ROLES = {
    "outline": "售前大纲负责人。先阅读方案总纲 Skill 的工作方法，从给定交底拟定一个章节下的二级节。",
    "writer": "售前报告写作子代理。根据提供的已确认大纲、客观材料、槽位契约和写作模板回传 Markdown。",
    "element": "售前方案要素审查子代理。根据提供的模板逐条审查。",
    "benchmark": "售前方案对标审查子代理。根据提供的模板逐条审查。",
}


def dump(path, value):
    temp = path.with_name(path.name + ".new")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temp.replace(path)


def configure(workspace: Path) -> None:
    available = workspace / ".opencode" / "skills"
    for folder, name in [("方案总纲", "outline"), ("逐块撰写", "section-writing")]:
        dest = available / name
        dest.mkdir(parents=True, exist_ok=True)
        skill = (ENGINE / "skills" / folder / "SKILL.md").read_text()
        (dest / "SKILL.md").write_text(skill.replace("name: " + folder, "name: " + name, 1))

    providers = {}
    gateway = os.environ.get("PRESALES_GATEWAY_URL")
    for name, (label, model, url, key) in MODELS.items():
        providers["presales-" + name] = {
            "name": label,
            "env": [key],
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": f"{gateway}/{name}" if gateway else url},
            "models": {model: {"name": label, "limit": {"context": 120000, "output": 8192}}},
        }
    agents = {
        name: {"description": description, "mode": "primary", "system": description}
        for name, description in ROLES.items()
    }
    dump(workspace / "opencode.json", {
        "model": "presales-deepseek/deepseek-v4-pro",
        "providers": providers,
        "agents": agents,
        "permissions": [
            {"action": "*", "resource": "*", "effect": "deny"},
            {"action": "skill", "resource": "*", "effect": "allow"},
        ],
    })


def run(workspace: Path, provider: str, role: str, prompt: str, session: str = "",
        isolated: bool = False) -> tuple[str, str, list[str]]:
    label, model, _, key = MODELS[provider]
    api_key = os.environ.get(key, "")
    if not api_key:
        raise RuntimeError(f"{label}缺少 API Key，请通过本地环境或 Mini 启动入口加载。")
    binary = os.environ.get("PRESALES_OPENCODE") or (str(BINARY) if BINARY.is_file() else shutil.which("opencode"))
    if not binary:
        raise RuntimeError("找不到 OpenCode 2.4.3。")
    home = workspace / ".opencode-state"
    home.mkdir(exist_ok=True, mode=0o700)
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "LANG": "en_US.UTF-8", key: api_key}
    for name in ("DATA", "CONFIG", "STATE", "CACHE"):
        env[f"XDG_{name}_HOME"] = str(home / name.lower())
    if isolated:
        # 不向上查找 .agents/.claude/.opencode，避免全局技能目录注入上下文。
        env.update(OPENCODE_DISABLE_PROJECT_CONFIG="1", OPENCODE_DISABLE_CLAUDE_CODE="1",
                   OPENCODE_CONFIG=str(workspace / "opencode.json"))
    cmd = [binary, "--standalone", "run", "--format", "json", "--agent", role,
           "--model", f"presales-{provider}/{model}"]
    if session:
        cmd += ["--session", session]
    completed = subprocess.run(cmd, input=prompt, text=True, capture_output=True, cwd=workspace,
                               env=env, timeout=155)
    parts, tools, errors = [], [], []
    for line in completed.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        session = event.get("sessionID") or session
        part = event.get("part") or {}
        if event.get("type") == "text":
            parts.append(part.get("text", ""))
        elif event.get("type") == "tool_use":
            tools.append(part.get("tool", "tool"))
        elif event.get("type") == "error":
            err = event.get("error") or {}
            errors.append(str((err.get("data") or {}).get("message") or err.get("name") or "")[:700])
    if completed.returncode or not "".join(parts).strip():
        detail = "；".join(errors) or completed.stderr.strip()[-650:] or f"退出码 {completed.returncode}"
        raise RuntimeError(f"{label} · {role}：{detail.replace(api_key, '[密钥已隐藏]')}")
    return parts[-1].strip(), session, tools
