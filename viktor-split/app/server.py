#!/usr/bin/env python3
"""Split: tiny shared-expense server. Stdlib only.

Serves index.html and a JSON API backed by a single file.
  GET    /api/state            -> {"expenses": [...], "settings": {...}}
  PUT    /api/expenses/<id>    -> upsert one expense
  DELETE /api/expenses/<id>    -> delete one expense
  PUT    /api/settings         -> replace shared settings
Env: PORT (default 3000), DATA_DIR (default ./data)
"""
import json
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
DATA_FILE = DATA_DIR / "split.json"
PORT = int(os.environ.get("PORT", "3000"))
LOCK = threading.Lock()
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/icon.png": ("icon.png", "image/png"),
}


def load():
    try:
        return json.loads(DATA_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {"expenses": [], "settings": {}}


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
    ratio = int(e["ratio"])
    if amount <= 0 or not 0 <= ratio <= 100:
        raise ValueError("bad amount/ratio")
    if e.get("currency") not in ("EUR", "DKK") or e.get("payer") not in ("a", "b"):
        raise ValueError("bad currency/payer")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(e.get("date", ""))):
        raise ValueError("bad date")
    return {
        "id": eid,
        "title": str(e.get("title", ""))[:80],
        "amount": round(amount, 2),
        "currency": e["currency"],
        "date": e["date"],
        "payer": e["payer"],
        "ratio": ratio,
        "settled": bool(e.get("settled")),
        "settledAt": e.get("settledAt"),
        "createdAt": e.get("createdAt"),
        "updatedAt": e.get("updatedAt"),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "Split/1.0"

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

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 256_000:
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
                    return self.send_json(load())
            return self.send_json({"error": "not found"}, 404)
        name, ctype = STATIC.get(p, (None, None))
        f = ROOT / name if name else None
        if not f or not f.exists():
            self.send_response(404)
            self.end_headers()
            return
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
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
                with LOCK:
                    s = load()
                    s["settings"] = {k: body[k] for k in ("nameA", "nameB", "rate", "ratio", "lastCurrency") if k in body}
                    save(s)
                return self.send_json({"ok": True})
            m = re.match(r"^expenses/([^/]+)$", p)
            if m and ID_RE.match(m.group(1)):
                e = clean_expense(body, m.group(1))
                with LOCK:
                    s = load()
                    s["expenses"] = [x for x in s["expenses"] if x.get("id") != e["id"]] + [e]
                    save(s)
                return self.send_json({"ok": True})
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as ex:
            return self.send_json({"error": str(ex)}, 400)
        return self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        kind, p = self.route()
        m = re.match(r"^expenses/([^/]+)$", p) if kind == "api" else None
        if not m:
            return self.send_json({"error": "not found"}, 404)
        with LOCK:
            s = load()
            s["expenses"] = [x for x in s["expenses"] if x.get("id") != m.group(1)]
            save(s)
        return self.send_json({"ok": True})


if __name__ == "__main__":
    print(f"Split listening on :{PORT}, data in {DATA_FILE}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
