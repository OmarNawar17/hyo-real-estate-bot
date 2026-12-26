"""Everything Meta-specific: signature check, parsing incoming events, sending replies."""
import hashlib
import hmac
import logging

import httpx

from . import config

log = logging.getLogger("bot")


def valid_signature(body: bytes, header: str) -> bool:
    for name in ("APP_SECRET", "INSTAGRAM_APP_SECRET"):
        secret = config.get(name)
        if secret:
            good = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            if hmac.compare_digest(good.encode(), header.encode()):
                return True
    return False  # no secret configured means nothing is accepted


def parse(payload: dict) -> list[dict]:
    """Turn a webhook payload into [{channel, user_id, message_id, text, name}]."""
    obj, found = payload.get("object"), []
    for entry in payload.get("entry", []):
        if obj == "whatsapp_business_account":
            for change in entry.get("changes", []):
                if change.get("field") != "messages":
                    continue
                value = change.get("value", {})
                names = {c.get("wa_id"): c.get("profile", {}).get("name", "")
                         for c in value.get("contacts", [])}
                for m in value.get("messages", []):
                    found.append({"channel": "whatsapp", "user_id": m["from"], "message_id": m["id"],
                                  "text": m.get("text", {}).get("body", ""),
                                  "name": names.get(m["from"], "")})
        elif obj in ("page", "instagram"):
            for ev in entry.get("messaging", []):
                m = ev.get("message")
                if not m or m.get("is_echo"):  # echoes are our own replies: avoid loops
                    continue
                found.append({"channel": "messenger" if obj == "page" else "instagram",
                              "user_id": ev["sender"]["id"], "message_id": m["mid"],
                              "text": m.get("text", ""), "name": ""})
    return found


def build_request(channel: str, user_id: str, text: str) -> tuple[str, str, dict]:
    v = config.get("GRAPH_VERSION", "v26.0")
    if channel == "whatsapp":
        return (f"https://graph.facebook.com/{v}/{config.get('WA_PHONE_NUMBER_ID')}/messages",
                config.get("WA_TOKEN"),
                {"messaging_product": "whatsapp", "to": user_id, "type": "text",
                 "text": {"body": text[:4096]}})
    body = {"recipient": {"id": user_id}, "message": {"text": text[:1000]}}
    if channel == "messenger":
        body["messaging_type"] = "RESPONSE"
        return f"https://graph.facebook.com/{v}/me/messages", config.get("FB_PAGE_TOKEN"), body
    return f"https://graph.instagram.com/{v}/me/messages", config.get("IG_TOKEN"), body


def send(channel: str, user_id: str, text: str) -> None:
    if channel == "sim":
        return
    if config.get("DRY_RUN", "1") != "0":
        log.info("DRY RUN -> %s %s: %s", channel, user_id, text)
        return
    url, token, body = build_request(channel, user_id, text)
    r = httpx.post(url, json=body, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.is_error:
        raise RuntimeError(f"Meta send failed {r.status_code}: {r.text}")
