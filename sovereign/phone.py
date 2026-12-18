"""Outbound TLS adapters for live approval codes and opt-in steering."""

import base64
import imaplib
import json
import os
import re
import smtplib
import ssl
import threading
import time
from contextlib import closing
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from . import approvals
from .preferences import get, put
from .providers import NoRedirect
from .registry import store_key
from .store import connect, write
from .tools import ToolError

FIELDS = {
    "email": ("smtp", "smtp_port", "imap", "imap_port", "account", "recipient"),
    "sms": ("sid", "number", "recipient"),
}
TIMEOUT = 8


def config(db, channel):
    return get(db, channel, {})


def pin(channel, data):
    return (
        channel
        + "-"
        + json.dumps([data[key] for key in FIELDS[channel]], separators=(",", ":"))
    )


def credential(channel, data):
    key = data.get("key", "")
    if key.startswith("SO_PRIVATE_") and os.getenv(key + "_BASE_URL") == pin(
        channel, data
    ):
        return os.getenv(key)
    return None


def snapshot(db):
    result = {}
    for channel, keys in FIELDS.items():
        data = config(db, channel)
        result[channel] = {key: data.get(key, "") for key in keys}
        result[channel].update(
            ready=bool(credential(channel, data)),
            tested=data.get("tested"),
            error=data.get("error"),
        )
    return result


def configure(db, fields):
    channel = fields["channel"]
    keys = FIELDS[channel]
    with write(db):
        if fields.get("disconnect") == "yes":
            put(db, channel, {})
            return
        data = {key: fields[key].strip() for key in keys}
        if channel == "sms":
            if not re.fullmatch("AC[0-9a-fA-F]{32}", data["sid"]) or not all(
                re.fullmatch(r"\+[1-9]\d{6,14}", data[k], re.ASCII)
                for k in ("number", "recipient")
            ):
                raise ToolError(
                    "Enter a Twilio account SID and both numbers in E.164 format."
                )
        else:
            for k in ("smtp", "imap"):
                if (
                    not re.fullmatch("[a-zA-Z0-9.-]{1,253}", data[k])
                    or not 1 <= int(data[k + "_port"]) <= 65535
                ):
                    raise ToolError("Check the SMTP and IMAP host names and ports.")
            for k in ("account", "recipient"):
                if not re.fullmatch(r"[a-zA-Z0-9_.+%-]+@[a-zA-Z0-9.-]+", data[k]):
                    raise ToolError("Check both email addresses.")
        previous = config(db, channel)
        if fields.get("secret"):
            dest = {"base_url": pin(channel, data)}
            store_key(dest, fields["secret"])
            data["key"] = dest["api_key_env"]
        else:
            data["key"] = previous.get("key")
            if not data["key"] or not credential(channel, data):
                raise ToolError(
                    "Re-enter your password or token when changing the destination."
                )
        data["connected"] = time.time()
        put(db, channel, data)


def twilio(data, secret, body=None):
    url = f"https://api.twilio.com/2010-04-01/Accounts/{data['sid']}/Messages.json"
    auth = base64.b64encode((data["sid"] + ":" + secret).encode()).decode()
    payload = None
    if body is not None:
        payload = urlencode(
            {"From": data["number"], "To": data["recipient"], "Body": body}
        ).encode()
    else:
        url += "?" + urlencode(
            {"From": data["recipient"], "To": data["number"], "PageSize": 20}
        )
    req = Request(url, payload, {"Authorization": "Basic " + auth})
    with build_opener(NoRedirect).open(req, timeout=TIMEOUT) as response:
        return json.loads(response.read(262144))


def send(channel, data, secret, body):
    if channel == "sms":
        info = twilio(data, secret, body)
        if not info.get("sid") or info.get("error_code"):
            raise ValueError("SMS rejected")
        return
    msg = EmailMessage()
    msg["From"] = data["account"]
    msg["To"] = data["recipient"]
    msg["Subject"] = (
        "Sovereign Operator · Approval"
        if "action_id" in body
        else "Sovereign Operator · Update"
    )
    msg.set_content(body)
    ctx = ssl.create_default_context()
    port = int(data["smtp_port"])
    args = dict(host=data["smtp"], port=port, timeout=TIMEOUT)
    with (
        smtplib.SMTP_SSL(**args, context=ctx) if port == 465 else smtplib.SMTP(**args)
    ) as smtp:
        if port != 465:
            smtp.starttls(context=ctx)
        smtp.login(data["account"], secret)
        smtp.send_message(msg)


