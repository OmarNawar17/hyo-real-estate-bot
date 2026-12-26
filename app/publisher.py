"""Publish due posts from content/posts.json.  python -m app.publisher [--live]"""
import json
import sys
import time
from datetime import datetime

import httpx

from . import config, db


def call(method: str, url: str, token: str, **data) -> dict:
    r = httpx.request(method, url, headers={"Authorization": f"Bearer {token}"}, timeout=60,
                      **({"params": data} if method == "GET" else {"data": data}))
    if r.is_error:
        raise RuntimeError(f"{r.status_code}: {r.text}")
    return r.json()


def facebook(post: dict) -> None:
    v = config.get("GRAPH_VERSION", "v26.0")
    call("POST", f"https://graph.facebook.com/{v}/{config.get('FB_PAGE_ID')}/photos",
         config.get("FB_PAGE_TOKEN"), url=post["image_url"], caption=post["caption"])


def instagram(post: dict) -> None:
    base = f"https://graph.instagram.com/{config.get('GRAPH_VERSION', 'v26.0')}"
    user, token = config.get("IG_USER_ID"), config.get("IG_TOKEN")
    box = call("POST", f"{base}/{user}/media", token, image_url=post["image_url"],
               caption=post["caption"])["id"]
    for _ in range(12):
        if call("GET", f"{base}/{box}", token, fields="status_code")["status_code"] == "FINISHED":
            break
        time.sleep(5)
    else:
        raise RuntimeError("Instagram did not finish processing the image")
    call("POST", f"{base}/{user}/media_publish", token, creation_id=box)


def run(live: bool) -> None:
    posts = json.loads((config.ROOT / "content" / "posts.json").read_text(encoding="utf-8"))
    for post in posts:
        if not post.get("approved") or datetime.fromisoformat(post["publish_at"]) > datetime.now().astimezone():
            continue
        for platform in post["platforms"]:
            with db.connect() as c:
                if c.execute("SELECT 1 FROM published WHERE post_id=? AND platform=?",
                             (post["id"], platform)).fetchone():
                    continue
            if not live:
                print(f"[dry run] {platform}: {post['id']}")
                continue
            try:
                {"facebook": facebook, "instagram": instagram}[platform](post)
            except Exception as e:
                print(f"FAILED {platform} {post['id']}: {e}")
                continue
            with db.connect() as c:
                c.execute("INSERT INTO published VALUES (?,?,?)", (post["id"], platform, db.now()))
            print(f"published {platform}: {post['id']}")


if __name__ == "__main__":
    run("--live" in sys.argv)
