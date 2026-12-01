"""可复现记录：配置指纹随参数变化，代码版本取自 git。"""

from presales.config import load_config
from presales.provenance import config_hash, stamp


def test_config_hash_changes_with_any_parameter():
    config = load_config()
    changed = config.model_copy(
        update={"writing": config.writing.model_copy(update={"batch_units": 99})}
    )
    assert config_hash(config) == config_hash(load_config())
    assert config_hash(config) != config_hash(changed)


def test_stamp_has_both_fields():
    fields = stamp(load_config())
    assert set(fields) == {"git_commit", "config_hash"}
    assert len(fields["config_hash"]) == 64
