# ruff: noqa
"""探针：写作代理在资料库模式下到底能不能用只读工具。临时目录里复制一份资料库，问一句，看有没有工具调用。

用法：python probe_tools.py <运行编号>
"""

import shutil
import sys
import tempfile
from pathlib import Path

from presales.config import load_config
from presales.domain import messages
from presales.llm.gateway import serve_gateway
from presales.llm.local_ark import load_local_ark
from presales.pipeline import materials
from presales.runtime import opencode, sessions
from presales.settings import load_settings

st = load_settings()
src = st.projects_dir / sys.argv[1] / "workspace" / "资料库"
work = Path(tempfile.mkdtemp(prefix="probe-"))
shutil.copytree(src, work / "资料库")
config = load_config()
ledger = sessions.Ledger(work)
local_ark = load_local_ark()
with serve_gateway(local_ark=local_ark) as gateway:
    route = opencode.ModelRoute(gateway.url, gateway.token)
    path = opencode.write_config(work, route, "doubao", materials.agents(use_library=True))
    env = opencode.server_env(work, path, route)
    with opencode.OpencodeServer(st.opencode_binary, work, env) as server:
        pool = sessions.ChapterSessions(server, work, ledger, 2, config.context)
        pool.read_agents = frozenset({"writer"})
        for question in (
            "用 read 工具打开 资料库/概览.md，原样输出它的第一行，不要输出别的。",
            "在 资料库/ 里用 grep 搜“防火间距”，告诉我原文怎么写的，并给出文件名。",
        ):
            try:
                text, _ = pool.ask("probe", "探针", {messages.HEAD: question})
                rows = [l for l in ledger.path.read_text().splitlines() if l.strip()]
                import json

                print("问：", question)
                print("工具：", json.loads(rows[-1]).get("tools"))
                print("答：", text[:300])
            except Exception as error:
                print("失败：", type(error).__name__, str(error)[:500])
print("花费", ledger.spent())
shutil.rmtree(work, ignore_errors=True)
