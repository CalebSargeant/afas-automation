import psycopg
import pytest

from afas_declaraties import store


class FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def flaky(failures: int):
    calls = []

    def connect(dsn, **kwargs):
        calls.append(dsn)
        if len(calls) <= failures:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return FakeConn()

    return connect, calls


def test_connect_retries_a_dropped_connection(monkeypatch):
    connect, calls = flaky(2)
    pauses = []
    monkeypatch.setattr(store.psycopg, "connect", connect)
    monkeypatch.setattr(store.time, "sleep", pauses.append)

    with store.connect("postgresql://x") as conn:
        assert isinstance(conn, FakeConn)

    assert len(calls) == 3
    assert pauses == list(store.CONNECT_RETRY_PAUSES)


def test_connect_gives_up_after_the_last_try(monkeypatch):
    connect, calls = flaky(99)
    monkeypatch.setattr(store.psycopg, "connect", connect)
    monkeypatch.setattr(store.time, "sleep", lambda s: None)

    with pytest.raises(psycopg.OperationalError):
        with store.connect("postgresql://x"):
            pass

    assert len(calls) == len(store.CONNECT_RETRY_PAUSES) + 1
