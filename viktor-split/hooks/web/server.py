#!/usr/bin/env python3
"""Split: tiny shared-expense server. Stdlib only.

Serves index.html and a JSON API backed by a single file.
  GET    /api/state            -> {"version": 2, "people": [...], "expenses": [...], "settings": {...}}
  PUT    /api/expenses/<id>    -> upsert one expense
  DELETE /api/expenses/<id>    -> delete one expense
  PUT    /api/payments/<id>    -> upsert one payment (settle-up, full or partial)
  DELETE /api/payments/<id>    -> delete one payment
  PUT    /api/people           -> replace the people list
  PUT    /api/settings         -> replace shared settings
  PUT    /api/categories       -> replace the category list (name, icon, colour, keywords)
  DELETE /api/categories       -> back to the built-in categories
  GET    /api/import/status    -> what the importer can use: OCR, Ollama, model
  POST   /api/import           -> {text|html|images:[dataURL]} -> items found in a pasted order (nothing is saved)
  POST   /api/import/name      -> {title} -> a short plain-English name from the local Ollama model
"categories" is absent from the state until someone edits them; the app then uses its defaults.
Live EUR-based rates (ECB via Frankfurter, fallback open.er-api.com) are fetched
hourly into DATA_DIR/rates.json and returned in /api/state as "live".
Env: PORT (default 3000), DATA_DIR (default ./data)
"""
import json
import os
import re
import tempfile
import gzip
import hashlib
import threading
import time
import urllib.request
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import importer

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DATA_FILE = DATA_DIR / "split.json"
PORT = int(os.environ.get("PORT", "3000"))
LOCK = threading.Lock()
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ICON_RE = re.compile(r"^[a-z0-9-]{1,64}$")
CATEGORY_RE = re.compile(r"^[a-z0-9-]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/icon.png": ("icon.png", "image/png"),
    "/icons.json": ("icons.json", "application/json"),
}
CURRENCIES = ("EUR", "DKK", "GBP", "USD")
DEFAULT_RATES = {"DKK": 7.46, "GBP": 0.84, "USD": 1.08}
RATES_FILE = DATA_DIR / "rates.json"
DEFAULT_COLORS = ["#2f7bf6", "#e5609b", "#34a36b", "#ef8a2f", "#8b5cf6", "#14a3b8"]


def migrate(state):
    """v1 (two people, payer a/b, ratio) -> v2 (people list, shares, per-person settled)."""
    if state.get("version") == 2:
        changed = False
        if "payments" not in state:
            state["payments"] = []
            changed = True
        st = state.get("settings") or {}
        if "rates" not in st:
            state["settings"] = {"auto": True, "rates": {**DEFAULT_RATES, "DKK": float(st.get("rate", 7.46))}}
            changed = True
        return state, changed
    s = state.get("settings") or {}
    people = [
        {"id": "a", "name": s.get("nameA") or "V", "color": DEFAULT_COLORS[0]},
        {"id": "b", "name": s.get("nameB") or "Sandrina", "color": DEFAULT_COLORS[1]},
    ]
    expenses = []
    for e in state.get("expenses", []):
        ratio = int(e.get("ratio", 50))
        payer = e.get("payer", "a")
        other = "b" if payer == "a" else "a"
        expenses.append({
            "id": e["id"],
            "title": e.get("title", ""),
            "notes": "",
            "amount": e["amount"],
            "currency": e["currency"],
            "date": e["date"],
            "payer": payer,
            "shares": {"a": ratio, "b": 100 - ratio},
            "settled": {other: bool(e.get("settled"))},
            "createdAt": e.get("createdAt"),
            "updatedAt": e.get("updatedAt"),
        })
    settings = {"auto": True, "rates": {**DEFAULT_RATES, "DKK": float(s.get("rate", 7.46))}}
    return {"version": 2, "people": people, "expenses": expenses, "payments": [], "settings": settings}, True


