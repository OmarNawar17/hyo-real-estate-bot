import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient

from app import brain, channels, db
from app.main import app


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for k, v in {"DB_PATH": str(tmp_path / "t.db"), "APP_SECRET": "s3cret", "VERIFY_TOKEN": "vt",
                 "DASHBOARD_PASSWORD": "pw", "DRY_RUN": "1", "GROQ_API_KEY": "",
                 "INSTAGRAM_APP_SECRET": ""}.items():
        monkeypatch.setenv(k, v)


client = TestClient(app)


def post(payload, secret="s3cret"):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhook", content=body, headers={"X-Hub-Signature-256": sig})


def whatsapp(text, mid="wamid.1"):
    return {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "contacts": [{"wa_id": "201000000000", "profile": {"name": "Test"}}],
        "messages": [{"from": "201000000000", "id": mid, "type": "text", "text": {"body": text}}]}}]}]}


def meta(obj, text, mid, **extra):
    return {"object": obj, "entry": [{"messaging": [
        {"sender": {"id": "u1"}, "message": {"mid": mid, "text": text, **extra}}]}]}


def test_verification():
    ok = client.get("/webhook?hub.mode=subscribe&hub.verify_token=vt&hub.challenge=42")
    assert ok.text == "42"
    assert client.get("/webhook?hub.mode=subscribe&hub.verify_token=no").status_code == 403


def test_bad_signature_rejected():
    assert post(whatsapp("hi"), secret="wrong").status_code == 403
    assert db.customers() == []


def test_whatsapp_lead_qualified_and_deduplicated():
    msg = whatsapp("مهتم بديمو جاردنز، ميزانيتي ٣.٥ مليون وعايز اشتري خلال شهر")
    assert post(msg).status_code == 200
    assert post(msg).status_code == 200
    (c,) = db.customers()
    assert (c["budget_egp"], c["interest"], c["score"], c["stage"]) == (3_500_000, "Demo Gardens", 100, "qualified")
    assert [m["direction"] for m in db.history(c["id"])] == ["in", "out"]


def test_messenger_instagram_and_echo():
    post(meta("page", "hi", "m1"))
    post(meta("instagram", "hi", "m2"))
    post(meta("page", "our own reply", "m3", is_echo=True))
    assert sorted(c["channel"] for c in db.customers()) == ["instagram", "messenger"]


def test_paused_bot_stays_quiet():
    post(whatsapp("hi"))
    cid = db.customers()[0]["id"]
    db.update(cid, bot_paused=1)
    post(whatsapp("still there?", "wamid.2"))
    assert [m["direction"] for m in db.history(cid)] == ["in", "out", "in"]


def test_ai_failure_hands_over(monkeypatch):
    monkeypatch.setattr(brain, "think", lambda *a: 1 / 0)
    post(whatsapp("hi"))
    assert db.customers()[0]["needs_human"] == 1


def test_dashboard_needs_password_and_escapes():
    post(whatsapp("<script>x</script>"))
    cid = db.customers()[0]["id"]
    assert client.get("/admin").status_code == 401
    html = client.get(f"/admin/c/{cid}", auth=("admin", "pw")).text
    assert "<script>x" not in html and "&lt;script&gt;x" in html
    bad = client.post(f"/admin/c/{cid}", auth=("admin", "pw"), data={"stage": "won"},
                      headers={"origin": "https://evil.example"})
    assert bad.status_code == 403


def test_send_request_shapes():
    for channel, host in [("whatsapp", "graph.facebook.com"), ("messenger", "graph.facebook.com"),
                          ("instagram", "graph.instagram.com")]:
        assert host in channels.build_request(channel, "1", "x")[0]


def test_groq_request_and_parsing(monkeypatch):
    seen = {}
    answer = {**brain.mock("hi"), "reply": "أهلاً"}

    class Response:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"finish_reason": "stop",
                                             "message": {"content": json.dumps(answer)}}]}

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(brain.httpx, "post", lambda url, **kw: seen.update(kw) or Response())
    out = brain.think("whatsapp", {}, [{"direction": "out", "text": "old"}, {"direction": "in", "text": "hi"}])
    assert out["reply"] == "أهلاً"
    messages = seen["json"]["messages"]
    assert messages[0]["role"] == "system"
    assert messages[-2:] == [{"role": "assistant", "content": "old"}, {"role": "user", "content": "hi"}]


def test_heuristic_fields_patch_model_omissions(monkeypatch):
    """The model sometimes drops fields it could trivially detect; the regex safety net fills them in."""
    incomplete = {"reply": "تمام", "name": "", "phone": "", "budget_egp": 0,
                  "interest": "", "timeline": "", "wants_human": False}

    class Response:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"finish_reason": "stop",
                                             "message": {"content": json.dumps(incomplete)}}]}

    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setattr(brain.httpx, "post", lambda url, **kw: Response())
    out = brain.think("whatsapp", {}, [{"direction": "in",
                      "text": "عايز اشتري شقة في ديمو جاردنز، الميزانية عندي 3.5 مليون وعايز حد من المبيعات يكلمني"}])
    assert out["budget_egp"] == 3_500_000
    assert out["interest"] == "Demo Gardens"
    assert out["wants_human"] is True


def test_setup_page_requires_auth():
    assert client.get("/admin/setup").status_code == 401


def test_setup_page_shows_status_without_secrets(monkeypatch):
    monkeypatch.setenv("WA_PHONE_NUMBER_ID", "123456")
    monkeypatch.setenv("WA_TOKEN", "super-secret-token")
    html = client.get("/admin/setup", auth=("admin", "pw")).text
    assert "super-secret-token" not in html and "123456" not in html
    assert "WA_PHONE_NUMBER_ID: <span class=ok>set</span>" in html
    assert "WA_TOKEN: <span class=ok>set</span>" in html
    assert "FB_PAGE_ID: <span class=missing>not set</span>" in html


def test_setup_page_webhook_url_and_dry_run(monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://example.ngrok.app")
    html = client.get("/admin/setup", auth=("admin", "pw")).text
    assert "https://example.ngrok.app/webhook" in html
    assert "DRY_RUN" in html and "ON" in html


def test_setup_page_shows_last_send_error(monkeypatch):
    monkeypatch.setattr(channels, "send",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("Meta send failed 401: bad token")))
    post(whatsapp("hi", "wamid.err"))
    html = client.get("/admin/setup", auth=("admin", "pw")).text
    assert "bad token" in html


def test_dashboard_channel_filter_and_labels():
    post(whatsapp("hi", "wamid.d1"))
    post(meta("page", "hi", "m-d1"))
    cid = next(c["id"] for c in db.customers() if c["channel"] == "whatsapp")
    db.update(cid, needs_human=1, bot_paused=1)
    html = client.get("/admin", auth=("admin", "pw")).text
    assert "needs human" in html and "bot paused" in html
    wa_html = client.get("/admin?channel=whatsapp", auth=("admin", "pw")).text
    assert "<td>whatsapp</td>" in wa_html and "<td>messenger</td>" not in wa_html
