from contextlib import contextmanager

from switchyard.contracts import load_contract
from switchyard.extractors.sensor_community import PullError
from switchyard.ingest import UPSERT_RUN, log_failed_pull

CONTRACT = load_contract("sensor_community_climate")
URL = "https://example.invalid/filter"


class FakeConnection:
    def __init__(self):
        self.calls = []
        self.transactions = 0
        self.in_transaction = False

    @contextmanager
    def transaction(self):
        self.transactions += 1
        self.in_transaction = True
        try:
            yield
        finally:
            self.in_transaction = False

    def execute(self, sql, params=None):
        self.calls.append((sql, params, self.in_transaction))


def test_pull_error_keeps_batch_id():
    exc = PullError("HTTP 503", url=URL, http_status=503, batch_id="b-1")
    assert exc.batch_id == "b-1"
    assert exc.url == URL
    assert exc.http_status == 503


def test_pull_error_batch_id_defaults_to_none():
    assert PullError("boom", url=URL).batch_id is None


def test_failed_pull_row():
    conn = FakeConnection()
    exc = PullError("HTTP 503", url=URL, http_status=503, batch_id="b-1")

    log_failed_pull(conn, CONTRACT, exc)

    assert conn.transactions == 1
    assert len(conn.calls) == 1
    sql, params, in_transaction = conn.calls[0]
    assert sql == UPSERT_RUN
    assert in_transaction
    assert params["status"] == "failed"
    assert params["batch_id"] == "b-1"
    assert params["source"] == CONTRACT.source
    assert params["url"] == URL
    assert params["http_status"] == 503
    assert params["landing_file"] is None
    assert params["received"] is None
    assert params["error"] == "PullError: HTTP 503"


def test_failed_pull_error_is_first_line_capped():
    conn = FakeConnection()
    message = "request failed: " + "x" * 400 + "\nsecond line"
    exc = PullError(message, url=URL, batch_id="b-2")

    log_failed_pull(conn, CONTRACT, exc)

    params = conn.calls[0][1]
    assert params["http_status"] is None
    assert params["error"] == f"PullError: {message[:300]}"
    assert "second line" not in params["error"]
