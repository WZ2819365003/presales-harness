import pytest

from presales.storage.object_store import InvalidKeyError, LocalObjectStore, ObjectNotFoundError


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path / "store")


def test_put_get_roundtrip(store):
    store.put("runs/RUN-1/交付/方案.docx", b"word")
    assert store.get("runs/RUN-1/交付/方案.docx") == b"word"
    assert store.exists("runs/RUN-1/交付/方案.docx")


def test_list_keys_by_prefix(store):
    store.put("runs/A/x.md", b"1")
    store.put("runs/A/y.md", b"2")
    store.put("runs/B/z.md", b"3")
    assert store.list_keys("runs/A/") == ["runs/A/x.md", "runs/A/y.md"]


def test_missing_object(store):
    with pytest.raises(ObjectNotFoundError):
        store.get("runs/none.md")
    assert not store.exists("runs/none.md")


def test_delete_is_idempotent(store):
    store.put("a.txt", b"1")
    store.delete("a.txt")
    store.delete("a.txt")
    assert not store.exists("a.txt")


@pytest.mark.parametrize("key", ["", "/etc/passwd", "runs/../../secret", "../x"])
def test_bad_keys_are_rejected(store, key):
    with pytest.raises(InvalidKeyError):
        store.put(key, b"x")
