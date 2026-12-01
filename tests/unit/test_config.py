import pytest
import yaml
from pydantic import ValidationError

from presales.config import DEFAULT_PATH, load_config


def test_default_config_loads():
    config = load_config()
    assert [t.name for t in config.length.tiers] == ["简版", "规划", "标准", "决策", "满额"]
    assert config.context.budgets["交底"] >= 1000
    assert config.figures.technical_slots == ["11", "21", "22"]


def test_tier_needs_exactly_one_source(tmp_path):
    data = yaml.safe_load(DEFAULT_PATH.read_text())
    data["length"]["tiers"][0] = {"name": "坏档", "target": 5000, "refs": ["FA001"]}
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(data, allow_unicode=True))
    with pytest.raises(ValidationError, match="坏档"):
        load_config(bad)


def test_caps_are_sorted_ascending():
    config = load_config()
    for caps in (config.scoring.text_caps, config.scoring.figure_caps):
        belows = [c.below for c in caps]
        assert belows == sorted(belows)
