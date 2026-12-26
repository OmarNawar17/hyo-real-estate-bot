"""Password-protected dashboard, mini CRM and local chat simulator."""
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from html import escape

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from . import channels, config, db, pipeline

basic = HTTPBasic()


def auth(request: Request, cred: HTTPBasicCredentials = Depends(basic)):
    password = config.get("DASHBOARD_PASSWORD")
    ok = password and cred.username == "admin" and secrets.compare_digest(
        cred.password.encode(), password.encode())
    if not ok:
        raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})
    origin = request.headers.get("origin")  # block cross-site form posts
    if request.method == "POST" and origin and origin.split("//")[-1] != request.headers.get("host"):
        raise HTTPException(403)


router = APIRouter(dependencies=[Depends(auth)])

CSS = """<meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<style>body{font:15px system-ui;margin:24px auto;max-width:980px;padding:0 12px;color:#13203c}
table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:start}
.cards{display:flex;gap:12px;flex-wrap:wrap}.card{border:1px solid #ddd;border-radius:10px;padding:12px 18px}
.card b{display:block;font-size:24px}a{color:#c2410c}.in,.out,.failed{padding:8px 12px;border-radius:10px;
margin:6px 0;max-width:75%;white-space:pre-wrap}.in{background:#eef1f6}.out{background:#13203c;color:#fff;
margin-left:auto}.failed{background:#fde2e2;margin-left:auto}input,select,button{font:inherit;padding:7px}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:13px;margin-inline-end:4px}
.badge-human{background:#fde2e2;color:#991b1b}.badge-paused{background:#e5e7eb;color:#374151}
.ok{color:#15803d}.missing{color:#b91c1c}code{background:#eef1f6;padding:2px 6px;border-radius:6px;
word-break:break-all}</style>"""


def page(title: str, body: str) -> HTMLResponse:
    nav = "<p><a href=/admin>Dashboard</a> · <a href=/admin/setup>Testing</a> · <a href=/admin/sim>Test chat</a></p>"
    return HTMLResponse(f"<!doctype html>{CSS}<title>{title}</title>{nav}<h2>{title}</h2>{body}")


@router.get("/admin")
def dashboard(channel: str = ""):
    rows = db.customers()
    all_channels = sorted({r["channel"] for r in rows})
    if channel:
        rows = [r for r in rows if r["channel"] == channel]
    wa, free = db.whatsapp_sent_this_month(), int(config.get("WA_FREE_PER_MONTH", "1000"))
    cards = [("Customers", len(rows)), ("Qualified (70+)", sum(r["score"] >= 70 for r in rows)),
             ("Need a human", sum(r["needs_human"] for r in rows)),
             ("WhatsApp replies this month", f"{wa} / {free} free")]
    opts = "<option value=''>All channels</option>" + "".join(
        f"<option value={c} {'selected' if c == channel else ''}>{c}</option>" for c in all_channels)
    html = f"<form method=get><select name=channel onchange=this.form.submit()>{opts}</select></form>"
    html += "<div class=cards>" + "".join(f"<div class=card>{k}<b>{v}</b></div>" for k, v in cards)
    html += ("</div><table><tr><th>Customer</th><th>Channel</th><th>Interest</th><th>Budget (EGP)</th>"
             "<th>Score</th><th>Stage</th><th></th></tr>")
    for r in rows:
        flags = (("<span class='badge badge-human'>🙋 needs human</span>" if r["needs_human"] else "")
                 + ("<span class='badge badge-paused'>⏸ bot paused</span>" if r["bot_paused"] else ""))
        html += (f"<tr><td><a href=/admin/c/{r['id']}>{escape(r['name'] or r['user_id'])}</a></td>"
                 f"<td>{r['channel']}</td><td dir=auto>{escape(r['interest'])}</td>"
                 f"<td>{r['budget_egp'] or ''}</td><td>{r['score']}</td><td>{r['stage']}</td>"
                 f"<td>{flags}</td></tr>")
    return page("Dashboard", html + "</table>")


CHANNEL_VARS = {"whatsapp": ("WA_PHONE_NUMBER_ID", "WA_TOKEN"),
                "messenger": ("FB_PAGE_ID", "FB_PAGE_TOKEN"),
                "instagram": ("IG_USER_ID", "IG_TOKEN")}
CHANNEL_NAV = {"whatsapp": "Products → WhatsApp → API Setup",
               "messenger": "Products → Messenger → Settings",
               "instagram": "Products → Messenger → Instagram settings"}


def chat_link(channel: str) -> str | None:
    if channel == "whatsapp":
        n = config.get("WA_TEST_NUMBER")
        return f"https://wa.me/{n}" if n else None
    if channel == "messenger":
        h = config.get("FB_PAGE_USERNAME") or config.get("FB_PAGE_ID")
        return f"https://m.me/{h}" if h else None
    h = config.get("IG_USERNAME")
    return f"https://ig.me/m/{h}" if h else None


def dev_dashboard_url() -> str:
    app_id = config.get("FB_APP_ID")
    return f"https://developers.facebook.com/apps/{app_id}/dashboard/" if app_id else \
        "https://developers.facebook.com/apps/"


