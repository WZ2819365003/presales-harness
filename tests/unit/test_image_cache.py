"""两级图片缓存：本机没有时从对象存储取回；新图两边都存；远端坏了当作没命中。"""

from presales.figures import images
from presales.storage.object_store import LocalObjectStore

PROMPT = "冷链园区能流示意图"
DATA = b"\x89PNG\r\n\x1a\n" + b"fake-image"


def test_new_image_goes_to_both_levels_and_is_pulled_back(tmp_path):
    remote = LocalObjectStore(tmp_path / "remote")
    first = images.ImageCache(tmp_path / "machine-a", remote)
    images.remember(first, PROMPT, DATA, {"suffix": ".png", "model": "m"})
    assert any(k.startswith(images.REMOTE_PREFIX) for k in remote.list_keys(""))

    other_machine = images.ImageCache(tmp_path / "machine-b", remote)
    hit = images.cached(other_machine, PROMPT)

    assert hit is not None
    path, meta = hit
    assert path.read_bytes() == DATA and meta["model"] == "m"
    assert path.parent == tmp_path / "machine-b", "远端命中后拷回本机"


def test_corrupt_remote_copy_is_a_miss(tmp_path):
    remote = LocalObjectStore(tmp_path / "remote")
    images.remember(images.ImageCache(tmp_path / "a", remote), PROMPT, DATA, {"suffix": ".png"})
    for key in remote.list_keys(images.REMOTE_PREFIX):
        if key.endswith(".png"):
            remote.put(key, b"tampered")

    assert images.cached(images.ImageCache(tmp_path / "b", remote), PROMPT) is None


def test_plain_directory_still_works(tmp_path):
    images.remember(tmp_path, PROMPT, DATA, {"suffix": ".png"})
    assert images.cached(tmp_path, PROMPT) is not None
