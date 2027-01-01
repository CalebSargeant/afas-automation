"""The Slack click handler.

By default it holds a Socket Mode connection, because the cluster has no public
ingress for this app and does not need one: the pod dials out to Slack.

With ``SLACK_HTTP=true`` it serves signed HTTP inside the cluster
instead. That is for a Slack app shared with another service that already holds
its socket: Slack hands each event to one of an app's connections, so a second
socket would lose about half of both services' clicks. The holder replays ours
to ``POST /slack/interactions`` and passes the response back as its ack.

This process deliberately never drives a browser. It writes decisions to
Postgres and the ``submit`` job does the AFAS work, which keeps the long-lived
WebSocket process small and restartable -- and means a compromised or wedged
Slack handler cannot file a declaration by itself.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_bolt.request import BoltRequest

from . import store
from .config import Config
from .models import RECEIPT_MAX_BYTES, ClaimType, parse_receipt, parse_trip
from .slack_blocks import (
    ADD_RECEIPT,
    ADD_TRIP,
    AHEAD,
    APPROVE,
    CORRECT,
    LEAVE_APPROVE,
    LEAVE_REJECT,
    MODAL_CALLBACK,
    RECEIPT_CALLBACK,
    REJECT,
    SEP,
    TRIP_CALLBACK,
    corrections_modal,
    decided_card,
    parse_ahead_value,
    parse_decision_value,
    read_receipt_modal,
    read_trip_modal,
    receipt_modal,
    trip_modal,
)

logger = logging.getLogger(__name__)

HEARTBEAT = Path("/tmp/healthy")

#: How often the socket is checked and the heartbeat rewritten. Must stay well
#: under the probe's max age (``slackd.heartbeatMaxAgeSeconds``, 180s by
#: default) so that one slow loop is not mistaken for a dead process.
HEARTBEAT_INTERVAL_SECONDS = 30

HTTP_PORT = 8080
HTTP_PATH = "/slack/interactions"

#: Slack's interaction payloads are a few KB; a modal with a full month is well under this.
HTTP_MAX_BODY_BYTES = 1_000_000

_CHOICE_TO_CLAIM = {
    "office": ClaimType.COMMUTE,
    "home": ClaimType.HOME,
    "absent": None,
}


def _touch_heartbeat() -> None:
    """Liveness without an HTTP server.

    The probe checks this file's age, so a handler that is running but has
    silently lost its socket still fails the probe and gets restarted.
    """
    try:
        HEARTBEAT.write_text(str(time.time()))
    except OSError:  # pragma: no cover - a read-only /tmp is a deploy bug
        logger.warning("slackd: could not write the heartbeat file")


def build_app(cfg: Config) -> App:
    cfg.require_slack()
    app = App(
        token=cfg.slack_bot_token,
        signing_secret=cfg.slack_signing_secret or None,
        raise_error_for_unhandled_request=False,
    )

    def authorised(user_id: str) -> bool:
        # Case-sensitive on purpose: Slack ids are, and lowercasing them would
        # silently widen the allowlist.
        return user_id in cfg.approver_ids

    def once(body: dict, kind: str, actor: str) -> bool:
        """False if Slack redelivered this interaction.

        Socket Mode replays on reconnect. Without this, a reconnect during an
        approval could approve the same period twice.
        """
        key = f"{kind}:{body.get('trigger_id') or body.get('container', {}).get('message_ts')}"
        with store.connect(cfg.database_url) as conn:
            return store.claim_slack_interaction(conn, key, kind, actor)

    # Bolt fills every parameter by name and passes None for one it does not
    # know, defaults notwithstanding, so handlers log through the module logger.
    @app.action(APPROVE)
    def handle_approve(ack, body, client):
        ack()
        _touch_heartbeat()
        user = body["user"]["id"]
        raw = body["actions"][0]["value"]
        channel = body["channel"]["id"]
        ts = body["message"]["ts"]

        if not authorised(user):
            client.chat_postEphemeral(
                channel=channel, user=user, text="You are not on the approver list."
            )
            logger.warning("slackd: unauthorised approval attempt by %s", user)
            return
        if not once(body, "approve", user):
            logger.info("slackd: duplicate approval delivery ignored")
            return

        try:
            year, period, claim_type, digest = parse_decision_value(raw)
        except ValueError:
            logger.error("slackd: malformed decision value %r", raw)
            client.chat_postEphemeral(
                channel=channel, user=user, text="Invalid button value; nothing done."
            )
            return

        with store.connect(cfg.database_url) as conn:
            ok, message = store.approve_submission(conn, year, period, claim_type, digest, user)

        if ok:
            # Buttons are removed on any terminal decision so a stale card can
            # never be clicked a second time. The rest of the card stays.
            outcome = f":white_check_mark: Approved by <@{user}> — {message}"
            client.chat_update(
                channel=channel,
                ts=ts,
                text=outcome,
                blocks=decided_card(body["message"].get("blocks") or [], outcome),
            )
            client.chat_postMessage(
                channel=channel, thread_ts=ts, text="Goes to AFAS with the next submit run."
            )
        else:
            client.chat_postEphemeral(
                channel=channel, user=user, text=f":warning: Not approved: {message}"
            )

    @app.action(REJECT)
    def handle_reject(ack, body, client):
        ack()
        _touch_heartbeat()
        user, raw = body["user"]["id"], body["actions"][0]["value"]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=body["channel"]["id"],
                user=user,
                text="You are not on the approver list.",
            )
            return
        if not once(body, "reject", user):
            return
        year, period, claim_type, _ = parse_decision_value(raw)
        with store.connect(cfg.database_url) as conn:
            ok = store.reject_submission(conn, year, period, claim_type)
        if not ok:
            client.chat_postEphemeral(
                channel=body["channel"]["id"],
                user=user,
                text=":warning: Not rejected: this claim is no longer waiting for a decision.",
            )
            return
        outcome = f":x: Rejected by <@{user}>. Nothing will be submitted."
        client.chat_update(
            channel=body["channel"]["id"],
            ts=body["message"]["ts"],
            text=outcome,
            blocks=decided_card(body["message"].get("blocks") or [], outcome),
        )

    @app.action(CORRECT)
    def handle_correct(ack, body, client):
        """Open the day-correction modal.

        views.open needs a trigger_id, which only arrives inside an interaction
        payload -- which is why owning the interaction stream and being able to
        offer corrections are the same requirement.
        """
        ack()
        _touch_heartbeat()
        user = body["user"]["id"]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=body["channel"]["id"],
                user=user,
                text="You are not on the approver list.",
            )
            return
        raw = body["actions"][0]["value"]
        with store.connect(cfg.database_url) as conn:
            if raw.startswith(f"week{SEP}"):
                start = date.fromisoformat(raw.split(SEP, 1)[1])
                rows = store.days_between(conn, start, start + timedelta(days=6))
                meta = raw
            else:
                year, period, _claim, _digest = parse_decision_value(raw)
                rows = store.days_in_period(conn, year, period)
                meta = f"period{SEP}{year}{SEP}{period}"
        client.views_open(
            trigger_id=body["trigger_id"], view=corrections_modal(rows, private_metadata=meta)
        )

    @app.action(AHEAD)
    def handle_ahead(ack, body, client):
        """Ask for the rest of a month to be claimed now. The ahead job does the work."""
        ack()
        _touch_heartbeat()
        user, channel = body["user"]["id"], body["channel"]["id"]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=channel, user=user, text="You are not on the approver list."
            )
            return
        if not once(body, "ahead", user):
            return
        try:
            year, period = parse_ahead_value(body["actions"][0]["value"])
        except ValueError:
            logger.error("slackd: malformed month value %r", body["actions"][0]["value"])
            return
        month = f"{period:02d}/{year}"
        if store.period_end(year, period) < date.today():
            text = f"{month} is over, so it is claimed the usual way. Nothing was asked for."
        else:
            with store.connect(cfg.database_url) as conn:
                store.request_ahead(conn, year, period, user)
            text = (
                f":crystal_ball: <@{user}> asked to claim the rest of {month} ahead. It is "
                "planned from the weekly pattern within about ten minutes, and the card "
                "to approve follows."
            )
        client.chat_postMessage(channel=channel, thread_ts=body["message"]["ts"], text=text)

    @app.action(LEAVE_APPROVE)
    @app.action(LEAVE_REJECT)
    def handle_leave(ack, body, client):
        """Decide one leave request. The leave job files an approved one on its next run."""
        ack()
        _touch_heartbeat()
        user, channel = body["user"]["id"], body["channel"]["id"]
        action = body["actions"][0]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=channel, user=user, text="You are not on the approver list."
            )
            return
        if not once(body, action["action_id"], user):
            return
        if not action["value"].isdigit():
            logger.error("slackd: malformed leave value %r", action["value"])
            client.chat_postEphemeral(
                channel=channel, user=user, text="Invalid button value; nothing done."
            )
            return
        approve = action["action_id"] == LEAVE_APPROVE
        with store.connect(cfg.database_url) as conn:
            ok = store.decide_leave(conn, int(action["value"]), user, approve)
        if not ok:
            client.chat_postEphemeral(
                channel=channel,
                user=user,
                text=":warning: Nothing done: this request is no longer waiting for a decision.",
            )
            return
        outcome = (
            f":white_check_mark: Approved by <@{user}>. Filed in AFAS with the next leave run."
            if approve
            else f":x: Rejected by <@{user}>. Nothing will be filed."
        )
        client.chat_update(
            channel=channel,
            ts=body["message"]["ts"],
            text=outcome,
            blocks=decided_card(body["message"].get("blocks") or [], outcome),
        )

    @app.view(MODAL_CALLBACK)
    def handle_corrections(ack, body, view, client):
        user = body["user"]["id"]
        if not authorised(user):
            ack(
                response_action="errors",
                errors={list(view["state"]["values"])[0]: "You may not correct days."},
            )
            return
        if not once(body, "correct", user):
            # Re-applying the same overrides would land the same values, but the
            # channel would get a second "N day(s) updated" and the ledger a
            # second overridden_at. Same guard as the approval path.
            ack()
            logger.info("slackd: duplicate corrections delivery ignored")
            return

        # Ack before the writes, not after. Slack drops a view_submission that
        # is not acked within three seconds and redelivers it, and a slow
        # database is exactly when that happens.
        ack()
        _touch_heartbeat()

        applied, refused = [], []
        with store.connect(cfg.database_url) as conn:
            for block_id, payload in view["state"]["values"].items():
                selected = (payload.get("choice") or {}).get("selected_option")
                if not selected:
                    continue  # untouched day: leave it exactly as it was
                day = date.fromisoformat(block_id.split(SEP, 1)[1])
                claim = _CHOICE_TO_CLAIM[selected["value"]]
                (applied if store.apply_override(conn, day, claim, user) else refused).append(day)

        summary = f"{len(applied)} day(s) updated by <@{user}>."
        if refused:
            summary += " Not changed (already submitted): " + ", ".join(
                d.strftime("%d-%m") for d in refused
            )
        client.chat_postMessage(channel=cfg.slack_channel, text=summary)

    @app.action(ADD_TRIP)
    def handle_add_trip(ack, body, client):
        """Open the trip modal. Recording a trip claims nothing: its month's card does."""
        ack()
        _touch_heartbeat()
        user = body["user"]["id"]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=body["channel"]["id"], user=user, text="You are not on the approver list."
            )
            return
        client.views_open(trigger_id=body["trigger_id"], view=trip_modal(cfg.trip_transport))

    @app.view(TRIP_CALLBACK)
    def handle_trip(ack, body, view, client):
        user = body["user"]["id"]
        if not authorised(user):
            ack(response_action="errors", errors={"purpose": "You may not record trips."})
            return
        typed = read_trip_modal(view["state"]["values"])
        trip, problems = parse_trip(
            typed["day"],
            typed["km"],
            transport=typed["transport"],
            origin=typed["origin"],
            destination=typed["destination"],
            purpose=typed["purpose"],
        )
        if problems:
            ack(response_action="errors", errors=problems)
            return
        if not once(body, "trip", user):
            ack()
            logger.info("slackd: duplicate trip delivery ignored")
            return
        # Ack before the write: Slack redelivers a submission not acked within 3s.
        ack()
        _touch_heartbeat()
        with store.connect(cfg.database_url) as conn:
            trip_id = store.add_trip(conn, actor=user, **trip)
        km = f"{trip['km']:.2f}".replace(".", ",")
        client.chat_postMessage(
            channel=cfg.slack_channel,
            text=f":car: Trip {trip_id} recorded by <@{user}>: {trip['day']:%a %d-%m-%Y}, {km} km, "
            f"{trip['origin']} → {trip['destination']}. It goes on its month's card once the "
            "date has passed and trips are on.",
        )

    @app.action(ADD_RECEIPT)
    def handle_add_receipt(ack, body, client):
        """Open the receipt modal. Recording a receipt claims nothing: its card does."""
        ack()
        _touch_heartbeat()
        user = body["user"]["id"]
        if not authorised(user):
            client.chat_postEphemeral(
                channel=body["channel"]["id"], user=user, text="You are not on the approver list."
            )
            return
        client.views_open(trigger_id=body["trigger_id"], view=receipt_modal())

    @app.view(RECEIPT_CALLBACK)
    def handle_receipt(ack, body, view, client):
        user = body["user"]["id"]
        if not authorised(user):
            ack(response_action="errors", errors={"note": "You may not record receipts."})
            return
        typed = read_receipt_modal(view["state"]["values"])
        receipt, problems = parse_receipt(typed["day"], typed["amount"], typed["note"])
        if not typed["file"]:
            problems["file"] = "attach the receipt photo"
        if problems:
            ack(response_action="errors", errors=problems)
            return
        # Ack before any database work: Bolt gives up after 3s and Slack shows an error.
        ack()
        try:
            first = once(body, "receipt", user)
        except Exception as exc:  # noqa: BLE001 - the modal is closed, so say so here
            logger.exception("slackd: receipt dedupe write failed")
            client.chat_postMessage(
                channel=cfg.slack_channel,
                text=f":warning: Receipt not recorded, please add it again: {type(exc).__name__}",
            )
            return
        if not first:
            logger.info("slackd: duplicate receipt delivery ignored")
            return
        _touch_heartbeat()
        file = typed["file"]
        try:
            data = fetch_slack_file(cfg.slack_bot_token, file)
        except Exception as exc:  # noqa: BLE001
            logger.exception("slackd: receipt photo download failed")
            client.chat_postMessage(
                channel=cfg.slack_channel,
                text=f":warning: Receipt not recorded, the photo could not be read: {exc}",
            )
            return
        name = file.get("name") or f"receipt.{file.get('filetype') or 'jpg'}"
        try:
            with store.connect(cfg.database_url) as conn:
                receipt_id = store.add_receipt(
                    conn, actor=user, file_name=name, file_data=data, **receipt
                )
        except Exception as exc:  # noqa: BLE001 - the modal is closed, so say so here
            logger.exception("slackd: receipt not recorded")
            client.chat_postMessage(
                channel=cfg.slack_channel,
                text=f":warning: Receipt not recorded, please add it again: {type(exc).__name__}",
            )
            return
        amount = f"{receipt['amount']:.2f}".replace(".", ",")
        client.chat_postMessage(
            channel=cfg.slack_channel,
            text=f":parking: Receipt {receipt_id} recorded by <@{user}>: "
            f"{receipt['day']:%a %d-%m-%Y}, € {amount}, {receipt['note']}. The next build "
            "fills it in AFAS and posts it for approval.",
        )

    return app


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_slack_file(token: str, file: dict) -> bytes:
    """A file someone attached in a modal. Needs the bot's files:read scope."""
    url = file.get("url_private_download") or file.get("url_private") or ""
    if not url.startswith("https://files.slack.com/"):
        raise ValueError("the file is not on files.slack.com")
    req = Request(url, headers={"Authorization": f"Bearer {token}"})
    # No redirects: urllib would send the bot token on to wherever one points.
    with build_opener(_NoRedirect).open(req, timeout=30) as resp:
        data = resp.read(RECEIPT_MAX_BYTES + 1)
    if len(data) > RECEIPT_MAX_BYTES:
        raise ValueError("the file is larger than 10 MB")
    if data[:15].lower().startswith(b"<!doctype html") or data[:5].lower() == b"<html":
        # Slack answers a missing scope with its sign-in page, not an error status.
        raise ValueError("Slack sent a web page instead of the file: is files:read granted?")
    return data


