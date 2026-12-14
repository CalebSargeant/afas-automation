"""The jaaropgaaf: picking its link, fetching it, posting it, and the command around them, all faked."""

from __future__ import annotations

import argparse
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from afas_declaraties import cli, documents

LINKS = [
    ("Mijn loonstroken", "/mijn-loonstroken"),
    ("Jaaropgaaf 2025", "/doc?id=11"),
    ("Jaaropgaaf 2026", "javascript:void(0)"),
    ("Download", "/doc?id=12&name=jaaropgaaf_2026.pdf"),
    ("Nieuws", "/nieuws"),
]


def test_pick_needs_the_word_and_the_year():
    assert documents.pick(LINKS, 2025) == ("Jaaropgaaf 2025", "/doc?id=11")
    assert documents.pick(LINKS, 2026) == ("Download", "/doc?id=12&name=jaaropgaaf_2026.pdf"), (
        "a script link is skipped"
    )
    assert documents.pick(LINKS, 2024) is None
    decoys = [
        ("Jaaropgaaf 2024", "/download?id=20251187"),
        ("Jaaropgaaf 2024, made 03-02-2025", "/doc?id=9"),
    ]
    assert documents.pick(decoys, 2025) is None, "an id or a date isn't the year"
    assert [t for t, _ in documents.likely(LINKS)] == [
        "Mijn loonstroken",
        "Jaaropgaaf 2025",
        "Jaaropgaaf 2026",
        "Download",
    ]


class Response:
    def __init__(self, status=200, body=b"%PDF-1.7", kind="application/pdf"):
        self.status, self.ok, self._body, self.headers = (
            status,
            status < 400,
            body,
            {"content-type": kind},
        )

    def body(self):
        return self._body


def page_answering(response, seen):
    request = SimpleNamespace(get=lambda url, timeout: seen.append(url) or response)
    return SimpleNamespace(
        url="https://portal.example.invalid/mijn-documenten",
        context=SimpleNamespace(request=request),
    )


def test_fetch_wants_a_pdf_from_the_signed_in_context():
    seen = []
    assert documents.fetch(page_answering(Response(), seen), "/doc?id=11") == b"%PDF-1.7"
    assert seen == ["https://portal.example.invalid/doc?id=11"]
    with pytest.raises(documents.DocumentError, match="not a PDF"):
        documents.fetch(
            page_answering(Response(body=b"<html>sign in</html>", kind="text/html"), []), "/doc"
        )


