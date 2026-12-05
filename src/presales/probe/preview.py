"""正文探针。模型线程只提交内存快照，后台合并同稿刷新并写公开正文。"""

import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from presales import observability
from presales.probe.archive import append_preview
from presales.probe.draft_stream import DraftStreams

Key = tuple[str, int, int]
_MAX_PARTS = 32


@contextmanager
def capture_drafts(run_dir: Path, writer: str | None) -> Iterator[DraftStreams]:
    """慢消费者只保留每一段最近快照；成功归档的正文由写作流程独立保存。"""
    pending: OrderedDict[Key, tuple[object, str]] = OrderedDict()
    delivered: OrderedDict[Key, tuple[object, str]] = OrderedDict()
    ready = threading.Condition()
    closed = False

    def offer(key: Key, response: object, text: str) -> None:
        with ready:
            if closed:
                return
            pending[key] = response, text
            if len(pending) > _MAX_PARTS:
                pending.popitem(last=False)
            ready.notify()

    def consume() -> None:
        while True:
            with ready:
                ready.wait_for(lambda: pending or closed)
                if not pending:
                    return
                key, (response, text) = pending.popitem(last=False)
            prior, previous = delivered.get(key, (None, ""))
            reset = prior is not response
            value = {
                "section": key[0],
                "draft": key[1],
                "part": key[2],
                "reset": reset,
                "text": text if reset else text[len(previous) :],
            }
            try:
                append_preview(run_dir, writer, value)
            except Exception:  # noqa: BLE001 - 下次快照会补发，不能中止模型响应
                delivered.pop(key, None)
                observability.log.warning("draft_preview_unavailable")
                continue
            delivered[key] = response, text
            delivered.move_to_end(key)
            if len(delivered) > _MAX_PARTS:
                delivered.popitem(last=False)

    worker = threading.Thread(target=consume, name="draft-preview", daemon=True)
    worker.start()
    try:
        yield DraftStreams(offer)
    finally:
        with ready:
            closed = True
            ready.notify()
        worker.join(timeout=1.0)
        with ready:
            pending.clear()
