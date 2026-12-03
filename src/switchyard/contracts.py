"""Consumer-side source contracts (D10): load and validate contracts/<name>.yaml.

Every model forbids unknown keys, so a typo in a contract file fails at load time.
CONTRACTS_DIR overrides the folder; the default is the repo's contracts/.
"""

from __future__ import annotations

import os
import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DEFAULT_CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"

NAME_PATTERN = r"[a-z0-9_]+"
# Characters that are safe unencoded in the filter path (no = & , / ? # or spaces).
URL_TOKEN = re.compile(r"[A-Za-z0-9_.-]+")

# A dotted path into a reading, such as sensor.sensor_type.name.
FieldPath = Annotated[str, Field(pattern=r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$")]
Name = Annotated[str, Field(pattern=rf"^{NAME_PATTERN}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RequestSpec(_Strict):
    endpoint: str = Field(pattern=r"^https://[^?#\s]+/$")
    filters: dict[str, list[str]]
    user_agent: str = Field(min_length=1)
    timeout_seconds: float = Field(gt=0)

    @field_validator("filters")
    @classmethod
    def _filters_are_url_safe(
        cls, filters: dict[str, list[str]]
    ) -> dict[str, list[str]]:
        if not filters:
            raise ValueError("at least one filter is required")
        for key, values in filters.items():
            if not URL_TOKEN.fullmatch(key):
                raise ValueError(
                    f"filter name {key!r} has characters that would need encoding"
                )
            if not values:
                raise ValueError(f"filter {key!r} has no values")
            for value in values:
                if not URL_TOKEN.fullmatch(value):
                    raise ValueError(
                        f"filter value {value!r} has characters that would need encoding"
                    )
        return filters


class TimestampSpec(_Strict):
    field: FieldPath
    format: str = Field(min_length=1)
    timezone: Literal["UTC"]


class RecordSpec(_Strict):
    # None means the response body itself is the list of readings.
    path: FieldPath | None
    source_record_id: FieldPath
    business_key: list[FieldPath] = Field(min_length=1)
    timestamp: TimestampSpec


class SensorSpec(_Strict):
    id: FieldPath
    type: FieldPath
    latitude: FieldPath
    longitude: FieldPath
    indoor: FieldPath


class ValuesSpec(_Strict):
    path: FieldPath
    name_field: FieldPath
    value_field: FieldPath


class MetricSpec(_Strict):
    name: Name
    unit: str = Field(min_length=1)
    source_unit: str | None = None
    scale: Decimal | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _scale_needs_source_unit(self) -> MetricSpec:
        if (self.source_unit is None) != (self.scale is None):
            raise ValueError("source_unit and scale must be set together")
        return self


class IndoorFilter(_Strict):
    # Readings whose sensor.indoor field equals this value are excluded.
    exclude_value: int


class Contract(_Strict):
    name: Name
    source: Name
    request: RequestSpec
    records: RecordSpec
    sensor: SensorSpec
    values: ValuesSpec
    # Keyed by the source's value_type.
    metrics: dict[str, MetricSpec] = Field(min_length=1)
    ignored_value_types: list[str]
    null_spellings: list[str]
    hash_exclude_fields: list[FieldPath]
    sort_lists_before_hash: list[FieldPath]
    indoor_filter: IndoorFilter

    @model_validator(mode="after")
    def _metrics_are_consistent(self) -> Contract:
        names = [metric.name for metric in self.metrics.values()]
        if len(names) != len(set(names)):
            raise ValueError("two value types map to the same metric name")
        overlap = set(self.metrics) & set(self.ignored_value_types)
        if overlap:
            raise ValueError(f"value types both mapped and ignored: {sorted(overlap)}")
        return self

    def request_url(self) -> str:
        """Endpoint plus filters in the path, e.g. .../filter/country=NL&type=BME280,DHT22."""
        query = "&".join(
            f"{key}={','.join(values)}" for key, values in self.request.filters.items()
        )
        return self.request.endpoint + query


def contracts_dir() -> Path:
    return Path(os.environ.get("CONTRACTS_DIR") or DEFAULT_CONTRACTS_DIR)


def load_contract(name: str) -> Contract:
    """Read and validate contracts/<name>.yaml. The file's name field must match."""
    if not re.fullmatch(NAME_PATTERN, name):
        raise ValueError(f"invalid contract name {name!r}")
    path = contracts_dir() / f"{name}.yaml"
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    contract = Contract.model_validate(data)
    if contract.name != name:
        raise ValueError(f"{path} has name {contract.name!r}, expected {name!r}")
    return contract
