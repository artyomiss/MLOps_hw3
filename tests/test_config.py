
import pytest

from nimbus.config import get_config


def test_baseline_config():
    config = get_config("baseline")
    assert config["retrieval"]["top_k"] == 3
    assert config["retrieval"]["lexical_weight"] == 0.0


def test_candidate_config():
    config = get_config("candidate")
    assert config["retrieval"]["top_k"] == 8
    assert config["retrieval"]["lexical_weight"] == 0.20


def test_unknown_preset_rejected():
    with pytest.raises(ValueError):
        get_config("unknown")
