"""输入把关：看不出是售前项目需求的内容（比如“你好吗？”）不入库，只提示。

两步：
1. 规则（不花钱、立刻出结果）：空的、太短的、纯打招呼/闲聊的直接拦下；带了附件的直接放行
   （资料在附件里，文本栏随便写一句也正常）。
2. 规则拿不准的，问一次写作模型“这是不是一份售前项目需求”（约 1 分钱、1–2 秒）。
   模型连不上或回答看不懂时放行——宁可放过，不误拦真需求。
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError

from presales.llm import local_ark

EXAMPLE = "例如：“某市三甲医院要做 HIS 系统改造，预算约 300 万，明年 6 月上线，需要一份技术方案。”"
_MIN_CHARS = 6
_ASK_CHARS = 1500
_CHITCHAT = {
    "你好", "您好", "你好吗", "您好吗", "嗨", "哈喽", "哈啰", "在吗", "在不在", "在么",
    "早", "早上好", "上午好", "中午好", "下午好", "晚上好", "晚安", "谢谢", "多谢", "感谢",
    "你是谁", "你叫什么", "你能做什么", "你会什么", "干嘛", "干什么", "测试", "试试", "试一下",
    "哈哈", "呵呵", "嗯", "嗯嗯", "好的", "好", "ok", "okay", "hi", "hello", "hey", "test",
    "thanks", "thankyou", "yes", "no", "是", "不是", "随便", "无聊",
}  # fmt: skip


@dataclass(frozen=True)
class Verdict:
    """把关结果：ok=False 时 message 是给用户看的提示。"""

    ok: bool
    message: str = ""
    by: str = "rule"


def _bare(text: str) -> str:
    """去掉标点、空白、表情，转小写，用来比对闲聊。"""
    kept = [c for c in text.lower() if unicodedata.category(c)[0] in {"L", "N"}]
    return "".join(kept)


def by_rules(text: str, *, has_files: bool) -> Verdict | None:
    """规则判断；None = 拿不准，交给模型。"""
    if has_files:
        return Verdict(ok=True)
    bare = _bare(text)
    if not bare:
        return Verdict(ok=False, message=f"请先写下项目需求，或上传客户资料。{EXAMPLE}")
    if bare in _CHITCHAT or re.fullmatch(r"(你好|您好|hi|hello|哈+|嗯+|测试\d*|test\d*)+", bare):
        return Verdict(
            ok=False,
            message=f"这里只接收售前项目需求，闲聊内容不会保存。请写清客户是谁、要建设或解决什么。{EXAMPLE}",
        )
    if len(bare) < _MIN_CHARS:
        return Verdict(
            ok=False, message=f"内容太短，看不出要做什么项目，没有保存。请多写几句。{EXAMPLE}"
        )
    return None


_SYSTEM = (
    "你是售前方案系统的入口把关员。判断用户这段话能不能作为写一份售前方案（技术方案/解决方案/投标方案）的起点。\n"
    "能（ok=true）：提到了客户或行业、要建设/改造/采购的系统或要解决的问题，哪怕很简短、不完整；"
    "或者是一段客户交底、需求材料、招标内容。\n"
    "不能（ok=false）：打招呼、闲聊、问你是谁、和售前项目无关的问题或任务（写诗、算数、翻译等）、"
    "乱码、只说“写个方案”却完全没有客户或内容。\n"
    '只输出 JSON：{"ok": true 或 false, "reason": "不超过 30 字的中文理由"}'
)


def ask_model(text: str) -> Verdict | None:
    """问写作模型；连不上、没配置、回答看不懂都返回 None（放行）。"""
    ark = local_ark.load_local_ark("writer")
    if ark is None:
        return None
    model = ark.model or local_ark.default_model("writer", ark.base_url)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": text[:_ASK_CHARS]},
        ],
        "max_tokens": 80,
        "temperature": 0,
        "thinking": {"type": "disabled"},
    }
    try:
        with ark._post("/chat/completions", json.dumps(payload).encode(), 20) as response:  # noqa: SLF001
            body = json.loads(response.read(65536))
        answer = body["choices"][0]["message"]["content"]
        found = re.search(r"\{.*\}", answer, re.S)
        parsed = json.loads(found.group(0)) if found else {}
    except (HTTPError, OSError, HTTPException, ValueError, KeyError, IndexError, TypeError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("ok"), bool):
        return None
    if parsed["ok"]:
        return Verdict(ok=True, by="model")
    reason = str(parsed.get("reason") or "").strip()[:60]
    hint = f"（{reason}）" if reason else ""
    return Verdict(
        ok=False,
        message=f"这段内容看不出是售前项目需求{hint}，没有保存。请写清客户是谁、要建设或解决什么。{EXAMPLE}",
        by="model",
    )


def screen(text: str, *, has_files: bool) -> Verdict:
    """先规则，拿不准再问模型；模型不可用时放行。"""
    verdict = by_rules(text, has_files=has_files)
    if verdict is not None:
        return verdict
    return ask_model(text) or Verdict(ok=True, by="fallback")