def load():
    try:
        state = json.loads(DATA_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        state = {"expenses": [], "settings": {}}
    state, changed = migrate(state)
    if changed and DATA_FILE.exists():
        save(state)
    return state


def save(state):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, DATA_FILE)


def clean_expense(e, eid):
    if not isinstance(e, dict):
        raise ValueError("expense must be an object")
    amount = float(e["amount"])
    if amount <= 0:
        raise ValueError("bad amount")
    if e.get("currency") not in CURRENCIES:
        raise ValueError("bad currency")
    if not ID_RE.match(str(e.get("payer", ""))):
        raise ValueError("bad payer")
    if not DATE_RE.match(str(e.get("date", ""))):
        raise ValueError("bad date")
    shares = e.get("shares")
    if not isinstance(shares, dict) or not 1 <= len(shares) <= 50:
        raise ValueError("bad shares")
    shares = {str(k): float(v) for k, v in shares.items() if ID_RE.match(str(k))}
    if any(v < 0 for v in shares.values()) or sum(shares.values()) <= 0:
        raise ValueError("bad shares")
    settled = e.get("settled") or {}
    if not isinstance(settled, dict):
        raise ValueError("bad settled")
    return {
        "id": eid,
        "title": str(e.get("title", ""))[:80],
        "notes": str(e.get("notes", ""))[:2000],
        "amount": round(amount, 2),
        "currency": e["currency"],
        "date": e["date"],
        "payer": e["payer"],
        "shares": shares,
        "icon": str(e.get("icon") or "") if ICON_RE.match(str(e.get("icon") or "")) else "",
        "category": str(e.get("category") or "") if CATEGORY_RE.match(str(e.get("category") or "")) else "",
        "settled": {str(k): bool(v) for k, v in settled.items() if ID_RE.match(str(k))},
        "createdAt": e.get("createdAt"),
        "updatedAt": e.get("updatedAt"),
    }


def clean_payment(p, pid):
    if not isinstance(p, dict):
        raise ValueError("payment must be an object")
    amount = float(p["amount"])
    if amount <= 0:
        raise ValueError("bad amount")
    if p.get("currency") not in CURRENCIES:
        raise ValueError("bad currency")
    frm, to = str(p.get("from", "")), str(p.get("to", ""))
    if not ID_RE.match(frm) or not ID_RE.match(to) or frm == to:
        raise ValueError("bad from/to")
    if not DATE_RE.match(str(p.get("date", ""))):
        raise ValueError("bad date")
    return {
        "id": pid,
        "from": frm,
        "to": to,
        "amount": round(amount, 2),
        "currency": p["currency"],
        "date": p["date"],
        "notes": str(p.get("notes", ""))[:2000],
        "settled": bool(p.get("settled")),
        "createdAt": p.get("createdAt"),
        "updatedAt": p.get("updatedAt"),
    }


def clean_categories(body):
    if not isinstance(body, list) or not 1 <= len(body) <= 100:
        raise ValueError("categories must be a list of 1-100")
    out, seen = [], set()
    for c in body:
        if not isinstance(c, dict):
            raise ValueError("category must be an object")
        cid = str(c.get("id", ""))
        if not CATEGORY_RE.match(cid) or cid in seen:
            raise ValueError("bad category id")
        seen.add(cid)
        name = " ".join(str(c.get("name", "")).split())[:30]
        if not name:
            raise ValueError("category needs a name")
        icon = str(c.get("icon", ""))
        words = c.get("keywords") or []
        if not isinstance(words, list):
            raise ValueError("keywords must be a list")
        kw = []
        for w in words[:80]:
            w = " ".join(str(w).lower().split())[:40]
            if w and w not in kw:
                kw.append(w)
        out.append({
            "id": cid,
            "name": name,
            "icon": icon if ICON_RE.match(icon) else "circle",
            "color": c["color"] if COLOR_RE.match(str(c.get("color", ""))) else "#8e8e93",
            "keywords": kw,
        })
    if "other" not in seen:
        out.append({"id": "other", "name": "Other", "icon": "circle-ellipsis", "color": "#aeaeb2", "keywords": []})
    return out