def test_deliver_posts_the_file_with_the_token():
    got = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            got["auth"] = self.headers["Authorization"]
            got["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/internal/tax-doc"
        assert (
            documents.deliver(
                url, "t0k", 2026, "jaaropgaaf-afas", "Jaaropgaaf 2026 (AFAS).pdf", b"%PDF"
            )
            == 201
        )
    finally:
        srv.shutdown()
        srv.server_close()
    assert got["auth"] == "Bearer t0k"
    for part in (
        b'name="year"\r\n\r\n2026',
        b'name="item"\r\n\r\njaaropgaaf-afas',
        b'filename="Jaaropgaaf 2026 (AFAS).pdf"',
        b"%PDF",
    ):
        assert part in got["body"]


class Store:
    def __init__(self, fetched=False):
        self.fetched, self.recorded, self.said = fetched, [], set()

    def interaction_seen(self, conn, key):
        return key in self.said

    def claim_slack_interaction(self, conn, key, kind, actor):
        self.said.add(key)

    @contextmanager
    def connect(self, dsn):
        yield object()

    def ensure_schema(self, conn):
        pass

    def document_fetched(self, conn, kind, year):
        return self.fetched

    def record_document(self, conn, kind, year, sha):
        self.recorded.append((kind, year))

    @contextmanager
    def browser_lock(self, conn):
        yield True


def cfg():
    return SimpleNamespace(
        database_url="postgresql://x/y",
        insite_host="portal.example.invalid",
        documents_page="/mijn-documenten",
        tax_intake_url="http://tax.example.invalid/internal/tax-doc",
        tax_intake_token="t0k",
        tax_intake_item="jaaropgaaf-afas",
        require_tax_intake=lambda: None,
        profile_dir="/tmp/profile",
        op_item="item",
        op_vault="vault",
    )


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(told=[], sessions=0, posted=[], visited=[])
    page = SimpleNamespace(
        goto=lambda url, **k: w.visited.append(url), wait_for_timeout=lambda ms: None
    )

    @contextmanager
    def session(*a, **k):
        w.sessions += 1
        yield object(), page

    monkeypatch.setattr(cli, "open_session", session)
    monkeypatch.setattr(cli, "notify", lambda cfg, text: w.told.append(text) or True)
    monkeypatch.setattr(cli.documents, "links", lambda p: LINKS)
    monkeypatch.setattr(cli.documents, "fetch", lambda p, href: b"%PDF-" + href.encode())
    monkeypatch.setattr(cli.documents, "deliver", lambda *a: w.posted.append(a[2:5]) or 201)
    return w


def run(**kw):
    return argparse.Namespace(year=kw.get("year", 2025), list=kw.get("list", False))


def test_fetches_once_then_signs_in_no_more(world, monkeypatch):
    s = Store()
    monkeypatch.setattr(cli, "store", s)
    assert cli.cmd_jaaropgaaf(cfg(), run()) == 0
    assert world.visited == ["https://portal.example.invalid/mijn-documenten"]
    assert world.posted == [
        (2025, "jaaropgaaf-afas", "Jaaropgaaf 2025 (AFAS).pdf")
    ] and s.recorded == [("jaaropgaaf", 2025)]
    assert "The 2025 jaaropgaaf is in the tax pack" in world.told[-1]
    monkeypatch.setattr(cli, "store", Store(fetched=True))
    assert cli.cmd_jaaropgaaf(cfg(), run()) == 0 and world.sessions == 1, "no sign-in once it's in"


def test_list_posts_links_and_fetches_nothing(world, monkeypatch):
    monkeypatch.setattr(cli, "store", Store())
    assert cli.cmd_jaaropgaaf(cfg(), run(list=True)) == 0
    assert (
        "- Jaaropgaaf 2025: /doc?id=11" in world.told[-1]
        and "Nieuws" not in world.told[-1]
        and not world.posted
    )


def test_not_there_yet_waits_for_tomorrow(world, monkeypatch):
    s = Store()
    monkeypatch.setattr(cli, "store", s)
    _today(monkeypatch, 2)
    assert cli.cmd_jaaropgaaf(cfg(), run(year=2024)) == 0 and not world.posted and not s.recorded


def _today(monkeypatch, month):
    class Pinned(cli.date):
        @classmethod
        def today(cls):
            return cls(2026, month, 10)

    monkeypatch.setattr(cli, "date", Pinned)


def test_no_match_by_march_says_so_once(world, monkeypatch):
    s = Store()
    monkeypatch.setattr(cli, "store", s)
    alerts = []
    monkeypatch.setattr(cli, "alert", lambda c, text: alerts.append(text) or True)
    _today(monkeypatch, 2)
    assert cli.cmd_jaaropgaaf(cfg(), run(year=2024)) == 0 and not alerts, "February: still early"
    _today(monkeypatch, 3)
    for _ in range(2):
        assert cli.cmd_jaaropgaaf(cfg(), run(year=2024)) == 0
    assert len(alerts) == 1 and "No 2024 jaaropgaaf link matched" in alerts[0]
    assert not world.posted and not s.recorded


def test_list_ignores_a_file_that_is_already_in(world, monkeypatch):
    monkeypatch.setattr(cli, "store", Store(fetched=True))
    assert cli.cmd_jaaropgaaf(cfg(), run(list=True)) == 0
    assert "Jaaropgaaf 2025" in world.told[-1] and not world.posted


def test_a_killed_jaaropgaaf_points_at_the_tax_pack(monkeypatch):
    said = []
    monkeypatch.setattr(cli, "alert", lambda c, text: said.append(text) or True)
    monkeypatch.setattr(cli.os, "_exit", lambda code: None)
    cli._terminated(cfg(), "jaaropgaaf")
    assert "Check the tax pack." in said[0]


def test_without_the_page_it_lists_once_a_year(world, monkeypatch):
    s = Store()
    monkeypatch.setattr(cli, "store", s)
    unset = SimpleNamespace(**{**cfg().__dict__, "documents_page": ""})
    for _ in range(2):
        assert cli.cmd_jaaropgaaf(unset, run()) == 0
    assert len(world.told) == 1 and "Set DOCUMENTS_PAGE_PATH" in world.told[0]
    assert world.sessions == 1 and not world.posted and world.visited == [], "the start page, once"


def test_a_failed_fetch_records_nothing(world, monkeypatch):
    s = Store()
    monkeypatch.setattr(cli, "store", s)

    def refuse(page, href):
        raise documents.DocumentError("not a PDF")

    monkeypatch.setattr(cli.documents, "fetch", refuse)
    with pytest.raises(documents.DocumentError):
        cli.cmd_jaaropgaaf(cfg(), run())
    assert not s.recorded and not world.posted, "tomorrow's run tries again"
