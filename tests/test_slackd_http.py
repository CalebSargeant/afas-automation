"""Clicks passed on over HTTP by the service that holds the Slack app's socket."""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from slack_bolt import App
from slack_sdk import WebClient
from slack_sdk.web import SlackResponse

from afas_declaraties import slackd
from afas_declaraties.config import Config, ConfigError
from afas_declaraties.slack_blocks import TRIP_CALLBACK

SECRET = "signing-secret"
#: What parse_trip complains about when the modal is submitted empty.
TRIP_ERRORS = {"day", "km", "transport", "origin", "destination", "purpose"}


@pytest.fixture
def reached(monkeypatch):
    """What a handler was given. Stays empty when a request is refused."""
    seen = []
    real = slackd.read_trip_modal

    def read(values):
        seen.append(values)
        return real(values)

    monkeypatch.setattr(slackd, "read_trip_modal", read)
    return seen


@pytest.fixture
def port(monkeypatch, reached):
    monkeypatch.setattr(
        slackd,
        "App",
        lambda **kw: App(**kw, token_verification_enabled=False),
    )
    who = {"ok": True, "team_id": "T1", "user_id": "UBOT", "bot_id": "B1", "bot_user_id": "UBOT"}
    monkeypatch.setattr(
        WebClient,
        "auth_test",
        lambda self, **kw: SlackResponse(
            client=self,
            http_verb="POST",
            api_url="",
            req_args={},
            data=who,
            headers={},
            status_code=200,
        ),
    )
    cfg = SimpleNamespace(
        slack_bot_token="xoxb-x",
        slack_app_token="",
        slack_signing_secret=SECRET,
        slack_channel="C1",
        database_url="",
        approver_ids=frozenset({"U1"}),
        require_slack=lambda: None,
    )
    server = slackd.http_server(slackd.build_app(cfg), port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def post(port, payload, *, secret=SECRET, path=slackd.HTTP_PATH):
    body = urlencode({"payload": json.dumps(payload)})
    ts = str(int(time.time()))
    digest = hmac.new(secret.encode(), f"v0:{ts}:{body}".encode(), hashlib.sha256).hexdigest()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(
        "POST",
        path,
        body,
        {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Slack-Request-Timestamp": ts,
            "X-Slack-Signature": f"v0={digest}",
        },
    )
    resp = conn.getresponse()
    return resp.status, resp.read().decode()


def trip(user):
    return {
        "type": "view_submission",
        "team": {"id": "T1"},
        "user": {"id": user, "team_id": "T1"},
        "trigger_id": "1.2",
        "view": {"type": "modal", "callback_id": TRIP_CALLBACK, "state": {"values": {}}},
    }


def test_a_modal_gets_its_field_errors_back_in_the_response(port):
    status, body = post(port, trip("U1"))
    assert status == 200
    answer = json.loads(body)
    assert answer["response_action"] == "errors"
    assert set(answer["errors"]) == TRIP_ERRORS


def test_the_approver_list_still_applies(port, reached):
    status, body = post(port, trip("U2"))
    assert status == 200
    assert json.loads(body)["errors"] == {"purpose": "You may not record trips."}
    assert reached == []


def test_a_wrong_signature_is_refused(port, reached):
    status, _ = post(port, trip("U1"), secret="other")
    assert status == 401
    assert reached == []


def test_only_the_interactions_path_answers(port, reached):
    assert post(port, trip("U1"), path="/other")[0] == 404
    assert reached == []


@pytest.mark.parametrize(
    ("length", "status"),
    [
        (None, 411),
        ("", 400),
        ("many", 400),
        ("-1", 400),
        (str(slackd.HTTP_MAX_BODY_BYTES + 1), 413),
    ],
)
def test_a_bad_body_length_is_refused_unread(port, reached, length, status):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.putrequest("POST", slackd.HTTP_PATH)
    if length is not None:
        conn.putheader("Content-Length", length)
    conn.endheaders()
    assert conn.getresponse().status == status
    assert reached == []


def test_a_body_at_the_limit_is_read(port):
    body = "x" * slackd.HTTP_MAX_BODY_BYTES
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", slackd.HTTP_PATH, body)
    # Unsigned, so Bolt refuses it: that it got as far as Bolt is the point.
    assert conn.getresponse().status == 401


@pytest.mark.parametrize(("alive", "beats"), [(True, 2), (False, 1)])
def test_the_heartbeat_stops_with_the_server(monkeypatch, alive, beats):
    class Stop(Exception):
        pass

    sleeps, touched = [], []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) > 1:
            raise Stop

    thread = SimpleNamespace(start=lambda: None, is_alive=lambda: alive)
    monkeypatch.setattr(slackd, "http_server", lambda app: SimpleNamespace(serve_forever=None))
    monkeypatch.setattr(slackd.threading, "Thread", lambda **kw: thread)
    monkeypatch.setattr(slackd.time, "sleep", sleep)
    monkeypatch.setattr(slackd, "_touch_heartbeat", lambda: touched.append(1))
    with pytest.raises(Stop):
        slackd._serve_http("app")
    assert len(touched) == beats


def test_the_http_switch_picks_http_over_the_socket(monkeypatch):
    served = []
    monkeypatch.setattr(slackd, "build_app", lambda cfg: "app")
    monkeypatch.setattr(slackd.store, "connect", lambda url: _Null())
    monkeypatch.setattr(slackd.store, "ensure_schema", lambda conn: None)
    monkeypatch.setattr(slackd, "_serve_http", served.append)
    monkeypatch.setattr(slackd, "SocketModeHandler", lambda *a: pytest.fail("opened a socket"))
    slackd.run(SimpleNamespace(database_url="", slack_http=True, dry_run=True, approver_ids=["U1"]))
    assert served == ["app"]


class _Null:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return None


@pytest.mark.parametrize(
    ("http_on", "app_token", "secret", "ok"),
    [
        ("false", "xapp", "", True),
        ("false", "xapp", "s", True),
        ("false", "", "s", False),
        ("true", "", "s", True),
        ("true", "xapp", "", False),
    ],
)
def test_slack_needs_the_credential_of_its_transport(monkeypatch, http_on, app_token, secret, ok):
    for key, value in {
        "DATABASE_URL": "postgresql://x/y",
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/a",
        "HOME_PAGE_PATH": "/b",
        "SLACK_BOT_TOKEN": "xoxb",
        "SLACK_CHANNEL_ID": "C1",
        "SLACK_HTTP": http_on,
        "SLACK_APP_TOKEN": app_token,
        "SLACK_SIGNING_SECRET": secret,
    }.items():
        monkeypatch.setenv(key, value)
    cfg = Config.from_env()
    if ok:
        cfg.require_slack()
    else:
        with pytest.raises(ConfigError):
            cfg.require_slack()