@router.get("/admin/setup")
def setup():
    public_url = config.get("PUBLIC_URL").rstrip("/")
    webhook_url = f"{public_url}/webhook" if public_url else ""
    dry_run = config.get("DRY_RUN", "1") != "0"
    cards = ""
    for ch in ("whatsapp", "messenger", "instagram"):
        status = " · ".join(f"{v}: " + ("<span class=ok>set</span>" if config.get(v) else
                                        "<span class=missing>not set</span>")
                            for v in CHANNEL_VARS[ch])
        msg = db.last_message(ch)
        last_in = f"<span dir=auto>{escape(msg['text'][:80])}</span> ({msg['created_at']})" if msg else "none yet"
        err = db.last_error(ch)
        last_err = f"{escape(err['message'][:200])} ({err['created_at']})" if err else "none"
        link = chat_link(ch)
        link_html = f"<a href='{link}' target=_blank>{link}</a>" if link else \
            f"(set the {ch} chat-link variable in .env)"
        cards += (f"<div class=card style='max-width:none;flex:1 1 100%'><h3>{ch.title()}</h3>"
                 f"<p>{status}</p><p>Last message received: {last_in}</p>"
                 f"<p>Last send error: {last_err}</p><p>Chat link: {link_html}</p>"
                 f"<p>Configure in Meta: <a href='{dev_dashboard_url()}' target=_blank>developer dashboard</a>"
                 f" → {CHANNEL_NAV[ch]}</p></div>")
    body = f"""
    <p>DRY_RUN: <b>{'ON — replies are logged, not sent' if dry_run else 'OFF — replies are sent for real'}</b></p>
    <p>VERIFY_TOKEN: {"<span class=ok>set</span>" if config.get('VERIFY_TOKEN') else "<span class=missing>not set</span>"}
      · APP_SECRET: {"<span class=ok>set</span>" if config.get('APP_SECRET') else "<span class=missing>not set</span>"}</p>
    <p>Webhook URL: {f"<code id=wh>{escape(webhook_url)}</code> "
      f"<button type=button onclick=\"navigator.clipboard.writeText('{escape(webhook_url)}')\">Copy</button>"
      if webhook_url else "(set PUBLIC_URL in .env once the tunnel is up)"}</p>
    <div class=cards>{cards}</div>
    <p><a href=/admin/sim>Local test chat</a> · <a href=/admin>CRM dashboard</a></p>
    """
    return page("Testing", body)


@router.get("/admin/c/{cid}")
def conversation(cid: int):
    c = db.get_customer(cid)
    if not c:
        raise HTTPException(404)
    info = " · ".join(f"<b>{k}</b>: {escape(str(c[k]))}" for k in
                      ("channel", "phone", "budget_egp", "interest", "timeline", "score") if c[k])
    chat = "".join(f"<div class={m['direction']} dir=auto>{escape(m['text'])}</div>"
                   for m in db.history(cid, 200))
    options = "".join(f"<option {'selected' if s == c['stage'] else ''}>{s}</option>" for s in db.STAGES)
    form = f"""<form method=post action=/admin/c/{cid}><select name=stage>{options}</select>
      <label><input type=checkbox name=paused {'checked' if c['bot_paused'] else ''}> Pause bot (I'll handle it)</label>
      <label><input type=checkbox name=needs_human {'checked' if c['needs_human'] else ''}> Needs human</label>
      <button>Save</button></form>
      <form method=post action=/admin/c/{cid}/send><input name=text size=50 dir=auto required
      placeholder="Reply as sales (within 24h)"> <button>Send</button></form>"""
    return page(escape(c["name"] or c["user_id"]), f"<p>{info}</p>{chat}<hr>{form}")


@router.post("/admin/c/{cid}")
def save(cid: int, stage: str = Form(), paused: str = Form(""), needs_human: str = Form("")):
    if stage not in db.STAGES:
        raise HTTPException(400)
    db.update(cid, stage=stage, bot_paused=int(bool(paused)), needs_human=int(bool(needs_human)))
    return RedirectResponse(f"/admin/c/{cid}", 303)


@router.post("/admin/c/{cid}/send")
def manual_send(cid: int, text: str = Form()):
    c = db.get_customer(cid)
    if not c:
        raise HTTPException(404)
    last_in = max((m["created_at"] for m in db.history(cid, 200) if m["direction"] == "in"), default="")
    if not last_in or datetime.now(timezone.utc) - datetime.fromisoformat(last_in) > timedelta(hours=24):
        raise HTTPException(400, "Outside the 24-hour window: an approved template is needed")
    pipeline.reply(c, text)
    db.update(cid, bot_paused=1)
    return RedirectResponse(f"/admin/c/{cid}", 303)


@router.get("/admin/sim")
def sim():
    return page("Test chat", """<div id=log></div><form id=f><input id=t size=60 dir=auto required
    placeholder="عايز شقة، ميزانيتي ٣ مليون"> <button>Send</button></form><script>
    const user = 'tester-' + Math.random().toString(36).slice(2, 7);
    function add(cls, text){const d=document.createElement('div');d.className=cls;d.dir='auto';
      d.textContent=text;log.append(d)}
    f.onsubmit = async e => {e.preventDefault(); const text=t.value; t.value=''; add('in', text);
      const r = await fetch('/admin/sim', {method:'POST', body:new URLSearchParams({user, text})});
      add(r.ok?'out':'failed', r.ok ? (await r.json()).reply ?? '(bot paused)' : 'Error '+r.status)}
    </script>""")


@router.post("/admin/sim")
def sim_send(user: str = Form(), text: str = Form()):
    return {"reply": pipeline.handle({"channel": "sim", "user_id": user, "text": text,
                                      "message_id": "sim-" + uuid.uuid4().hex, "name": ""})}
