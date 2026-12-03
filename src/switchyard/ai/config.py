"""Triage settings (D13, D16, D54): load and validate config/triage.yaml.

CONFIG_DIR overrides the folder; the default is the repo's config/.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[3] / "config"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Prices(_Strict):
    input: Decimal = Field(ge=0)
    output: Decimal = Field(ge=0)


class FirstCall(_Strict):
    min_values: int = Field(ge=1)
    min_pulls: int = Field(ge=1)


class Budget(_Strict):
    calls_per_day: int = Field(ge=0)
    usd_per_day: Decimal = Field(ge=0)


class PromptLimits(_Strict):
    examples: int = Field(ge=1, le=50)
    clean_samples: int = Field(ge=0, le=20)
    value_chars: int = Field(ge=10, le=200)
    max_chars: int = Field(ge=1000)


class TriageConfig(_Strict):
    model: str = Field(min_length=1)
    price_per_mtok: Prices
    max_output_tokens: int = Field(ge=100, le=8000)
    timeout_seconds: float = Field(gt=0)
    first_call: FirstCall
    budget: Budget
    prompt: PromptLimits


def config_dir() -> Path:
    return Path(os.environ.get("CONFIG_DIR") or DEFAULT_CONFIG_DIR)


def load_triage_config(path: Path | None = None) -> TriageConfig:
    """Read and validate triage.yaml (default: CONFIG_DIR/triage.yaml)."""
    path = Path(path) if path else config_dir() / "triage.yaml"
    with path.open(encoding="utf-8") as handle:
        return TriageConfig.model_validate(yaml.safe_load(handle))
