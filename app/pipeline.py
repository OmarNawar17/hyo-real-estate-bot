"""One incoming message -> saved -> AI -> CRM updated -> reply sent."""
import logging
import threading
from collections import defaultdict

from . import brain, channels, db

log = logging.getLogger("bot")
locks: dict = defaultdict(threading.Lock)  # one at a time per customer (single process)
TEXT_ONLY = "معلش، حالياً أقدر أقرا الرسائل المكتوبة بس. ممكن تكتبلي سؤالك؟"
FALLBACK = "شكراً لرسالتك، حد من فريق المبيعات هيرد على حضرتك في أقرب وقت."


def score(c: dict) -> int:
    """Plain rules, so sales can see and change why a lead ranks high."""
    return (30 * bool(c["budget_egp"]) + 25 * bool(c["interest"])
            + 25 * bool(c["timeline"]) + 20 * bool(c["phone"]))


def handle(msg: dict) -> str | None:
    if not db.first_time(msg["message_id"]):
        return None
    with locks[(msg["channel"], msg["user_id"])]:
        c = db.customer(msg["channel"], msg["user_id"])
        if msg["channel"] == "whatsapp":
            c["phone"] = c["phone"] or msg["user_id"]
        c["name"] = c["name"] or msg.get("name", "")
        db.update(c["id"], name=c["name"], phone=c["phone"])
        db.add_message(c["id"], "in", msg["text"] or "[non-text message]")
        if c["bot_paused"]:
            return None
        if not msg["text"]:
            return reply(c, TEXT_ONLY)
        try:
            known = {k: c[k] for k in ("name", "phone", "budget_egp", "interest", "timeline") if c[k]}
            out = brain.think(c["channel"], known, db.history(c["id"]))
        except Exception:
            log.exception("AI failed")
            db.update(c["id"], needs_human=1)
            return reply(c, FALLBACK)
        for key in ("name", "phone", "budget_egp", "interest", "timeline"):
            if out.get(key):
                c[key] = out[key]
        c["score"] = score(c)
        if c["stage"] == "new" and c["score"] >= 70:
            c["stage"] = "qualified"
        c["needs_human"] = int(bool(c["needs_human"] or out.get("wants_human")))
        db.update(c["id"], **{k: c[k] for k in ("name", "phone", "budget_egp", "interest",
                                                "timeline", "score", "stage", "needs_human")})
        return reply(c, out["reply"])


def reply(c: dict, text: str) -> str:
    try:
        channels.send(c["channel"], c["user_id"], text)
    except Exception as e:
        log.exception("send failed")
        db.update(c["id"], needs_human=1)
        db.add_message(c["id"], "failed", text)
        db.record_error(c["channel"], str(e))
        return text
    db.add_message(c["id"], "out", text)
    return text