def http_server(app: App, port: int = HTTP_PORT) -> ThreadingHTTPServer:
    """Serve the interactions another service passes on. Bolt checks each signature."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_POST(self) -> None:
            if self.path != HTTP_PATH:
                self.send_error(404)
                return
            declared = self.headers.get("Content-Length")
            if declared is None:
                self.send_error(411)
                return
            if not (declared.isascii() and declared.isdigit()):
                self.send_error(400)
                return
            length = int(declared)
            if length > HTTP_MAX_BODY_BYTES:
                self.send_error(413)
                return
            resp = app.dispatch(
                BoltRequest(
                    body=self.rfile.read(length).decode("utf-8", "replace"),
                    headers=dict(self.headers.items()),
                )
            )
            data = (resp.body or "").encode()
            self.send_response(resp.status)
            for name, values in resp.headers.items():
                if name.lower() != "content-length":
                    for value in values:
                        self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args) -> None:
            logger.debug("slackd: http " + format, *args)

    return ThreadingHTTPServer(("", port), Handler)


def _serve_http(app: App) -> None:
    server = http_server(app)
    thread = threading.Thread(target=server.serve_forever, name="slackd-http", daemon=True)
    thread.start()
    logger.info("slackd: serving %s on port %d", HTTP_PATH, HTTP_PORT)
    _touch_heartbeat()
    while True:
        time.sleep(HEARTBEAT_INTERVAL_SECONDS)
        if thread.is_alive():
            _touch_heartbeat()
        else:
            logger.warning("slackd: http server is down, withholding the heartbeat")


def run(cfg: Config) -> None:
    """Listen for clicks, over the socket or over HTTP. Kubernetes restarts us if the heartbeat goes stale.

    ``connect()`` rather than ``start()``: start() blocks forever, so the only
    heartbeats would be the ones the interaction handlers write, and on a quiet
    week there are none. The probe would then kill a healthy process every few
    minutes -- which is exactly what it did.

    Refreshing on a timer instead does not weaken the check, because the
    refresh is conditional on the socket still being up. A handler that is
    running while Slack has stopped talking to it stops writing the file and
    gets restarted, which is the case the probe exists for.
    """
    # Handlers write tables a new release adds before any job has created them.
    with store.connect(cfg.database_url) as conn:
        store.ensure_schema(conn)
    app = build_app(cfg)
    if cfg.slack_http:
        logger.info(
            "slackd: starting (dry_run=%s, approvers=%d)", cfg.dry_run, len(cfg.approver_ids)
        )
        _serve_http(app)
        return
    handler = SocketModeHandler(app, cfg.slack_app_token)
    logger.info("slackd: connecting (dry_run=%s, approvers=%d)", cfg.dry_run, len(cfg.approver_ids))
    handler.connect()
    _touch_heartbeat()

    while True:
        time.sleep(HEARTBEAT_INTERVAL_SECONDS)
        if handler.client.is_connected():
            _touch_heartbeat()
        else:
            # Deliberately no reconnect here: the SDK already retries in the
            # background. Withholding the heartbeat is how a socket that never
            # comes back becomes a restart rather than a silent outage.
            logger.warning("slackd: socket is down, withholding the heartbeat")
