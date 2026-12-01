"""录制 → 精确回放：真实调用会被录下，回放按请求哈希原样取回，缺失即报错。"""

import json

import pytest

from materials import context, replay
from presales.runtime.sessions import Transport


class FakeLiveSessions(context.ChapterSessions):
    """模拟“真实调用”：不启动 OpenCode，直接回一段固定文本。"""

    def __init__(self, work):
        super().__init__(None, work, context.Ledger(work), cap=2)

    def _transport(self, agent, session, message, label):
        sid = session or "ses_live_1"
        events = [{"type": "text", "sessionID": sid, "part": {"text": f"回复：{label}"}}]
        stdout = "\n".join(json.dumps(e, ensure_ascii=False) for e in events)
        return Transport(stdout, 0, "", replayed=False)


def test_live_calls_are_recorded_and_replayed_exactly(tmp_path):
    live = FakeLiveSessions(tmp_path)
    slots = {"_head": "现在撰写：## 资源现状", "交底": "虚构交底"}
    text, _ = live.ask("1", "材料-11-1", slots)
    rows = replay.load(tmp_path / "logs/cassette.jsonl")
    assert len(rows) == 1
    assert rows[0]["request"].startswith("现在撰写：## 资源现状")

    work2 = tmp_path / "again"
    replaying = replay.ReplaySessions(work2, context.Ledger(work2), cap=2, rows=rows)
    replayed_text, receipt = replaying.ask("1", "随便什么标签", slots)
    assert replayed_text == text
    assert receipt["replayed"] is True
    assert not (work2 / "logs/cassette.jsonl").exists()


def test_strict_replay_refuses_unknown_calls(tmp_path):
    replaying = replay.ReplaySessions(tmp_path, context.Ledger(tmp_path), cap=2, rows=[])
    with pytest.raises(replay.CassetteMissError):
        replaying.ask("1", "材料-11-1", {"_head": "现在撰写：## X"})


def test_session_cap_applies_in_replay(tmp_path):
    rows = [{"label": "x", "agent": "writer", "request_sha": None, "text": "好"}]
    replaying = replay.ReplaySessions(tmp_path, context.Ledger(tmp_path), cap=1, rows=rows)
    replaying.ask("1", "x", {"_head": "a"})
    with pytest.raises(context.SessionCapExceeded):
        replaying.ask("2", "x", {"_head": "b"})


def test_strict_replay_rejects_changed_request_with_same_label(tmp_path):
    live = FakeLiveSessions(tmp_path)
    live.ask("1", "材料-11-1", {"_head": "原请求"})
    rows = replay.load(tmp_path / "logs/cassette.jsonl")
    work = tmp_path / "replay"
    replaying = replay.ReplaySessions(work, context.Ledger(work), cap=2, rows=rows)
    with pytest.raises(replay.CassetteMissError):
        replaying.ask("1", "材料-11-1", {"_head": "修改后的请求"})
    assert replaying.used == []
