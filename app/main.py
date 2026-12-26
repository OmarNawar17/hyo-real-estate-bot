import json
import logging

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse

from . import admin, channels, config, pipeline

logging.basicConfig(level=logging.INFO)
app = FastAPI(title="Real estate chat bot PoC", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(admin.router)


@app.get("/")
def home():
    return RedirectResponse("/admin")


@app.get("/webhook")
def verify(request: Request):
    q, token = request.query_params, config.get("VERIFY_TOKEN")
    if token and q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == token:
        return PlainTextResponse(q.get("hub.challenge", ""))
    raise HTTPException(403)


@app.post("/webhook")
async def receive(request: Request, tasks: BackgroundTasks):
    body = await request.body()
    if not channels.valid_signature(body, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(403)
    for msg in channels.parse(json.loads(body)):
        tasks.add_task(pipeline.handle, msg)  # answer Meta first, call the AI afterwards
    return {"ok": True}
