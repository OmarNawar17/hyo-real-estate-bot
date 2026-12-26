# Real estate chat bot (proof of concept)

AI replies on WhatsApp, Messenger and Instagram, lead qualification, mini CRM, dashboard, auto-posting.

```
Customer -> Meta -> POST /webhook -> pipeline -> Groq (openai/gpt-oss-120b) + data/projects.json -> Meta send API
                                        |
                                     SQLite (CRM) <- /admin dashboard
```

## 1. Try it locally (no Meta account, no API key needed)

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # set DASHBOARD_PASSWORD
uvicorn app.main:app --port 8000
```
Open http://localhost:8000/admin/sim (user `admin`). Replies marked `[mock]` are canned.
Put a free `GROQ_API_KEY` (from https://console.groq.com/keys) in `.env` and restart for real AI replies.
Tests: `python -m pytest -q`

`LLM_MODEL` defaults to `openai/gpt-oss-120b`. Avoid Groq's reasoning/"thinking" models (e.g.
`qwen/qwen3.8-27b`) for this: they burn hidden tokens on chain-of-thought before the JSON reply,
need a much bigger `max_tokens` to avoid truncation errors, and tend to have far lower output-tokens-
per-minute limits on the free tier — in testing, `qwen/qwen3.8-27b` hit 1,000 TPM (one message could
exhaust it) vs 8,000 TPM for `gpt-oss-120b`. The model also sometimes misreads numbers/intent in
Arabic or drops a field it should have extracted (budget, interest, wants-human); `app/brain.py`
has a regex-based safety net (`heuristic_fields()`) that patches in whatever the model missed.

`/admin/setup` is a testing dashboard: which Meta variables are set (never the values), DRY_RUN state,
the webhook URL, the last message received and last send error per channel, and chat/config links.

## 2. Connect Meta

1. Expose the server over HTTPS: `ngrok http 8000`. Use a strong DASHBOARD_PASSWORD first,
   because the dashboard is exposed too. Put the tunnel's HTTPS URL in `PUBLIC_URL` to see the
   webhook URL on `/admin/setup`.
2. developers.facebook.com: create a Business app. Put its App Secret and numeric app ID
   (`FB_APP_ID`, only used to link to the dashboard from `/admin/setup`) in `.env`, invent a VERIFY_TOKEN.
3. For each product set the webhook to `https://<tunnel>/webhook` with that VERIFY_TOKEN:
   - **WhatsApp**: subscribe to `messages`. Copy the test number's Phone number ID and token
     (the temporary token expires; use a system user token later). Add your phone as a test recipient.
     Put the test number's own digits in `WA_TEST_NUMBER` for the wa.me chat link.
   - **Messenger**: connect the Page, subscribe it to `messages`, copy the Page ID and Page token.
     Put the Page username in `FB_PAGE_USERNAME` for the m.me chat link.
   - **Instagram**: professional account, Instagram Login, subscribe to `messages`, copy the user ID
     and token. In the Instagram app allow connected tools to access messages.
     Put the @handle in `IG_USERNAME` for the ig.me chat link.
4. Set `DRY_RUN=0`, restart, and message the number / Page / account.

### WhatsApp gotchas (the UI gets these wrong easily)

- **Phone number ID vs WhatsApp Business Account (WABA) ID.** The "API Setup" / "Try it out" page
  shows more than one long number; it's easy to copy the WABA ID into `WA_PHONE_NUMBER_ID` by mistake.
  If unsure, check a received webhook payload's `entry[].changes[].value.metadata.phone_number_id` —
  that's the real one to use for sending. `entry[].id` is the WABA ID, not the phone number ID.
- **The test number's WABA is subscribed to Meta's own sandbox app by default** ("WA DevX Webhook
  Events 1P App"), not yours — so messages show up in Meta's "Check test webhooks" panel even
  though your webhook never receives anything. Subscribe your app explicitly:
  ```
  POST https://graph.facebook.com/v26.0/<WABA_ID>/subscribed_apps?access_token=<WA_TOKEN>
  ```
  Check who's subscribed with a GET on the same endpoint.
- **The dashboard's "Verify and Save" button can silently fail to persist** the callback URL /
  fields subscription even when it looks like it worked. Confirm (or set) it directly via the Graph
  API instead, which also re-verifies the callback URL in the same call:
  ```
  POST https://graph.facebook.com/v26.0/<APP_ID>/subscriptions
    ?object=whatsapp_business_account
    &callback_url=https://<tunnel>/webhook
    &verify_token=<VERIFY_TOKEN>
    &fields=messages
    &access_token=<APP_ID>|<APP_SECRET>
  ```
  GET the same endpoint (no params needed beyond `access_token`) to confirm `"active": true`.

## 3. Auto-posting

Edit `content/posts.json`: public image URL, caption, time, and `"approved": true`.
`python -m app.publisher` previews, `--live` publishes. Run it from cron every few minutes.
It needs publishing permissions (`pages_manage_posts`, `instagram_business_content_publish`).
`--live` ignores DRY_RUN. Run one copy at a time.

## Before real customers

- Replace the **made-up** data in `data/projects.json`.
- Review Arabic answers on real questions, especially prices.
- Deploy on a real server. SQLite, in-process background tasks and locks suit ONE process only.
  A crash mid-reply loses that reply (the message is already marked as seen): add a queue.
- Long-lived tokens with refresh (Instagram tokens expire).
- With WhatsApp coexistence, replies typed in the phone app are not detected: pause the bot in the dashboard.
- Voice notes and images are not understood.
- Customer messages and names go to Groq: say so in a privacy policy (App Review asks for one).
- Meta app review / business verification where needed.
