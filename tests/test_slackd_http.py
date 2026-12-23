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


@pytest.fixture
def port(monkeypatch):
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
    monkeypatch.setattr(
        slackd, "read_trip_modal", lambda values: dict.fromkeys(TRIP_FIELDS, "not-a-value")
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


TRIP_FIELDS = ("day", "km", "transport", "origin", "destination", "purpose")


def post(port, payload, *, secret=SECRET, path=slackd.HTTP_PATH, headers=None):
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
            **(headers or {}),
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
    assert answer["errors"]


def test_the_approver_list_still_applies(port):
    status, body = post(port, trip("U2"))
    assert status == 200
    assert json.loads(body)["errors"] == {"purpose": "You may not record trips."}


def test_a_wrong_signature_is_refused(port):
    status, _ = post(port, trip("U1"), secret="other")
    assert status == 401


def test_only_the_interactions_path_answers(port):
    assert post(port, trip("U1"), path="/other")[0] == 404


def test_an_oversized_body_is_refused_unread(port):
    too_big = {"Content-Length": str(slackd.HTTP_MAX_BODY_BYTES + 1)}
    assert post(port, trip("U1"), headers=too_big)[0] == 413


def test_the_signing_secret_picks_http_over_the_socket(monkeypatch):
    served = []
    monkeypatch.setattr(slackd, "build_app", lambda cfg: "app")
    monkeypatch.setattr(slackd.store, "connect", lambda url: _Null())
    monkeypatch.setattr(slackd.store, "ensure_schema", lambda conn: None)
    monkeypatch.setattr(slackd, "_serve_http", served.append)
    monkeypatch.setattr(slackd, "SocketModeHandler", lambda *a: pytest.fail("opened a socket"))
    slackd.run(
        SimpleNamespace(
            database_url="", slack_signing_secret=SECRET, dry_run=True, approver_ids=["U1"]
        )
    )
    assert served == ["app"]


class _Null:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return None


@pytest.mark.parametrize(
    ("app_token", "secret", "ok"), [("xapp", "", True), ("", "s", True), ("", "", False)]
)
def test_slack_needs_a_socket_token_or_a_signing_secret(monkeypatch, app_token, secret, ok):
    for key, value in {
        "DATABASE_URL": "postgresql://x/y",
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/a",
        "HOME_PAGE_PATH": "/b",
        "SLACK_BOT_TOKEN": "xoxb",
        "SLACK_CHANNEL_ID": "C1",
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
