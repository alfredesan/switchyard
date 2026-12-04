"""Pull one batch from the Sensor.Community v1 filter endpoint and land it (D28).

The body is saved byte for byte to the landing folder. Retries and later steps
read that file with read_landing, never the API. Readings are not filtered or
changed here: bronze stores them as delivered. Coordinates and readings are
never logged.

LANDING_ROOT overrides the landing folder; the default is the repo's data/landing.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from switchyard.contracts import Contract, load_contract

log = logging.getLogger(__name__)

DEFAULT_LANDING_ROOT = Path(__file__).resolve().parents[3] / "data" / "landing"
TS_FORMAT = "%Y%m%dT%H%M%SZ"


class PullError(RuntimeError):
    """A pull that failed. Carries the URL and HTTP status for ops.ingest_runs."""

    def __init__(
        self,
        message: str,
        *,
        url: str,
        http_status: int | None = None,
        batch_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.http_status = http_status
        self.batch_id = batch_id


@dataclass(frozen=True)
class PullResult:
    batch_id: str
    landing_path: Path
    url: str
    http_status: int
    received: int
    readings: list[dict[str, Any]] = field(repr=False)
    started_at: datetime
    finished_at: datetime
    timings: dict[str, float]


def landing_root() -> Path:
    return Path(os.environ.get("LANDING_ROOT") or DEFAULT_LANDING_ROOT)


def parse_readings(body: bytes) -> list[dict[str, Any]]:
    """The body must be a JSON list of objects: ValueError if not JSON, TypeError if the wrong shape."""
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise ValueError(f"body is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise TypeError(f"expected a JSON list, got {type(data).__name__}")
    if not all(isinstance(reading, dict) for reading in data):
        raise TypeError("expected every reading to be a JSON object")
    return data


def read_landing(path: Path | str) -> list[dict[str, Any]]:
    return parse_readings(Path(path).read_bytes())


def _write_once(path: Path, body: bytes) -> None:
    """Write to a temp file, then hard-link it into place.

    os.link fails if the target exists, so an existing file is never
    overwritten and a half-written file never appears under the final name.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"landing file already exists: {path}")
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _ms_since(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def pull(contract: Contract) -> PullResult:
    if contract.records.path is not None:
        raise ValueError(
            f"{contract.name}: this extractor expects a top-level JSON list (records.path must be null)"
        )

    url = contract.request_url()
    started_at = datetime.now(UTC)
    ts = started_at.strftime(TS_FORMAT)
    batch_id = f"{contract.name}-{ts}"
    landing_path = (
        landing_root()
        / contract.source
        / started_at.strftime("%Y-%m-%d")
        / f"{ts}_{batch_id}.json"
    )
    timings: dict[str, float] = {}

    log.info("GET %s", url)
    step = time.perf_counter()
    try:
        response = requests.get(
            url,
            headers={"User-Agent": contract.request.user_agent},
            timeout=contract.request.timeout_seconds,
        )
    except requests.RequestException as exc:
        raise PullError(
            f"request failed: {exc}", url=url, batch_id=batch_id
        ) from exc
    timings["http_get_ms"] = _ms_since(step)

    status = response.status_code
    log.info("HTTP %s from %s", status, url)
    if not 200 <= status < 300:
        raise PullError(
            f"HTTP {status}", url=url, http_status=status, batch_id=batch_id
        )
    body = response.content

    step = time.perf_counter()
    try:
        readings = parse_readings(body)
    except (ValueError, TypeError) as exc:
        raise PullError(
            str(exc), url=url, http_status=status, batch_id=batch_id
        ) from exc
    timings["parse_ms"] = _ms_since(step)

    step = time.perf_counter()
    _write_once(landing_path, body)
    timings["write_ms"] = _ms_since(step)

    finished_at = datetime.now(UTC)
    log.info("%s: %d readings saved to %s", batch_id, len(readings), landing_path)
    return PullResult(
        batch_id=batch_id,
        landing_path=landing_path,
        url=url,
        http_status=status,
        received=len(readings),
        readings=readings,
        started_at=started_at,
        finished_at=finished_at,
        timings=timings,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    result = pull(load_contract("sensor_community_climate"))
    print(f"batch_id:    {result.batch_id}")
    print(f"path:        {result.landing_path}")
    print(f"http_status: {result.http_status}")
    print(f"received:    {result.received}")


if __name__ == "__main__":
    main()
