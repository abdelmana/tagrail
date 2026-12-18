"""Outbound notifications (Slack, Microsoft Teams, generic webhook)."""
from __future__ import annotations

import html
import logging
import re

from sqlalchemy.orm import Session

from ..config import get_settings
from ..core.security import decrypt_secret
from ..models.settings import NotificationChannel
from .net_guard import safe_request

log = logging.getLogger(__name__)

EVENTS = ("regression", "agent_run", "apply_failed", "scan_completed", "connector_sync")


_TEAMS_MARKUP = re.compile(r"([\\`*_\[\]()#!|~])")


def _slack(text: str) -> str:
    """Slack control characters: no injected link (<url|label>) nor mass mention (<!channel>)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _teams(text: str) -> str:
    """Teams cards render markdown and HTML: neither can add a link or formatting."""
    return _TEAMS_MARKUP.sub(r"\\\1", html.escape(text, quote=False))


def _payload(kind: str, event: str, title: str, text: str, data: dict | None) -> dict:
    """Titles and texts embed user- or source-controlled strings (connector name, remote error): escaped per channel."""
    link = get_settings().frontend_url
    if kind == "slack":
        title, text = _slack(title), _slack(text)
        return {"text": f"*{title}*\n{text}\n<{link}|Tagrail>"}
    if kind == "teams":
        title, text = _teams(title), _teams(text)
        return {"@type": "MessageCard", "@context": "http://schema.org/extensions", "summary": title,
                "title": title, "text": text, "potentialAction": [
                    {"@type": "OpenUri", "name": "Tagrail", "targets": [{"os": "default", "uri": link}]}]}
    return {"event": event, "title": title, "text": text, "data": data or {}, "link": link}


def send_to_channel(channel: NotificationChannel, event: str, title: str, text: str, data: dict | None = None) -> None:
    url = decrypt_secret(channel.url_enc)
    status, _ = safe_request("POST", url, json_body=_payload(channel.kind, event, title, text, data), timeout=10)
    if status >= 400:
        raise RuntimeError(f"Webhook returned HTTP {status}")


def notify(db: Session, event: str, title: str, text: str, data: dict | None = None) -> None:
    for ch in db.query(NotificationChannel).filter(NotificationChannel.enabled.is_(True)).all():
        if event not in ch.events:
            continue
        try:
            send_to_channel(ch, event, title, text, data)
        except Exception as e:  # noqa: BLE001
            log.warning("Notification channel %s failed: %s", ch.name, e)
