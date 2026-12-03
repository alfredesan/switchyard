from pathlib import Path

import pytest
from pydantic import ValidationError

from switchyard.ai.config import TriageConfig, load_triage_config

REPO_CONFIG = Path(__file__).resolve().parents[1] / "config" / "triage.yaml"


def _valid() -> dict:
    return {
        "model": "claude-haiku-5-5",
        "price_per_mtok": {"input": "0.10", "output": "0.50"},
        "max_output_tokens": 2000,
        "timeout_seconds": 60,
        "first_call": {"min_values": 5, "min_pulls": 2},
        "budget": {"calls_per_day": 50, "usd_per_day": "0.50"},
        "prompt": {
            "examples": 15,
            "clean_samples": 5,
            "value_chars": 50,
            "max_chars": 32000,
        },
    }


def test_repo_config_loads():
    cfg = load_triage_config(REPO_CONFIG)
    assert cfg.model == "claude-haiku-5-5"
    assert cfg.budget.calls_per_day == 50


def test_valid_dict_passes():
    TriageConfig.model_validate(_valid())


def test_unknown_key_fails():
    data = _valid()
    data["surprise"] = 1
    with pytest.raises(ValidationError):
        TriageConfig.model_validate(data)


def test_negative_usd_per_day_fails():
    data = _valid()
    data["budget"]["usd_per_day"] = "-0.01"
    with pytest.raises(ValidationError):
        TriageConfig.model_validate(data)
