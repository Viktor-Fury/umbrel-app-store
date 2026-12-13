"""Order import for Split: turn a pasted order (text, HTML or a screenshot) into expense lines.

Pipeline: screenshot -> Tesseract (word boxes, cleaned up) -> lines; HTML -> lines; then
rules find the items, prices, quantities, order total, shipping, discounts, date and order number.
A local Ollama model only tidies names ("what is this, in plain English"); prices never come from it,
except as a last resort when the rules find nothing, and then only prices that appear in the text.
Standard library only.
"""
import html.parser
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from datetime import date

# ---------- OCR ----------
TESSERACT = shutil.which("tesseract")
_LANGS = None


def ocr_langs():
    global _LANGS
    if _LANGS is None:
        try:
            out = subprocess.run([TESSERACT, "--list-langs"], capture_output=True, text=True, timeout=20).stdout
            have = set(out.split())
            _LANGS = "+".join(l for l in ("eng", "deu", "dan") if l in have) or "eng"
        except Exception:
            _LANGS = "eng"
    return _LANGS


def ocr_available():
    return bool(TESSERACT)


def ocr_image(data):
    """Run Tesseract and rebuild clean text rows from its word boxes.

    Rows are split into cells at wide gaps, so a title and a button beside it stay apart;
    cells that look like bits of product photos (low confidence, no real words) are dropped.
    """
    if not TESSERACT:
        raise RuntimeError("OCR isn't installed in this build")
    r = subprocess.run([TESSERACT, "stdin", "stdout", "-l", ocr_langs(), "--psm", "3", "tsv"],
                       input=data, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("couldn't read that image")
    words = []
    for line in r.stdout.decode("utf-8", "replace").splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        try:
            x, y, w, h, conf = int(f[6]), int(f[7]), int(f[8]), int(f[9]), float(f[10])
        except ValueError:
            continue
        words.append({"x": x, "y": y, "w": w, "h": h, "c": conf, "t": f[11].strip(), "k": (f[2], f[3], f[4])})
    if not words:
        return []
    real = sorted(wd["h"] for wd in words if wd["c"] > 80 and re.search(r"[A-Za-z0-9]{2}", wd["t"]))
    med_h = real[len(real) // 2] if real else 20
    # Rows: Tesseract's own lines (block, paragraph, line), read top to bottom.
    groups = {}
    for wd in words:
        if wd["h"] > 2.2 * med_h:          # photo fragments, borders
            continue
        groups.setdefault(wd["k"], []).append(wd)
    rows = [{"cy": min(wd["y"] for wd in g) + med_h / 2, "w": g} for g in groups.values()]
    rows.sort(key=lambda r: (round(r["cy"] / med_h), min(wd["x"] for wd in r["w"])))
    out = []
    for row in rows:
        ws = sorted(row["w"], key=lambda wd: wd["x"])
        cells, cur = [], [ws[0]]
        for a, b in zip(ws, ws[1:]):
            if b["x"] - (a["x"] + a["w"]) > 2.2 * med_h:
                cells.append(cur)
                cur = []
            cur.append(b)
        cells.append(cur)
        keep = []
        for cell in cells:
            text = " ".join(wd["t"] for wd in cell)
            good = [wd for wd in cell if wd["c"] >= 75 and re.search(r"[\w€£$]{2}", wd["t"])]
            if not good:
                continue
            text = re.sub(r"^[^\w€£$]+|[^\w€£$).%]+$", "", text).strip()
            if text:
                keep.append(text)
        if keep:
            out.append(" \t ".join(keep))
    return out


# ---------- HTML (copied email) ----------
class _HTMLLines(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "article", "ul", "ol", "hr", "header", "footer"}
    CELL = {"td", "th"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.cur, self.cell, self.skip = [], [], [], 0

    def _cell(self):
        t = " ".join("".join(self.cell).split())
        if t:
            self.cur.append(t)
        self.cell = []

    def _row(self):
        self._cell()
        if self.cur:
            self.rows.append(" \t ".join(self.cur))
        self.cur = []

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head", "title"):
            self.skip += 1
        elif tag in self.BLOCK:
            self._row()
        elif tag in self.CELL:
            self._cell()

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head", "title"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self._row()
        elif tag in self.CELL:
            self._cell()

    def handle_data(self, data):
        if not self.skip:
            self.cell.append(data)


def html_lines(markup):
    p = _HTMLLines()
    p.feed(markup)
    p.close()
    p._row()
    return p.rows


def text_lines(text):
    return [" \t ".join(c.strip() for c in ln.split("\t") if c.strip()) for ln in text.splitlines() if ln.strip()]


# ---------- Rules ----------
CUR = {"€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP", "$": "USD", "us$": "USD", "usd": "USD",
       "kr": "DKK", "kr.": "DKK", "dkk": "DKK"}
_C = r"(€|EUR|£|GBP|US\$|\$|USD|DKK|kr\.?)"
_A = r"(-?\d{1,3}(?:[.,\u00a0 ]\d{3})*[.,]\d{2}|-?\d+[.,]\d{2}|-?\d+)"
PRICE_RE = re.compile(rf"(?<![\w.,]){_C}\s?{_A}(?![\d])|(?<![\w.,]){_A}\s?{_C}(?![\w])", re.I)

UI = re.compile(r"\b(buy it again|track package|cancel items?|write a product review|change payment method|return or replace items?|"
                r"share gift receipt|leave seller feedback|get product support|view your item|archive order|view order details|"
                r"view invoice|invoice|erneut kaufen|sendung verfolgen|lieferung verfolgen|artikel stornieren|"
                r"produktrezension schreiben|zahlungsart ändern|bestelldetails anzeigen|rechnung|"
                r"køb igen|spor pakke|ask product question|problem with order|see all|details)\b", re.I)
META = re.compile(r"^(sold by|verkauf durch|verkauft (von|durch)|sold and dispatched|versand durch|dispatched from|ships from|"
                  r"solgt af|condition|zustand|return (window|eligible|items?)|rückgabe|returns?|"
                  r"arriving|arrives|delivered|zugestellt|geliefert|lieferung|ankunft|order received|bestellung (erhalten|eingegangen)|"
                  r"package was|shipped|versandt|now arriving|dispatched|not yet dispatched|"
                  r"ordered on|order placed|bestellt am|bestelldatum|bestellung aufgegeben|order (#|no|number)|bestellnummer|bestellung nr|"
                  r"ship to|lieferadresse|delivery address|versandadresse|payment method|zahlungsart|"
                  r"hello|hallo|hej|thank|danke|vielen dank)\b", re.I)
SELLER = re.compile(r"^(sold by|verkauf durch|verkauft (von|durch)|sold and dispatched|solgt af)\b", re.I)
HEADER = re.compile(r"^(arriving|arrives|delivered|zugestellt|geliefert|order received|bestellung|now arriving|"
                    r"dispatched|shipped|versandt|package|lieferung|your order|ihre bestellung)\b", re.I)
QTY_RE = re.compile(r"\b(?:qty|quantity|menge|anzahl|antal|stück)\s*[:.]?\s*(\d{1,3})\b|^(\d{1,3})\s*[x×]\s+(?=\D)", re.I)
TOTAL = re.compile(r"\b(order total|grand total|total|gesamtsumme|gesamtbetrag|gesamt|summe|endbetrag|i alt|samlet)\b", re.I)
SUBTOTAL = re.compile(r"\b(sub-?total|zwischensumme|items?|artikel|varer|subtotal)\b\s*:?", re.I)
SHIP = re.compile(r"\b(shipping|postage|delivery|versand|verpackung|porto|fragt|levering|p&p)\b", re.I)
DISC = re.compile(r"\b(discount|promotion|rabatt|gutschein|coupon|savings|aktion|nachlass|voucher|rabat|promo)\b", re.I)
TAX = re.compile(r"\b(vat|tax|mwst|ust|moms|steuer)\b", re.I)
ORDER_NO = re.compile(r"\b(\d{3}-\d{7}-\d{7})\b")
MONTHS = {m: i + 1 for i, ms in enumerate([
    "jan january januar janvier", "feb february februar", "mar march märz marts maerz", "apr april", "may mai maj",
    "jun june juni", "jul july juli", "aug august", "sep sept september", "oct october oktober okt", "nov november",
    "dec december dezember dez"]) for m in ms.split()}


def parse_amount(s):
    s = s.replace("\u00a0", "").replace(" ", "")
    if re.search(r"[.,]\d{2}$", s):
        whole, dec = s[:-3], s[-2:]
        whole = re.sub(r"[.,]", "", whole)
        return float(f"{whole}.{dec}")
    return float(re.sub(r"[.,]", "", s))


def find_prices(text):
    out = []
    for m in PRICE_RE.finditer(text):
        cur = m.group(1) or m.group(4)
        amt = m.group(2) or m.group(3)
        if not re.search(r"[.,]\d{2}$", amt) and cur.lower().rstrip(".") != "kr":
            continue                                   # "€8" in a title is rare; "500 mA" isn't money
        try:
            v = parse_amount(amt)
        except ValueError:
            continue
        out.append((v, CUR.get(cur.lower(), CUR.get(cur, "EUR")), m.start(), m.end()))
    return out


def find_date(lines):
    pref = [l for l in lines if re.search(r"order|bestell|bestilt|placed|ordered|dato|date", l, re.I)]
    for l in pref + lines:
        m = re.search(r"\b(\d{1,2})\.?\s+([A-Za-zäÄ]{3,10})\.?\s+(\d{4})\b", l)
        if m and m.group(2).lower() in MONTHS:
            d, mo, y = int(m.group(1)), MONTHS[m.group(2).lower()], int(m.group(3))
        else:
            m = re.search(r"\b([A-Za-z]{3,10})\.?\s+(\d{1,2}),?\s+(\d{4})\b", l)
            if m and m.group(1).lower() in MONTHS:
                d, mo, y = int(m.group(2)), MONTHS[m.group(1).lower()], int(m.group(3))
            else:
                m = re.search(r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b", l)
                if not m:
                    continue
                d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            continue
    return None


def clean_title(t):
    t = UI.sub(" ", t)
    t = re.sub(r"[()\[\]]\s*[()\[\]]|\(\s*$|^\s*\)", " ", t)
    t = re.sub(r"\s*\t\s*", " ", t)
    t = re.sub(r"^[^\w€£$-]+|[\s|,;:(-]+$", "", " ".join(t.split()))
    return t


def short_name(title):
    """Rules-only name: the part before the first comma, pipe or dash, without pack/spec noise."""
    t = re.split(r"\s[|–—-]\s|,|\|", title, 1)[0].strip()
    t = re.sub(r"\(.*?\)", "", t).strip()
    if len(t) > 48:
        t = t[:48].rsplit(" ", 1)[0]
    t = re.sub(r"(\s+(\d[\d./-]*|in|for|with|of|the|and|für|mit|und|von|aus|til|med|og))+$", "", t, flags=re.I)
    return t or title[:48]


def parse(lines):
    """Lines -> {items, total, shipping, discount, currency, date, orderNo, merchant}."""
    lines = [l for l in (ln.strip() for ln in lines) if l]
    joined = "\n".join(lines)
    items, buf, frozen, qty = [], [], False, None
    total = shipping = discount = subtotal = None
    for raw in lines:
        cells = [c.strip() for c in raw.split("\t") if c.strip()]
        cells = [c for c in (clean_title(c) for c in cells) if c]
        if not cells:
            continue
        line = " \t ".join(cells)
        prices = find_prices(line)
        mq = QTY_RE.search(line)
        if mq:
            qty = int(mq.group(1) or mq.group(2))
        first = cells[0]
        if prices:
            v, cur = prices[-1][0], prices[-1][1]
            label = PRICE_RE.sub(" ", line)
            if SUBTOTAL.search(label) and not TOTAL.search(label.replace("subtotal", "")) or re.search(r"zwischensumme|sub-?total", label, re.I):
                subtotal = v
                buf, frozen = [], False
                continue
            if SHIP.search(label) and len(label) < 60:
                shipping = (shipping or 0) + abs(v)
                buf, frozen = [], False
                continue
            if DISC.search(label) and len(label) < 80:
                discount = (discount or 0) + abs(v)
                buf, frozen = [], False
                continue
            if TOTAL.search(label) and len(label) < 60:
                total = v
                buf, frozen = [], False
                continue
            if TAX.search(label) and len(label) < 60:
                continue
            rest = clean_title(PRICE_RE.sub(" ", " ".join(c for c in cells if not META.match(c) and not QTY_RE.fullmatch(c))))
            rest = re.sub(QTY_RE, " ", rest).strip(" :x×")
            if not frozen and len(re.findall(r"[^\W\d_]", rest)) >= 4:
                buf.append(rest)
            if buf:
                title = clean_title(" ".join(buf))
                if len(title) > 400:
                    title = title[:400].rsplit(" ", 1)[0]
                items.append({"title": title, "price": round(v, 2), "currency": cur, "qty": qty or 1})
            buf, frozen, qty = [], False, None
            continue
        if SELLER.match(first):
            frozen = bool(buf)
            continue
        if HEADER.match(first) or META.match(first):
            if not frozen:
                buf = []
            continue
        if QTY_RE.fullmatch(first) or not re.search(r"[^\W\d_]{2}", line):
            continue
        if frozen:
            continue
        buf.append(" ".join(cells))
        if len(buf) > 5:
            buf = buf[-5:]
    curs = [i["currency"] for i in items]
    currency = max(set(curs), key=curs.count) if curs else None
    m = ORDER_NO.search(joined)
    merchant = "Amazon" if re.search(r"amazon", joined, re.I) else None
    return {
        "items": items, "total": total, "subtotal": subtotal, "shipping": shipping, "discount": discount,
        "currency": currency, "date": find_date(lines), "orderNo": m.group(1) if m else None, "merchant": merchant,
    }


# ---------- Ollama ----------
PREFERRED = ["llama3.2:3b", "qwen3:1.7b", "llama3.2:latest", "qwen3:4b", "qwen2.5:3b", "gemma3:4b", "phi4-mini:latest"]
CANDIDATES = [u for u in [os.environ.get("OLLAMA_URL", "").rstrip("/")] if u] or \
    ["http://ollama_ollama_1:11434", "http://10.21.0.1:11434", "http://host.docker.internal:11434", "http://172.17.0.1:11434"]
_OLL = {"t": 0, "url": None, "models": []}
_OLL_LOCK = threading.Lock()


def _json(url, body=None, timeout=5):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ollama(refresh=False):
    """(url, [model names]) of a reachable Ollama, cached for a minute."""
    with _OLL_LOCK:
        if not refresh and time.time() - _OLL["t"] < 60:
            return _OLL["url"], _OLL["models"]
        url, models = None, []
        for u in ([_OLL["url"]] if _OLL["url"] else []) + CANDIDATES:
            try:
                tags = _json(u + "/api/tags", timeout=2)
                url = u
                models = [m["name"] for m in tags.get("models", [])
                          if not re.search(r"embed|minilm|bge|nomic|rerank", m["name"], re.I)]
                break
            except Exception:
                continue
        _OLL.update(t=time.time(), url=url, models=models)
        return url, models


def pick_model(setting):
    url, models = ollama()
    if not url or setting == "off":
        return url, None
    if setting and setting in models:
        return url, setting
    for m in PREFERRED:
        if m in models:
            return url, m
    return url, models[0] if models else None


NAME_SYSTEM = """You name purchases for a shared expense list. Given a messy online-shop product title (often German or keyword-stuffed), reply with JSON:
{"what": "the generic kind of thing, in English", "name": "short English name, 2-5 words"}
Rules for name: say what the thing IS in plain English; translate German; drop specs, sizes, colours, model numbers, pack details and marketing words; keep a brand only if people would say it (e.g. LEGO, iPhone, Nespresso); add the quantity only when it matters (e.g. "(4-pack)"). The main product is named first in the title; things after "inkl.", "incl.", "with", "mit" or "compatible with" are extras or what it fits, not the product."""
NAME_SHOTS = [
    ("VARTA Ladegerät Plug Charger+ für AA/AAA Akkus, inkl. 4x AA 2100mAh Akkus, USB-Ausgang",
     {"what": "battery charger", "name": "Varta battery charger"}),
    ("Bosch Professional 18V System Akku Schlagbohrschrauber GSB 18V-55 (2x 2,0 Ah Akku, Ladegerät GAL 18V-20, im Koffer)",
     {"what": "cordless hammer drill", "name": "Bosch cordless drill"}),
    ("Pampers Baby Windeln Größe 4 (9-14kg) Baby-Dry, Monatsbox, 174 Stück", {"what": "nappies", "name": "Pampers nappies, size 4"}),
    ("USB C Kabel 2M 2Stück, 3A Schnellladekabel USB A auf USB C Nylon Ladekabel für Samsung Galaxy S23 S22",
     {"what": "charging cable", "name": "USB-C cables (2-pack)"}),
    ("Whiskas Katzenfutter Nassfutter Adult 1+ Klassische Auswahl in Sauce, 80 Portionsbeutel (4 x 20 x 85 g)",
     {"what": "wet cat food", "name": "Whiskas cat food"}),
]
GLOSS = {
    "ladegerät": "charger", "akkus": "rechargeable batteries", "akku": "rechargeable battery", "batterien": "batteries",
    "hundefutter": "dog food", "katzenfutter": "cat food", "katzenstreu": "cat litter", "windeln": "nappies",
    "kabel": "cable", "schrauben": "screws", "spielzeug": "toy", "glühbirne": "light bulb", "lampe": "lamp",
    "halterung": "mount", "hülle": "case", "schutzfolie": "screen protector", "kopfhörer": "headphones",
    "lautsprecher": "speaker", "staubsauger": "vacuum cleaner", "kaffeemaschine": "coffee machine",
    "trockenfutter": "dry food", "nassfutter": "wet food", "handtuch": "towel", "bettwäsche": "bed linen",
    "werkzeug": "tools", "steckdose": "socket", "verlängerungskabel": "extension cable", "netzteil": "power supply",
    "schlagbohrschrauber": "hammer drill", "bohrschrauber": "drill driver", "bohrmaschine": "drill", "akkuschrauber": "cordless screwdriver",
    "rucksack": "backpack", "trinkflasche": "water bottle", "kissen": "pillow", "decke": "blanket", "vorhang": "curtain",
}
_GLOSS_RE = re.compile(r"(?i)(?<![\w-])(" + "|".join(sorted(map(re.escape, GLOSS), key=len, reverse=True)) + r")(?![\w])")


def prep_title(title):
    """Help a small model: drop included extras and model codes, gloss common German product words."""
    t = re.split(r"(?i)\b(?:inkl|incl|including|einschließlich|inklusive)\b\.?", title, 1)[0]
    t = re.sub(r"\b[A-Z]{1,3}-?[A-Z0-9]*\d[A-Z0-9-]{4,}\b", " ", t)
    t = re.sub(r"(?i)\b(\d+)\s?er[- ]?(pack|packung|set)\b", r"\1-pack", t)
    t = re.sub(r"(?i)\b(?:system\s+)?akku[- ](?=[A-ZÄÖÜ][a-zäöüß]{5,})", "cordless ", t)
    t = _GLOSS_RE.sub(lambda m: f"{m.group(0)} ({GLOSS[m.group(0).lower()]})", t)
    return " ".join(t.split()).strip(" ,;|-")[:400] or title[:400]


_GEN_LOCK = threading.Lock()   # one generation at a time; the CPU can't do two faster anyway


def ai_name(title, setting=None):
    url, model = pick_model(setting)
    if not model:
        return None
    msgs = [{"role": "system", "content": NAME_SYSTEM}]
    for t, a in NAME_SHOTS:
        msgs += [{"role": "user", "content": t}, {"role": "assistant", "content": json.dumps(a)}]
    msgs.append({"role": "user", "content": prep_title(title)})
    body = {"model": model, "messages": msgs, "format": "json", "stream": False, "think": False, "keep_alive": "5m",
            "options": {"temperature": 0, "num_ctx": 2048, "num_predict": 60}}
    t = time.time()
    with _GEN_LOCK:
        r = _json(url + "/api/chat", body, timeout=180)
    try:
        a = json.loads(r["message"]["content"])
    except (KeyError, ValueError):
        return None
    name = " ".join(str(a.get("name") or "").split())[:60]
    what = " ".join(str(a.get("what") or "").split())[:60]
    if not name:
        return None
    return {"name": name[0].upper() + name[1:], "what": what, "model": model, "ms": int((time.time() - t) * 1000)}


EXTRACT_PROMPT = ("Extract every purchased product from this order text. Ignore buttons, seller lines, totals, shipping and tax. "
                  "Return JSON {\"items\":[{\"title\": product title as written, \"price\": number, \"qty\": integer}]}.\n\n")


def ai_extract(lines, setting=None):
    """Last resort when the rules find nothing. Only keeps prices that really appear in the text."""
    url, model = pick_model(setting)
    if not model:
        return []
    text = "\n".join(lines)[:6000]
    body = {"model": model, "prompt": EXTRACT_PROMPT + text, "format": "json", "stream": False, "think": False,
            "keep_alive": "5m", "options": {"temperature": 0, "num_ctx": 4096}}
    with _GEN_LOCK:
        r = _json(url + "/api/generate", body, timeout=300)
    try:
        raw = json.loads(r["response"]).get("items") or []
    except (KeyError, ValueError, AttributeError):
        return []
    seen = {round(v, 2): c for v, c, _, _ in find_prices(text)}
    out = []
    for it in raw:
        try:
            p = round(float(str(it.get("price")).replace("€", "").replace(",", ".")), 2)
        except (TypeError, ValueError):
            continue
        title = " ".join(str(it.get("title") or "").split())[:400]
        if p in seen and title:
            out.append({"title": title, "price": p, "currency": seen[p], "qty": int(it.get("qty") or 1), "guessed": True})
    return out


def status(setting=None):
    url, model = pick_model(setting)
    _, models = ollama()
    return {"ocr": ocr_available(), "langs": ocr_langs() if ocr_available() else None,
            "ollama": bool(url), "model": model, "models": models if url else []}


def run(payload, setting=None):
    """payload: {"text"?, "html"?, "images"?: [bytes]} -> parse result plus the lines it read."""
    lines = []
    if payload.get("html"):
        lines += html_lines(payload["html"])
    elif payload.get("text"):
        lines += text_lines(payload["text"])
    for img in payload.get("images") or []:
        lines += ocr_image(img)
    res = parse(lines)
    if not res["items"] and lines and find_prices("\n".join(lines)):
        try:
            res["items"] = ai_extract(lines, setting)
        except Exception:
            pass
    for it in res["items"]:
        it["name"] = short_name(it["title"])
    res["lines"] = len(lines)
    return res