def mail_text(raw, sender):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if len(message.get_all("From", [])) != 1 or message["From"].defects:
        return ""
    addresses = message["From"].addresses
    if len(addresses) != 1 or addresses[0].addr_spec.casefold() != sender.casefold():
        return ""
    body = message.get_body(preferencelist=("plain",))
    return body.get_content() if body else ""


def inbox(channel, data, secret, *, envelopes=False):
    if channel == "sms":
        return [
            (m.get("sid"), parsedate_to_datetime(m["date_sent"]).timestamp(), m["body"])
            if envelopes
            else m["body"]
            for m in twilio(data, secret)["messages"]
            if m.get("direction") == "inbound"
            and m.get("from") == data["recipient"]
            and m.get("to") == data["number"]
        ]
    result = []
    with imaplib.IMAP4_SSL(
        data["imap"],
        int(data["imap_port"]),
        ssl_context=ssl.create_default_context(),
        timeout=TIMEOUT,
    ) as mail:
        mail.login(data["account"], secret)
        mail.select("INBOX", readonly=True)
        status, ids = mail.uid("search", "FROM", '"' + data["recipient"] + '"')
        if status != "OK":
            raise ValueError("Inbox search failed")
        recent = ids[0].split()[-10:]
        if recent:
            status, items = mail.uid(
                "fetch",
                b",".join(recent).decode("ascii"),
                "(UID INTERNALDATE BODY.PEEK[]<0.65536>)",
            )
            if status == "OK":
                for item in reversed(items):
                    if isinstance(item, tuple):
                        text = mail_text(item[1], data["recipient"])
                        if envelopes:
                            date = imaplib.Internaldate2tuple(item[0])
                            uid = re.search(rb"UID (\d+)", item[0])
                            if date and uid:
                                result.append(
                                    (uid[1].decode(), time.mktime(date), text)
                                )
                        else:
                            result.append(text)
    return result


def record(db, channel, data, error=None, tested=False):
    with write(db):
        current = config(db, channel)
        if current.get("key") == data["key"]:
            current["error"] = error
            if tested:
                current["tested"] = time.time()
            put(db, channel, current)


def test_alert(db, channel):
    data = config(db, channel)
    secret = credential(channel, data)
    if not secret:
        raise ValueError("Not configured")
    try:
        send(
            channel, data, secret, "Sovereign Operator test alert. No action required."
        )
        inbox(channel, data, secret)
    except Exception:
        record(db, channel, data, "Test failed. Check credentials and connectivity.")
        return dict(ok=False)
    record(db, channel, data, tested=True)
    return dict(ok=True)


def notify(cfg, db, action_id, body, stop):
    """Delivery and polling never block local decisions or the stop button."""

    def listen(channel, data, secret):
        with closing(connect(cfg, False)) as conn:

            def active():
                return (
                    not stop.is_set()
                    and config(conn, channel).get("key") == data["key"]
                    and conn.execute(
                        "SELECT 1 FROM requests WHERE action_id=? AND state='pending' AND expires>?",
                        (action_id, time.time()),
                    ).fetchone()
                )

            if not active():
                return
            try:
                send(channel, data, secret, body)
            except Exception:
                record(
                    conn,
                    channel,
                    data,
                    "Alert failed. Check credentials and connectivity.",
                )
                return
            while active():
                try:
                    for text in inbox(channel, data, secret):
                        if active() and approvals.reply(conn, action_id, channel, text):
                            return
                    record(conn, channel, data)
                except Exception:
                    record(conn, channel, data, "Reply polling failed. Retrying…")
                for _ in range(40):
                    if stop.wait(0.25) or not active():
                        return

    for channel in FIELDS:
        data = config(db, channel)
        secret = credential(channel, data)
        if secret:
            threading.Thread(
                target=listen, args=(channel, data, secret), daemon=True
            ).start()