def clean_people(body):
    if not isinstance(body, list) or not 1 <= len(body) <= 30:
        raise ValueError("people must be a list of 1-30")
    out, seen = [], set()
    for p in body:
        pid = str(p.get("id", ""))
        if not ID_RE.match(pid) or pid in seen:
            raise ValueError("bad person id")
        seen.add(pid)
        name = str(p.get("name", "")).strip()[:24]
        if not name:
            raise ValueError("person needs a name")
        color = p.get("color") if COLOR_RE.match(str(p.get("color", ""))) else DEFAULT_COLORS[len(out) % len(DEFAULT_COLORS)]
        out.append({"id": pid, "name": name, "color": color})
    return out


_STATIC_CACHE = {}


def static_file(f):
    """(raw bytes, gzipped bytes or None, etag), cached until the file changes."""
    st = f.stat()
    key = (str(f), st.st_mtime_ns, st.st_size)
    hit = _STATIC_CACHE.get(str(f))
    if hit and hit[0] == key:
        return hit[1]
    raw = f.read_bytes()
    packed = gzip.compress(raw, 6) if f.suffix in (".html", ".json") else None
    etag = '"' + hashlib.sha1(raw).hexdigest()[:16] + '"'
    _STATIC_CACHE[str(f)] = (key, (raw, packed, etag))
    return raw, packed, etag


