"""查找收益试算的公开参考资料，检索仅使用固定的公开主题。"""

from __future__ import annotations

from collections.abc import Collection
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from presales import observability

_POLICY = {
    "title": "国家发展改革委关于进一步完善分时电价机制的通知",
    "url": "https://zfxxgk.ndrc.gov.cn/web/iteminfo.jsp?id=18212",
    "summary": "公开政策参考。有效峰谷价差仍须核对适用地区、计价类别和购电口径。",
}


def _official(url: str) -> bool:
    try:
        address = urlsplit(url)
        host = address.hostname or ""
    except ValueError:
        return False
    return address.scheme == "https" and host.endswith((".gov.cn", ".sgcc.com.cn", ".csg.cn"))


def _search(topic: str, terms: tuple[str, ...]) -> list[dict[str, str]]:
    url = "https://www.bing.com/search?" + urlencode({"format": "rss", "q": topic})
    try:
        with urlopen(Request(url), timeout=7) as response:  # noqa: S310 - fixed HTTPS origin
            data = response.read(128_000)
        if b"<!" in data:
            return []
        rss = ElementTree.fromstring(data)  # noqa: S314 - size bounded, declarations rejected
    except (OSError, ValueError, ElementTree.ParseError):
        observability.log.warning("finance_reference_search_failed")
        return []
    results = []
    for item in rss.findall("./channel/item"):
        link, title = item.findtext("link", ""), item.findtext("title", "")
        if _official(link) and all(term in title for term in terms):
            results.append({"url": link, "title": title[:180],
                            "summary": "公开参考资料，须核对项目适用口径。"})  # fmt: skip
    return results[:3]


def financial_references(missing: Collection[str]) -> list[dict[str, str]]:
    """找政策和公开口径链接。资料是参考，项目实际数仍需有可核对的出处。"""
    if "综合价差" in missing:
        return _search("工商业 分时电价 峰谷 代理购电 site:gov.cn", ("电价",)) or [_POLICY]
    if missing:
        return _search("节能改造 投资 节电量 测算 节能量 site:gov.cn", ("节能",))
    return []
