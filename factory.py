"""Content Factory: a live 3D view of AI agents editing your reels.

Run:  python factory.py --reels PATH/TO/reels      (http://127.0.0.1:8793)
Mark: python factory.py note 2026-01-01/04 posted  (or delivered)

Real data only. Cards move because a real file exists; robots move because an
agent hook logged a real step (data/events.jsonl, written by
hooks/factory_event.py). File changes no Claude event explains are
credited to the "codex" robot. Local only: binds 127.0.0.1, media served
read-only from your reels folder.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import hashlib
import json
import re
import threading
import time
from pathlib import Path

import os

ROOT = Path(__file__).resolve().parent
REELS = Path(os.environ.get("FACTORY_REELS") or ROOT / "example" / "reels").resolve()
LOG = Path(os.environ.get("FACTORY_LOG") or ROOT / "data" / "events.jsonl")
STATIC = ROOT / "static"

STATIONS = ["Idea", "Script", "Filmed", "Editing", "Rendering", "Review", "Delivered", "Posted"]
SCRIPT_RE = re.compile(r"^(\d{2})-(.+?)-v(\d+)\.txt$")
RAW_RE = re.compile(r"^(\d{2})-(.+?)\.(mp4|mov)$", re.I)
FINAL_RE = re.compile(r"^(\d{2})-(.+?)-v(\d+)\.mp4$", re.I)
IDLE_AFTER = 180  # s with no events -> robot goes back to the dock
RENDER_WINDOW = 120


# ---------- events ----------

def read_events() -> list[dict]:
    if not LOG.exists():
        return []
    out = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def append_event(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------- scan ----------

def dates() -> list[str]:
    ds = set()
    for p in REELS.glob("20??-??-??-*"):
        m = re.match(r"(\d{4}-\d{2}-\d{2})-(film|scripts)$", p.name)
        if m and p.is_dir():
            ds.add(m.group(1))
    return sorted(ds)


def default_date() -> str:
    ds = dates()
    today = dt.date.today().isoformat()
    if today in ds:
        return today
    past = [d for d in ds if d <= today]
    return (past or ds or [today])[-1]


def _slug_key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def scan(date: str, events: list[dict]) -> dict:
    film, scripts = REELS / f"{date}-film", REELS / f"{date}-scripts"
    reels: dict[str, dict] = {}

    def new(nn: str, slug: str) -> dict:
        return {"id": f"{date}/{nn}", "nn": nn, "slug": slug, "title": slug.replace("-", " "),
                "scripts": [], "raw": None, "versions": [], "editing": False, "aliases": set()}

    raw_dir = film / "raw"
    if raw_dir.is_dir():
        for p in sorted(raw_dir.iterdir()):
            m = RAW_RE.match(p.name)
            if m:
                r = reels.setdefault(m.group(1), new(m.group(1), m.group(2)))
                r["raw"] = p.name
    have_film = bool(reels)

    if scripts.is_dir():
        for p in sorted(scripts.iterdir()):
            m = SCRIPT_RE.match(p.name)
            if not m:
                continue
            nn, slug, v = m.group(1), m.group(2), int(m.group(3))
            target = None
            if have_film:
                key = _slug_key(slug)
                same = [r for r in reels.values() if _slug_key(r["slug"]) == key]
                pref = [r for r in same if r["nn"] == nn]
                target = (pref or same or [None])[0]
                if target is None:
                    continue  # dropped / replaced script, not on the floor
            else:
                target = reels.setdefault(nn, new(nn, slug))
            target["scripts"].append({"name": p.name, "v": v, "mtime": p.stat().st_mtime})
            target["aliases"].add(nn)

    # Idea station: slate lines "#N ..." for reels with no script yet
    slate = scripts / f"SLATE_{date}.txt"
    if slate.is_file():
        for line in slate.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"#(\d{1,2})\b[^:]*?:?\s*(.*)", line.strip())
            if not m or not line.strip().startswith("#"):
                continue
            nn = f"{int(m.group(1)):02d}"
            if nn in reels or have_film:
                continue
            body = re.sub(r"^\(.*?\)\s*:?\s*", "", m.group(2))
            q = re.search(r'"([^"]{6,80})"', body)
            title = q.group(1) if q else " ".join(body.split()[:7])
            r = new(nn, _slug_key(title)[:24] or nn)
            r["title"] = title
            reels[nn] = r

    if film.is_dir():
        for nn, r in reels.items():
            if any(film.glob(f"build_{nn}_*.py")) or any(film.glob(f"plan_{nn}*.json")) or any(film.glob(f"work-{nn}-*")):
                r["editing"] = True
        final = film / "final"
        if final.is_dir():
            for p in final.iterdir():
                m = FINAL_RE.match(p.name)
                if m and m.group(1) in reels:
                    cuts = p.with_name(p.stem + ".cuts.jpg")
                    reels[m.group(1)]["versions"].append({
                        "name": p.name, "v": int(m.group(3)), "mtime": p.stat().st_mtime,
                        "path": str(p.relative_to(REELS)).replace("\\", "/"),
                        "cuts": str(cuts.relative_to(REELS)).replace("\\", "/") if cuts.exists() else None,
                    })

    # map event reel ids onto canonical reels (scripts numbering can differ: 11-chats = film 09)
    alias: dict[str, str] = {}
    for nn, r in reels.items():
        alias[f"{date}/{nn}"] = r["id"]
        for a in r["aliases"]:
            alias.setdefault(f"{date}/{a}", r["id"])
    # path-based slug match wins over the bare number
    slug_of = {_slug_key(r["slug"]): r["id"] for r in reels.values()}
    day_events = []
    for e in events:
        rid = e.get("reel")
        p = e.get("path") or ""
        if p:
            m = SCRIPT_RE.match(Path(p.replace("\\", "/")).name) or FINAL_RE.match(Path(p.replace("\\", "/")).name)
            if m and _slug_key(m.group(2)) in slug_of and f"{date}-" in p.replace("\\", "/"):
                rid = slug_of[_slug_key(m.group(2))]
        if rid:
            rid = alias.get(rid, rid if rid.startswith(date) else None)
        on_day = f"{date}-" in p.replace("\\", "/") or dt.date.fromtimestamp(e.get("at", 0)).isoformat() == date
        if rid or e.get("kind") == "turn_end" or (e.get("reel") is None and on_day):
            day_events.append({**e, "reel": rid})

    now = time.time()
    notes = {}
    for e in day_events:
        if e.get("kind") == "note" and e.get("reel"):
            notes.setdefault(e["reel"], set()).add(e.get("text", ""))

    out = []
    for nn in sorted(reels):
        r = reels[nn]
        r["versions"].sort(key=lambda v: v["v"])
        r["scripts"].sort(key=lambda s: s["v"])
        st = 0
        if r["scripts"]:
            st = 1
        if r["raw"]:
            st = 2
        if r["editing"]:
            st = 3
        rendering = any(e.get("reel") == r["id"] and e.get("kind") in ("render", "gate")
                        and now - e.get("at", 0) < RENDER_WINDOW for e in day_events)
        if rendering:
            st = max(st, 4)
        if r["versions"] and not rendering:
            st = 5
        n = notes.get(r["id"], set())
        if "delivered" in n:
            st = 6
        if "posted" in n:
            st = 7
        r["station"] = st
        r["your_move"] = st == 5
        r.pop("aliases")
        out.append(r)
    return {"reels": out, "events": day_events}


def robots(day_events: list[dict]) -> list[dict]:
    now = time.time()
    last: dict[str, dict] = {}
    for e in day_events:
        if e.get("agent") not in ("claude", "codex"):
            continue
        key = e["agent"] if e["agent"] == "codex" else f"claude-{e.get('session', '')}"
        if e.get("kind") == "turn_end":
            if key in last:
                last[key] = {**last[key], "turn_end": e["at"]}
            continue
        if e.get("kind") == "note":
            continue
        last[key] = {"key": key, "agent": e["agent"], "reel": e.get("reel"), "text": e.get("text", ""),
                     "at": e.get("at", 0), "turn_end": None}
    out = []
    for k, r in sorted(last.items(), key=lambda kv: -kv[1]["at"]):
        idle = now - r["at"] > IDLE_AFTER or (r["turn_end"] and r["turn_end"] >= r["at"] and now - r["turn_end"] > 20)
        out.append({**r, "idle": bool(idle), "ago": round(now - r["at"])})
    claude = [r for r in out if r["agent"] == "claude"][:3]
    codex = [r for r in out if r["agent"] == "codex"][:1]
    return claude + codex


def state(date: str | None = None) -> dict:
    date = date or default_date()
    s = scan(date, read_events())
    return {
        "date": date,
        "dates": dates(),
        "stations": STATIONS,
        "reels": s["reels"],
        "robots": robots(s["events"]),
        "events": [e for e in s["events"] if e.get("kind") != "turn_end"][-60:],
        "your_move": sum(1 for r in s["reels"] if r["your_move"]),
        "in_flight": sum(1 for r in s["reels"] if 0 < r["station"] < 6),
    }


# ---------- folder watcher: credit unexplained file changes to Codex ----------

class Watcher(threading.Thread):
    daemon = True

    def __init__(self):
        super().__init__()
        self.snap: dict[str, float] | None = None

    def files(self) -> dict[str, float]:
        out = {}
        d = default_date()
        for sub in (f"{d}-film", f"{d}-film/final", f"{d}-scripts"):
            p = REELS / sub
            if p.is_dir():
                for f in p.iterdir():
                    if f.is_file() and f.suffix.lower() in (".mp4", ".txt", ".py", ".json", ".ass", ".jpg"):
                        try:
                            out[str(f)] = f.stat().st_mtime
                        except OSError:
                            pass
        return out

    def run(self):
        while True:
            try:
                cur = self.files()
                if self.snap is not None:
                    changed = [p for p, m in cur.items() if self.snap.get(p) != m]
                    if changed:
                        recent = [e for e in read_events()[-400:] if e.get("agent") == "claude"
                                  and time.time() - e.get("at", 0) < 90]
                        for p in changed[:20]:
                            name = Path(p).name
                            m = re.search(r"(\d{4}-\d{2}-\d{2})-(film|scripts)", p)
                            nn = re.match(r"(?:build_|plan_)?(\d{2})", name)
                            rid = f"{m.group(1)}/{nn.group(1)}" if (m and nn) else None
                            if any(name in (e.get("text", "") + e.get("path", "")) or
                                   (e.get("kind") in ("render", "gate", "tool") and (rid is None or e.get("reel") in (rid, None)))
                                   for e in recent):
                                continue  # a Claude step explains it
                            append_event({"at": round(time.time(), 2), "agent": "codex", "session": "codex",
                                          "kind": "file", "reel": rid,
                                          "text": f"{'Saved' if p in self.snap else 'Made'} {name}", "path": p})
                self.snap = cur
            except Exception:
                pass
            time.sleep(2)


# ---------- web ----------

def make_app(token: str | None = None):
    from fastapi import FastAPI, HTTPException, Query
    from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    if token:
        from fastapi import Request
        from fastapi.responses import PlainTextResponse

        @app.middleware("http")
        async def key_check(request: Request, call_next):
            k = request.query_params.get("k") or request.cookies.get("factory_k")
            if k != token:
                return PlainTextResponse("Not found", status_code=404)
            resp = await call_next(request)
            if request.query_params.get("k"):
                resp.set_cookie("factory_k", token, httponly=True, samesite="strict", max_age=60 * 60 * 24 * 90)
            return resp

    @app.get("/", response_class=HTMLResponse)
    def page():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/state")
    def get_state(date: str | None = None):
        return state(date)

    @app.get("/reel")
    def reel(id: str):
        date = id.split("/")[0]
        s = scan(date, read_events())
        r = next((x for x in s["reels"] if x["id"] == id), None)
        if not r:
            raise HTTPException(404)
        evs = [e for e in s["events"] if e.get("reel") == id and e.get("kind") != "turn_end"]
        return {"reel": r, "events": evs}

    @app.get("/media")
    def media(path: str = Query(...)):
        p = (REELS / path).resolve()
        if REELS.resolve() not in p.parents or p.suffix.lower() not in (".mp4", ".jpg", ".png") or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p)

    @app.get("/stream")
    async def stream(date: str | None = None):
        async def gen():
            last = None
            while True:
                s = state(date)
                body = json.dumps(s)
                h = hashlib.md5(body.encode()).hexdigest()
                if h != last:
                    last = h
                    yield f"data: {body}\n\n"
                else:
                    yield ": ping\n\n"
                await asyncio.sleep(2)
        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python factory.py")
    sub = ap.add_subparsers(dest="cmd")
    n = sub.add_parser("note", help="mark a reel delivered or posted")
    n.add_argument("reel", help="e.g. 2026-01-01/04")
    n.add_argument("status", choices=["delivered", "posted"])
    ap.add_argument("--port", type=int, default=8793)
    ap.add_argument("--reels", help="your reels folder (or set FACTORY_REELS)")
    ap.add_argument("--lan", action="store_true", help="also reachable on home Wi-Fi (needs the private key link)")
    a = ap.parse_args(argv)
    if a.reels:
        global REELS
        REELS = Path(a.reels).resolve()
    if a.cmd == "note":
        append_event({"at": round(time.time(), 2), "agent": "you", "session": "you",
                      "kind": "note", "reel": a.reel, "text": a.status})
        print(f"{a.reel} -> {a.status}")
        return
    import uvicorn
    import secrets
    import socket
    Watcher().start()
    if not a.lan:
        uvicorn.run(make_app(), host="127.0.0.1", port=a.port, log_level="warning")
        return
    tf = LOG.parent / "token.txt"
    tf.parent.mkdir(parents=True, exist_ok=True)
    if not tf.exists():
        tf.write_text(secrets.token_urlsafe(12))
    token = tf.read_text().strip()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = "YOUR-PC-IP"
    finally:
        s.close()
    print(f"Phone (same Wi-Fi): http://{ip}:{a.port}/?k={token}", flush=True)
    uvicorn.run(make_app(token), host="0.0.0.0", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