class Handler(BaseHTTPRequestHandler):
    server_version = "Split/1.7"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit=256_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"null")

    def route(self):
        # Works behind a path prefix: match on the tail of the path.
        path = self.path.split("?", 1)[0]
        m = re.search(r"/api/(.*)$", path)
        return ("api", m.group(1)) if m else ("static", path)

    def do_GET(self):
        kind, p = self.route()
        if kind == "api":
            if p == "state":
                with LOCK:
                    st = load()
                st["live"] = LIVE.get("rates")
                return self.send_json(st)
            if p == "import/status":
                return self.send_json(importer.status(ai_setting()))
            return self.send_json({"error": "not found"}, 404)
        name, ctype = STATIC.get(p, (None, None))
        f = ROOT / name if name else None
        if not f or not f.exists():
            self.send_response(404)
            self.end_headers()
            return
        raw, packed, etag = static_file(f)
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        gz = packed is not None and "gzip" in (self.headers.get("Accept-Encoding") or "")
        body = packed if gz else raw
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("ETag", etag)
        self.send_header("Vary", "Accept-Encoding")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        kind, p = self.route()
        if kind != "api":
            return self.send_json({"error": "not found"}, 404)
        try:
            body = self.read_body()
            if p == "settings":
                if not isinstance(body, dict):
                    raise ValueError("settings must be an object")
                raw = body.get("rates") or {}
                rates = {c: float(raw.get(c, DEFAULT_RATES[c])) for c in DEFAULT_RATES}
                if any(v <= 0 for v in rates.values()):
                    raise ValueError("bad rate")
                with LOCK:
                    s = load()
                    ai = body.get("ai", (s.get("settings") or {}).get("ai", ""))
                    ai = str(ai or "")[:80]
                    s["settings"] = {"auto": bool(body.get("auto", True)), "rates": rates, "ai": ai}
                    save(s)
                return self.send_json({"ok": True})
            if p == "people":
                people = clean_people(body)
                with LOCK:
                    s = load()
                    s["people"] = people
                    save(s)
                return self.send_json({"ok": True})
            if p == "categories":
                cats = clean_categories(body)
                with LOCK:
                    s = load()
                    s["categories"] = cats
                    save(s)
                return self.send_json({"ok": True})
            m = re.match(r"^(expenses|payments)/([^/]+)$", p)
            if m and ID_RE.match(m.group(2)):
                kind, rid = m.groups()
                rec = clean_expense(body, rid) if kind == "expenses" else clean_payment(body, rid)
                with LOCK:
                    s = load()
                    s[kind] = [x for x in s.get(kind, []) if x.get("id") != rid] + [rec]
                    save(s)
                return self.send_json({"ok": True})
        except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as ex:
            return self.send_json({"error": str(ex)}, 400)
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        kind, p = self.route()
        if kind != "api" or p not in ("import", "import/name"):
            return self.send_json({"error": "not found"}, 404)
        try:
            if p == "import/name":
                body = self.read_body()
                title = " ".join(str((body or {}).get("title") or "").split())
                if not title:
                    raise ValueError("title required")
                try:
                    return self.send_json(importer.ai_name(title, ai_setting()) or {"name": None})
                except Exception as ex:
                    return self.send_json({"name": None, "error": "model unavailable: %s" % ex.__class__.__name__})
            body = self.read_body(limit=24_000_000)
            if not isinstance(body, dict):
                raise ValueError("expected an object")
            payload = {"text": str(body.get("text") or "")[:200_000], "html": str(body.get("html") or "")[:2_000_000]}
            imgs = body.get("images") or []
            if not isinstance(imgs, list) or len(imgs) > 8:
                raise ValueError("up to 8 images")
            payload["images"] = [base64.b64decode(str(i).split(",", 1)[-1], validate=False) for i in imgs]
            if not (payload["text"].strip() or payload["html"].strip() or payload["images"]):
                raise ValueError("nothing to read")
            try:
                res = importer.run(payload, ai_setting())
            except RuntimeError as ex:
                return self.send_json({"error": str(ex)}, 422)
            return self.send_json(res)
        except (ValueError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as ex:
            return self.send_json({"error": str(ex)}, 400)

    def do_DELETE(self):
        kind, p = self.route()
        if kind == "api" and p == "categories":
            with LOCK:
                s = load()
                s.pop("categories", None)
                save(s)
            return self.send_json({"ok": True})
        m = re.match(r"^(expenses|payments)/([^/]+)$", p) if kind == "api" else None
        if not m:
            return self.send_json({"error": "not found"}, 404)
        with LOCK:
            s = load()
            s[m.group(1)] = [x for x in s.get(m.group(1), []) if x.get("id") != m.group(2)]
            save(s)
        return self.send_json({"ok": True})


def ai_setting():
    with LOCK:
        return (load().get("settings") or {}).get("ai") or None


# ---------- Live rates ----------
LIVE = {}


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Split/1.3 (Umbrel)"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def fetch_rates():
    syms = ",".join(DEFAULT_RATES)
    try:
        d = _get(f"https://api.frankfurter.dev/v1/latest?base=EUR&symbols={syms}")
        rates, date, source = d["rates"], d["date"], "European Central Bank"
    except Exception:
        d = _get("https://open.er-api.com/v6/latest/EUR")
        rates = {c: d["rates"][c] for c in DEFAULT_RATES}
        date = time.strftime("%Y-%m-%d", time.gmtime(d["time_last_update_unix"]))
        source = "ExchangeRate-API"
    rates = {c: float(rates[c]) for c in DEFAULT_RATES}
    return {"base": "EUR", "rates": rates, "date": date, "source": source, "fetchedAt": int(time.time())}


def rates_loop():
    try:
        LIVE["rates"] = json.loads(RATES_FILE.read_text())
    except (OSError, ValueError):
        pass
    while True:
        try:
            LIVE["rates"] = fetch_rates()
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            RATES_FILE.write_text(json.dumps(LIVE["rates"]))
            wait = 3600
        except Exception as ex:  # offline: keep the last known rates
            print(f"rates fetch failed: {ex}", flush=True)
            wait = 600
        time.sleep(wait)


if __name__ == "__main__":
    threading.Thread(target=rates_loop, daemon=True).start()
    print(f"Split listening on :{PORT}, data in {DATA_FILE}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
